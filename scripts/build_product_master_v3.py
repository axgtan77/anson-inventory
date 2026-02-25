#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
import struct
from datetime import date
from typing import Dict, Any, List, Tuple


# ----------------------------
# Helpers
# ----------------------------
def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def to_float(v: Any) -> float:
    s = norm(v)
    if not s:
        return 0.0
    try:
        return float(s)
    except:
        return 0.0


def dbf_header_last_update(fp: str) -> str:
    # DBF header stores date at bytes 1-3: YY MM DD (YY = year-1900)
    with open(fp, "rb") as f:
        hdr = f.read(32)
    yy, mm, dd = hdr[1], hdr[2], hdr[3]
    yyyy = 1900 + yy
    return f"{yyyy:04d}-{mm:02d}-{dd:02d}"


def read_dbf_fields(fp: str) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Returns (fields, header_len, record_len)
    fields: list of dict {name, type, length, dec, offset}
    """
    with open(fp, "rb") as f:
        hdr = f.read(32)
        header_len = struct.unpack("<H", hdr[8:10])[0]
        record_len = struct.unpack("<H", hdr[10:12])[0]

        # field descriptors begin at byte 32, end at 0x0D terminator
        f.seek(32)
        fields = []
        offset = 1  # record starts with delete flag
        while True:
            desc = f.read(32)
            if not desc or desc[0] == 0x0D:
                break
            name = desc[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            ftype = chr(desc[11])
            flen = desc[16]
            fdec = desc[17]
            fields.append({"name": name, "type": ftype, "length": flen, "dec": fdec, "offset": offset})
            offset += flen

    return fields, header_len, record_len


def parse_dbf_record(buf: bytes, fields: List[Dict[str, Any]]) -> Dict[str, str]:
    row = {}
    for fld in fields:
        start = fld["offset"]
        end = start + fld["length"]
        raw = buf[start:end]
        if fld["type"] in ("C", "D", "L"):
            val = raw.decode("latin-1", errors="replace").strip()
        else:
            # numeric
            val = raw.decode("latin-1", errors="replace").strip()
        row[fld["name"]] = val
    return row


def iter_dbf(fp: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    fields, header_len, record_len = read_dbf_fields(fp)
    rows = []
    with open(fp, "rb") as f:
        f.seek(header_len)
        while True:
            rec = f.read(record_len)
            if not rec or len(rec) < record_len:
                break
            if rec[0:1] == b"\x1A":
                break
            if rec[0:1] == b"*":  # deleted
                continue
            rows.append(parse_dbf_record(rec, fields))
    return fields, rows


def detect_csv_encoding(path: str) -> str:
    # try utf-8-sig first, fall back to latin-1
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            f.read(4096)
        return "utf-8-sig"
    except:
        return "latin-1"


# ----------------------------
# Main
# ----------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB")
    ap.add_argument("--modern_csv", required=True, help="Path to MERCH_MASTER.csv (modern fields)")
    ap.add_argument("--out_csv", required=True, help="Output PRODUCT_MASTER_v3.csv")
    args = ap.parse_args()

    mp_mer_path = args.mp_mer
    modern_csv_path = args.modern_csv
    out_csv_path = args.out_csv

    print(f"MP_MER: {mp_mer_path}")
    print(f"Modern CSV: {modern_csv_path}")

    mp_date = dbf_header_last_update(mp_mer_path)
    print(f"MP_MER last update (DBF header): {mp_date}")

    # Read modern master
    enc = detect_csv_encoding(modern_csv_path)
    print(f"Modern master encoding detected/used: {enc}")

    modern_by_merkey: Dict[str, Dict[str, str]] = {}
    modern_headers: List[str] = []
    with open(modern_csv_path, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        modern_headers = r.fieldnames or []
        for row in r:
            mk = norm(row.get("MERKEY"))
            if mk:
                modern_by_merkey[mk] = row

    print(f"Loaded modern master rows: {len(modern_by_merkey):,}")

    # Read MP_MER dbf
    mp_fields, mp_rows = iter_dbf(mp_mer_path)
    print(f"Legacy MP_MER rows read: {len(mp_rows):,}")

    # Choose output headers:
    # - Keep all modern headers
    # - Ensure core legacy fields exist
    # - Ensure SRP fields exist (we will update from MP_MER)
    base_headers = []
    seen = set()

    def addh(h):
        if h not in seen:
            base_headers.append(h)
            seen.add(h)

    # Common fields we want in output
    for h in ["MERKEY", "MEDESC", "Brand", "Name", "Description", "Size", "Photo"]:
        addh(h)

    # Include all modern headers after that
    for h in modern_headers:
        addh(h)

    # Ensure SRP columns exist (these are the ones your template uses)
    for h in ["SRP_MODE1", "SRP_MODE2", "SRP_MODE3"]:
        addh(h)

    # Optional but useful metadata
    addh("MP_MER_LAST_UPDATE")

    # Build output
    out_rows = []
    matched_modern = 0

    for mp in mp_rows:
        mk = norm(mp.get("MERKEY"))
        if not mk:
            continue

        modern = modern_by_merkey.get(mk)
        row: Dict[str, Any] = {}

        # Start with modern row if exists (so you keep your e-commerce fields)
        if modern:
            row.update(modern)
            matched_modern += 1

        # Always overwrite/ensure MERKEY + MEDESC from MP_MER
        row["MERKEY"] = mk
        row["MEDESC"] = norm(mp.get("MEDESC"))

        # If modern Name is empty, use MEDESC as Name
        if not norm(row.get("Name")):
            row["Name"] = row["MEDESC"]

        # If modern Description empty, use MEDESC (safe default)
        if not norm(row.get("Description")):
            row["Description"] = row["MEDESC"]

        # --- PRICE: always from MP_MER (source of truth)
        # Mode 1 = whole case  -> MEWHOP
        # Mode 2 = inner pack  -> MERET2
        # Mode 3 = piece       -> MERETP
        row["SRP_MODE1"] = f"{to_float(mp.get('MEWHOP')):.2f}"
        row["SRP_MODE2"] = f"{to_float(mp.get('MERET2')):.2f}"
        row["SRP_MODE3"] = f"{to_float(mp.get('MERETP')):.2f}"

        row["MP_MER_LAST_UPDATE"] = mp_date

        # Ensure output has all headers
        out_rows.append(row)

    # Write output
    os.makedirs(os.path.dirname(out_csv_path), exist_ok=True)
    with open(out_csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=base_headers, extrasaction="ignore")
        w.writeheader()
        for r in out_rows:
            # fill missing headers with blanks
            for h in base_headers:
                if h not in r:
                    r[h] = ""
            w.writerow(r)

    print(f"Rows written: {len(out_rows):,}")
    print(f"MERKEY matched with modern master: {matched_modern:,}")
    print(f"Output: {out_csv_path}")


if __name__ == "__main__":
    main()