#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
import struct
from typing import Any, Dict, List, Tuple


def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def to_float(v: Any) -> float:
    s = norm(v)
    if not s:
        return 0.0
    try:
        return float(s)
    except:
        # Some DBF numeric fields can contain weird spacing; last attempt
        try:
            return float(s.replace(",", ""))
        except:
            return 0.0


def fmt_price(val: float) -> str:
    # Keep blank for zero? You can choose.
    # For safety (and consistent Sheets usage), write as 2-decimal numeric string even if 0.00
    return f"{val:.2f}"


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
        # SSIMS files often behave best with latin-1 decode
        val = raw.decode("latin-1", errors="replace").strip()
        row[fld["name"]] = val
    return row


def build_price_index_from_mp_mer(mp_mer_path: str) -> Dict[str, Dict[str, float]]:
    fields, header_len, record_len = read_dbf_fields(mp_mer_path)

    need = {"MERKEY", "MEWHOP", "MERET2", "MERETP"}
    have = {f["name"] for f in fields}
    missing = sorted(list(need - have))
    if missing:
        raise RuntimeError(f"MP_MER is missing required fields: {missing}")

    idx: Dict[str, Dict[str, float]] = {}

    with open(mp_mer_path, "rb") as f:
        f.seek(header_len)
        while True:
            rec = f.read(record_len)
            if not rec or len(rec) < record_len:
                break
            if rec[0:1] == b"\x1A":
                break
            if rec[0:1] == b"*":  # deleted record
                continue

            row = parse_dbf_record(rec, fields)
            mk = norm(row.get("MERKEY"))
            if not mk:
                continue

            idx[mk] = {
                "MEWHOP": to_float(row.get("MEWHOP")),
                "MERET2": to_float(row.get("MERET2")),
                "MERETP": to_float(row.get("MERETP")),
            }

    return idx


def detect_csv_encoding(path: str) -> str:
    # Try utf-8-sig first, else latin-1
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            f.read(4096)
        return "utf-8-sig"
    except:
        return "latin-1"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB")
    ap.add_argument("--product_master_v2", required=True, help="Path to PRODUCT_MASTER_v2.csv")
    ap.add_argument("--out_csv", required=True, help="Output CSV path")
    args = ap.parse_args()

    mp_date = dbf_header_last_update(args.mp_mer)
    print(f"MP_MER last update (DBF header): {mp_date}")
    print("Building price index from MP_MER...")

    price_idx = build_price_index_from_mp_mer(args.mp_mer)
    print(f"Indexed MP_MER items: {len(price_idx):,}")

    enc = detect_csv_encoding(args.product_master_v2)
    print(f"Reading PRODUCT_MASTER_v2 with encoding: {enc}")

    updated = 0
    missing_in_mp = 0
    rows_out: List[Dict[str, str]] = []

    with open(args.product_master_v2, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        headers = r.fieldnames or []
        # Validate expected columns
        required_cols = ["MERKEY", "SRP_MODE1", "SRP_MODE2", "SRP_MODE3"]
        for c in required_cols:
            if c not in headers:
                raise RuntimeError(f"PRODUCT_MASTER_v2 is missing required column: {c}")

        for row in r:
            mk = norm(row.get("MERKEY"))

            if mk and mk in price_idx:
                p = price_idx[mk]
                row["SRP_MODE1"] = fmt_price(p["MEWHOP"])
                row["SRP_MODE2"] = fmt_price(p["MERET2"])
                row["SRP_MODE3"] = fmt_price(p["MERETP"])
                updated += 1
            else:
                missing_in_mp += 1

            # Optional metadata column (only if it already exists in v2)
            if "MP_MER_LAST_UPDATE" in headers:
                row["MP_MER_LAST_UPDATE"] = mp_date

            rows_out.append(row)

    os.makedirs(os.path.dirname(args.out_csv), exist_ok=True)

    # Always write utf-8 (with BOM optional). We'll write utf-8-sig for Excel friendliness.
    with open(args.out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        for row in rows_out:
            w.writerow(row)

    print("Done.")
    print(f"Rows read/written: {len(rows_out):,}")
    print(f"Rows updated (prices refreshed): {updated:,}")
    print(f"Rows missing in MP_MER index: {missing_in_mp:,}")
    print(f"Output: {args.out_csv}")


if __name__ == "__main__":
    main()