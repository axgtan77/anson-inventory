#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
build_product_master.py

Build a 1-row-per-MERKEY PRODUCT_MASTER by merging:
  1) MP_MER.FPB (DBF legacy, authoritative MERKEY + legacy fields)
  2) Modern master CSV (your MERCH_MASTER.csv) with website-ready fields

Rules:
  - MERKEY is primary key
  - Modern values override legacy when modern is non-empty
  - Adds canonical e-commerce fields:
      DisplayName, Brand, Department, SubDepartment, SRP, DefaultBarcode, AllBarcodes,
      ImageFilename, ImageURL_Main, OnlineVisible, etc.

No external packages required.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ----------------------------
# Minimal DBF reader (FoxPro-safe)
# ----------------------------
def _read_u16_le(b: bytes) -> int:
    return b[0] | (b[1] << 8)

def _read_u32_le(b: bytes) -> int:
    return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)

def dbf_read_field_defs(f, header_len: int) -> List[Dict[str, Any]]:
    """
    DBF header_len includes:
      32 bytes file header
      32 * num_fields bytes field descriptors
      1 byte terminator (0x0D)
    So:
      num_fields = (header_len - 33) // 32
    """
    if header_len < 33 or (header_len - 33) % 32 != 0:
        raise ValueError(f"Unexpected DBF header_len={header_len} (not standard layout).")

    num_fields = (header_len - 33) // 32
    desc = f.read(num_fields * 32)
    if len(desc) != num_fields * 32:
        raise ValueError("Could not read full DBF field descriptor block.")

    fields = []
    offset = 1  # first byte of each record is deletion flag
    for i in range(num_fields):
        chunk = desc[i*32:(i+1)*32]
        name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        ftype = chr(chunk[11])
        flen = chunk[16]
        fdec = chunk[17]
        fields.append({"name": name, "type": ftype, "length": flen, "decimals": fdec, "offset": offset})
        offset += flen

    # read the 0x0D terminator (ignore value)
    _ = f.read(1)

    return fields

def dbf_iter_records(
    path: str,
    wanted_fields: Optional[List[str]] = None,
    encoding: str = "cp437",
) -> Tuple[dt.date, List[str], Iterable[Dict[str, Any]]]:
    """
    Returns:
      (last_update_date, fieldnames, iterator of records dict)
    """
    f = open(path, "rb")

    header = f.read(32)
    if len(header) < 32:
        f.close()
        raise ValueError("File too small to be a DBF.")

    yy, mm, dd = header[1], header[2], header[3]
    year = (2000 + yy) if yy < 80 else (1900 + yy)
    last_update = dt.date(year, mm, dd)

    num_records = _read_u32_le(header[4:8])
    header_len = _read_u16_le(header[8:10])
    record_len = _read_u16_le(header[10:12])

    # Read field definitions safely
    fields = dbf_read_field_defs(f, header_len)
    all_fieldnames = [fd["name"] for fd in fields]

    if wanted_fields is not None:
        wanted = set(wanted_fields)
        use_fields = [fd for fd in fields if fd["name"] in wanted]
        fieldnames = [fd["name"] for fd in use_fields]
    else:
        use_fields = fields
        fieldnames = all_fieldnames

    def parse_field(raw: bytes, ftype: str) -> Any:
        if ftype == "C":
            return raw.decode(encoding, errors="ignore").strip()
        if ftype in ("N", "F"):
            s = raw.decode("ascii", errors="ignore").strip()
            return s  # keep as string to preserve exact formatting
        if ftype == "L":
            ch = raw[:1].upper()
            return "Y" if ch in (b"Y", b"T") else "N"
        if ftype == "D":
            return raw.decode("ascii", errors="ignore").strip()  # YYYYMMDD
        return raw.decode(encoding, errors="ignore").strip()

    def iterator() -> Iterable[Dict[str, Any]]:
        try:
            for _ in range(num_records):
                rec_bytes = f.read(record_len)
                if len(rec_bytes) < record_len:
                    break
                if rec_bytes[0:1] == b"*":
                    continue  # deleted

                rec: Dict[str, Any] = {}
                for fd in use_fields:
                    start = fd["offset"]
                    end = start + fd["length"]
                    rec[fd["name"]] = parse_field(rec_bytes[start:end], fd["type"])
                yield rec
        finally:
            f.close()

    return last_update, fieldnames, iterator()


# ----------------------------
# Helpers
# ----------------------------
def norm_key(x: Any) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s

def non_empty(v: Any) -> bool:
    return str(v).strip() != ""

def clean_header(h: str) -> str:
    """
    Normalize modern CSV headers (handles newlines like 'Weight/\\nVolume').
    """
    h = h.replace("\ufeff", "")  # BOM
    h = h.replace("\r", " ").replace("\n", " ").strip()
    h = re.sub(r"\s+", " ", h)
    return h

