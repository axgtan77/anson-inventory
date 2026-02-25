#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
build_product_master_v3_prices_barcodes.py

Build 1-row-per-MERKEY PRODUCT_MASTER by merging:
  1) MP_MER.FPB (authoritative)
  2) MERCH_MASTER.csv (modern enrichment)

TRPACK price modes:
  Mode 1 (case)   -> MEWHOP
  Mode 2 (inner)  -> MERET2
  Mode 3 (piece)  -> MERETP

TRPACK barcode modes (your setup):
  Mode 1 (case)   -> SUSTK1
  Mode 2 (inner)  -> SUSTK2
  Mode 3 (piece)  -> SUSTOK

DefaultBarcode and AllBarcodes are derived from these mode barcodes (plus optional fallbacks).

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
# DBF reader (FoxPro-safe)
# ----------------------------
def _read_u16_le(b: bytes) -> int:
    return b[0] | (b[1] << 8)

def _read_u32_le(b: bytes) -> int:
    return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)

def dbf_read_field_defs(f, header_len: int) -> List[Dict[str, Any]]:
    if header_len < 33 or (header_len - 33) % 32 != 0:
        raise ValueError(f"Unexpected DBF header_len={header_len} (not standard layout).")
    num_fields = (header_len - 33) // 32
    desc = f.read(num_fields * 32)
    if len(desc) != num_fields * 32:
        raise ValueError("Could not read full DBF field descriptor block.")

    fields = []
    offset = 1
    for i in range(num_fields):
        chunk = desc[i*32:(i+1)*32]
        name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        ftype = chr(chunk[11])
        flen = chunk[16]
        fdec = chunk[17]
        fields.append({"name": name, "type": ftype, "length": flen, "decimals": fdec, "offset": offset})
        offset += flen

    _ = f.read(1)  # terminator
    return fields

def dbf_iter_records(
    path: str,
    wanted_fields: Optional[List[str]] = None,
    encoding: str = "cp437",
) -> Tuple[dt.date, List[str], Iterable[Dict[str, Any]]]:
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
            return raw.decode("ascii", errors="ignore").strip()
        if ftype == "L":
            ch = raw[:1].upper()
            return "Y" if ch in (b"Y", b"T") else "N"
        if ftype == "D":
            return raw.decode("ascii", errors="ignore").strip()
        return raw.decode(encoding, errors="ignore").strip()

    def iterator() -> Iterable[Dict[str, Any]]:
        try:
            for _ in range(num_records):
                rec_bytes = f.read(record_len)
                if len(rec_bytes) < record_len:
                    break
                if rec_bytes[0:1] == b"*":
                    continue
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
# CSV helpers
# ----------------------------
def norm_key(x: Any) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s

def non_empty(v: Any) -> bool:
    return str(v).strip() != ""

def clean_header(h: str) -> str:
    h = h.replace("\ufeff", "")
    h = h.replace("\r", " ").replace("\n", " ").strip()
    h = re.sub(r"\s+", " ", h)
    return h