def _open_text_with_fallback(path: str):
    """
    Try common encodings for Excel/Windows CSV exports.
    Returns (file_handle, encoding_used).
    """
    encodings = ["utf-8-sig", "cp1252", "latin-1"]
    last_err = None
    for enc in encodings:
        try:
            f = open(path, "r", encoding=enc, newline="")
            # force a small read to validate decoding
            f.read(4096)
            f.seek(0)
            return f, enc
        except UnicodeDecodeError as e:
            last_err = e
            try:
                f.close()
            except Exception:
                pass
    raise last_err  # type: ignore


def load_modern_master(csv_path: str, key_field: str = "MERKEY") -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    """
    Loads modern master CSV keyed by MERKEY.
    Handles non-UTF8 encodings (cp1252/latin-1).
    Returns: (headers, dict_by_merkey)
    """
    f, enc = _open_text_with_fallback(csv_path)
    try:
        raw_reader = csv.reader(f)
        raw_headers = next(raw_reader)
        headers = [clean_header(h) for h in raw_headers]
    finally:
        f.close()

    f, enc = _open_text_with_fallback(csv_path)
    try:
        r = csv.DictReader(f)
        orig_headers = r.fieldnames or []
        orig_to_clean = {orig: clean_header(orig) for orig in orig_headers}

        # Ensure key exists
        cleaned_fieldnames = [orig_to_clean.get(h, h) for h in orig_headers]
        if key_field not in cleaned_fieldnames and key_field not in orig_headers:
            raise ValueError(f"Modern master is missing required key column: {key_field}")

        out: Dict[str, Dict[str, Any]] = {}
        for row in r:
            cleaned_row = {orig_to_clean[k]: (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
            k = norm_key(cleaned_row.get(key_field, ""))
            if not k:
                continue
            out[k] = cleaned_row
    finally:
        f.close()

    print(f"Modern master encoding detected/used: {enc}")
    return headers, out

def merge_records(legacy: Dict[str, Any], modern: Dict[str, Any]) -> Dict[str, Any]:
    """
    Modern wins when modern value is non-empty.
    """
    out = dict(legacy)
    for k, v in modern.items():
        if non_empty(v):
            out[k] = v
        elif k not in out:
            out[k] = v
    return out


# ----------------------------
# Barcode logic
# ----------------------------
_BARCODE_DIGITS = re.compile(r"^\d{8,14}$")  # EAN8/UPC/EAN13/ITF14

def normalize_barcode(s: str) -> str:
    s = str(s).strip()
    s = re.sub(r"\s+", "", s)
    # remove .0 artifacts
    if s.endswith(".0"):
        s = s[:-2]
    # keep digits only if it's a typical scan code
    if _BARCODE_DIGITS.match(s):
        return s
    return ""

def choose_default_barcode(merged: Dict[str, Any]) -> str:
    """
    Priority:
      1) CHOSEN (if it contains a valid barcode)
      2) BARCD1..BARCD5
      3) MEAN13, MEANCS, MEANBX
      4) OLDEAN
    """
    cand = []

    # If user maintained a CHOSEN column in modern master
    if "CHOSEN" in merged:
        bc = normalize_barcode(merged.get("CHOSEN", ""))
        if bc:
            return bc

    for k in ["BARCD1", "BARCD2", "BARCD3", "BARCD4", "BARCD5"]:
        bc = normalize_barcode(merged.get(k, ""))
        if bc:
            cand.append(bc)

    for k in ["MEAN13", "MEANCS", "MEANBX", "OLDEAN"]:
        bc = normalize_barcode(merged.get(k, ""))
        if bc:
            cand.append(bc)

    # unique preserving order
    seen = set()
    uniq = []
    for x in cand:
        if x not in seen:
            seen.add(x)
            uniq.append(x)

    return uniq[0] if uniq else ""

def all_barcodes(merged: Dict[str, Any]) -> str:
    keys = ["BARCD1", "BARCD2", "BARCD3", "BARCD4", "BARCD5", "MEAN13", "MEANCS", "MEANBX", "OLDEAN"]
    seen = set()
    out = []
    for k in keys:
        bc = normalize_barcode(merged.get(k, ""))
        if bc and bc not in seen:
            seen.add(bc)
            out.append(bc)
    return "|".join(out)


# ----------------------------
# Canonical e-commerce fields
# ----------------------------
def build_canonical_fields(merged: Dict[str, Any]) -> Dict[str, Any]:
    """
    Uses your modern columns if present:
      Brand, Name, Description, Size, Price, Photo, Filename,
      Department, Sub-Department, Sub-Department Prefix, Active, Unit of Measurement, No. of item per pack, Weight/ Volume

    Falls back to MP_MER MEDESC where needed.
    """
    out: Dict[str, Any] = {}

    # Display name
    name = merged.get("Name", "")
    if not non_empty(name):
        name = merged.get("MEDESC", "")
    out["DisplayName"] = str(name).strip()

    out["Brand"] = str(merged.get("Brand", "")).strip()
    out["Department"] = str(merged.get("Department", "")).strip()
    out["SubDepartment"] = str(merged.get("Sub-Department", "")).strip()
    out["SubDeptPrefix"] = str(merged.get("Sub-Department Prefix", "")).strip()

    out["Size"] = str(merged.get("Size", "")).strip()
    out["UOM"] = str(merged.get("Unit of Measurement", "")).strip()

    out["PackCount"] = str(merged.get("No. of item per pack", "")).strip()
    out["WeightVolume"] = str(merged.get("Weight/ Volume", merged.get("Weight/ Volume", ""))).strip()

    # Pricing: use modern Price as SRP
    out["SRP"] = str(merged.get("Price", "")).strip()

    # Descriptions
    out["ShortDescription"] = ""  # optional later
    out["LongDescription"] = str(merged.get("Description", "")).strip()

    # Media
    out["ImageFilename"] = str(merged.get("Filename", "")).strip()
    out["ImageURL_Main"] = str(merged.get("Photo", "")).strip()  # if this is already a URL; if not, it's still useful as a placeholder

    # Flags
    active = str(merged.get("Active", "")).strip()
    out["Active"] = active if active else "Y"
    # Default to online visible when Active = Y
    out["OnlineVisible"] = "Y" if out["Active"].upper() in ("Y", "1", "TRUE", "YES") else "N"

    # Barcode derived
    out["DefaultBarcode"] = choose_default_barcode(merged)
    out["AllBarcodes"] = all_barcodes(merged)
    out["HasBarcode"] = "Y" if non_empty(out["DefaultBarcode"]) else "N"

    # Audit
    out["DataSource"] = "MP_MER+MERCH_MASTER"
    out["BuildTimestamp"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return out


def build_output_columns(modern_headers: List[str], legacy_fieldnames: List[str]) -> List[str]:
    """
    Output columns = Canonical fields first, then the modern columns, then legacy columns.
    This keeps PRODUCT_MASTER future-proof and auditable.
    """
    canonical = [
        "MERKEY",
        "DisplayName", "Brand",
        "Department", "SubDeptPrefix", "SubDepartment",
        "Size", "UOM", "PackCount", "WeightVolume",
        "SRP",
        "DefaultBarcode", "AllBarcodes", "HasBarcode",
        "LongDescription",
        "ImageURL_Main", "ImageFilename",
        "Active", "OnlineVisible",
        "DataSource", "BuildTimestamp",
    ]

    cols = []
    for c in canonical:
        if c not in cols:
            cols.append(c)

    # then modern headers (normalized)
    for c in modern_headers:
        c = clean_header(c)
        if c and c not in cols:
            cols.append(c)

    # then legacy fields
    for c in legacy_fieldnames:
        if c and c not in cols:
            cols.append(c)

    return cols


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB")
    ap.add_argument("--modern_csv", required=True, help="Path to MERCH_MASTER.csv")
    ap.add_argument("--out_csv", required=True, help="Output PRODUCT_MASTER.csv")
    ap.add_argument("--encoding", default="cp437", help="DBF text encoding (default: cp437)")
    args = ap.parse_args()

    modern_headers, modern = load_modern_master(args.modern_csv, key_field="MERKEY")
    print(f"Loaded modern master rows: {len(modern):,}")

    mp_update, legacy_fields, legacy_iter = dbf_iter_records(args.mp_mer, wanted_fields=None, encoding=args.encoding)
    print(f"MP_MER last update (DBF header): {mp_update.isoformat()}")

    out_cols = build_output_columns(modern_headers, legacy_fields)

    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)

    total_legacy = 0
    matched = 0
    written = 0

    with open(args.out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=out_cols, extrasaction="ignore")
        w.writeheader()

        for leg in legacy_iter:
            total_legacy += 1
            merkey = norm_key(leg.get("MERKEY", ""))
            if not merkey:
                continue
            leg["MERKEY"] = merkey

            mod = modern.get(merkey, {})
            if mod:
                matched += 1

            merged = merge_records(leg, mod)

            # add canonical fields
            canon = build_canonical_fields(merged)

            row = dict(merged)
            row.update(canon)
            row["MERKEY"] = merkey

            w.writerow({c: row.get(c, "") for c in out_cols})
            written += 1

    print(f"Legacy MP_MER rows read: {total_legacy:,}")
    print(f"Rows written: {written:,}")
    print(f"MERKEY matched with modern master: {matched:,}")
    print(f"Output: {args.out_csv}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())