def load_modern_master(csv_path: str, key_field: str = "MERKEY") -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        raw_reader = csv.reader(f)
        raw_headers = next(raw_reader)
        headers = [clean_header(h) for h in raw_headers]

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        orig_headers = r.fieldnames or []
        orig_to_clean = {orig: clean_header(orig) for orig in orig_headers}

        out: Dict[str, Dict[str, Any]] = {}
        for row in r:
            cleaned_row = {orig_to_clean[k]: (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
            k = norm_key(cleaned_row.get(key_field, ""))
            if not k:
                continue
            out[k] = cleaned_row

    return headers, out

def merge_records(legacy: Dict[str, Any], modern: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(legacy)
    for k, v in modern.items():
        if non_empty(v):
            out[k] = v
        elif k not in out:
            out[k] = v
    return out


# ----------------------------
# Barcode logic (TRPACK-mode aware)
# ----------------------------
# allow 8-14 digits, but also allow leading zeros
_BARCODE_DIGITS = re.compile(r"^\d{8,14}$")

def normalize_barcode(s: Any) -> str:
    s = str(s).strip()
    s = re.sub(r"\s+", "", s)
    if s.endswith(".0"):
        s = s[:-2]
    return s if _BARCODE_DIGITS.match(s) else ""

def unique_join(values: List[str], sep: str = "|") -> str:
    seen = set()
    out = []
    for v in values:
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return sep.join(out)

def derive_barcodes(merged: Dict[str, Any], default_price_mode: int) -> Dict[str, str]:
    """
    Uses your authoritative mode barcode fields:
      Mode1 -> SUSTK1
      Mode2 -> SUSTK2
      Mode3 -> SUSTOK
    DefaultBarcode follows website default price mode.
    """
    m1 = normalize_barcode(merged.get("SUSTK1", ""))
    m2 = normalize_barcode(merged.get("SUSTK2", ""))
    m3 = normalize_barcode(merged.get("SUSTOK", ""))

    # Optional fallbacks if mode fields are blank
    # (kept but low priority)
    fallbacks = []
    for k in ["BARCD1", "BARCD2", "BARCD3", "BARCD4", "BARCD5", "MEAN13", "MEANCS", "MEANBX", "OLDEAN"]:
        fb = normalize_barcode(merged.get(k, ""))
        if fb:
            fallbacks.append(fb)

    all_codes = unique_join([m3, m2, m1] + fallbacks)

    if default_price_mode == 1:
        default = m1 or m3 or m2 or (fallbacks[0] if fallbacks else "")
    elif default_price_mode == 2:
        default = m2 or m3 or m1 or (fallbacks[0] if fallbacks else "")
    else:
        default = m3 or m2 or m1 or (fallbacks[0] if fallbacks else "")

    return {
        "BARCODE_MODE1": m1,
        "BARCODE_MODE2": m2,
        "BARCODE_MODE3": m3,
        "DefaultBarcode": default,
        "AllBarcodes": all_codes,
        "HasBarcode": "Y" if default else "N",
    }


# ----------------------------
# Price logic (TRPACK modes)
# ----------------------------
def to_price_str(x: Any) -> str:
    s = str(x).strip()
    return s if s else ""

def pick_default_price(mode: int, m1: str, m2: str, m3: str) -> str:
    if mode == 1:
        return m1
    if mode == 2:
        return m2
    return m3


# ----------------------------
# Canonical fields
# ----------------------------
def build_canonical_fields(merged: Dict[str, Any], default_price_mode: int) -> Dict[str, Any]:
    out: Dict[str, Any] = {}

    # Name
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
    out["WeightVolume"] = str(merged.get("Weight/ Volume", "")).strip()

    out["LongDescription"] = str(merged.get("Description", "")).strip()
    out["ImageFilename"] = str(merged.get("Filename", "")).strip()
    out["ImageURL_Main"] = str(merged.get("Photo", "")).strip()

    active = str(merged.get("Active", "")).strip()
    out["Active"] = active if active else "Y"
    out["OnlineVisible"] = "Y" if out["Active"].upper() in ("Y", "1", "TRUE", "YES") else "N"

    # Prices from MP_MER
    out["SRP_MODE1"] = to_price_str(merged.get("MEWHOP", ""))
    out["SRP_MODE2"] = to_price_str(merged.get("MERET2", ""))
    out["SRP_MODE3"] = to_price_str(merged.get("MERETP", ""))

    out["SRP_DEFAULT_MODE"] = str(default_price_mode)
    out["SRP_DEFAULT"] = pick_default_price(default_price_mode, out["SRP_MODE1"], out["SRP_MODE2"], out["SRP_MODE3"])

    # Barcodes (mode-aware)
    out.update(derive_barcodes(merged, default_price_mode))

    out["DataSource"] = "MP_MER+MERCH_MASTER"
    out["BuildTimestamp"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return out


def build_output_columns(modern_headers: List[str], legacy_fieldnames: List[str]) -> List[str]:
    canonical = [
        "MERKEY",
        "DisplayName", "Brand",
        "Department", "SubDeptPrefix", "SubDepartment",
        "Size", "UOM", "PackCount", "WeightVolume",
        "SRP_MODE1", "SRP_MODE2", "SRP_MODE3",
        "SRP_DEFAULT_MODE", "SRP_DEFAULT",
        "BARCODE_MODE1", "BARCODE_MODE2", "BARCODE_MODE3",
        "DefaultBarcode", "AllBarcodes", "HasBarcode",
        "LongDescription",
        "ImageURL_Main", "ImageFilename",
        "Active", "OnlineVisible",
        "DataSource", "BuildTimestamp",
    ]

    cols: List[str] = []
    for c in canonical:
        if c not in cols:
            cols.append(c)

    for c in modern_headers:
        c = clean_header(c)
        if c and c not in cols:
            cols.append(c)

    for c in legacy_fieldnames:
        if c and c not in cols:
            cols.append(c)

    return cols


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True)
    ap.add_argument("--modern_csv", required=True)
    ap.add_argument("--out_csv", required=True)
    ap.add_argument("--default_price_mode", type=int, default=3, choices=[1, 2, 3],
                    help="Website default (1=case,2=inner,3=piece). Default=3.")
    ap.add_argument("--encoding", default="cp437")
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

            canon = build_canonical_fields(merged, default_price_mode=args.default_price_mode)
            row = dict(merged)
            row.update(canon)
            row["MERKEY"] = merkey

            w.writerow({c: row.get(c, "") for c in out_cols})
            written += 1

    print(f"Legacy MP_MER rows read: {total_legacy:,}")
    print(f"Rows written: {written:,}")
    print(f"MERKEY matched with modern master: {matched:,}")
    print(f"Default website mode used (price+barcode): {args.default_price_mode}")
    print(f"Output: {args.out_csv}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())