#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
from typing import Any, Dict, List, Tuple

HOUSE_PREFIXES = ("400100", "400200")


def norm(s: Any) -> str:
    s = "" if s is None else str(s)
    return s.strip()


def is_house_barcode(bc: str) -> bool:
    bc = norm(bc)
    return any(bc.startswith(p) for p in HOUSE_PREFIXES)


def choose_canonical(merkey: str, b1: str, b2: str, b3: str) -> Tuple[str, str]:
    """
    CanonicalBarcode rule:
      Mode3 -> Mode2 -> Mode1 -> MERKEY
    Returns (canonical, source)
    """
    b3 = norm(b3)
    b2 = norm(b2)
    b1 = norm(b1)
    merkey = norm(merkey)

    if b3:
        return b3, "MODE3"
    if b2:
        return b2, "MODE2"
    if b1:
        return b1, "MODE1"
    return merkey, "MERKEY"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in_csv", required=True, help="Existing PRODUCT_MASTER.csv")
    ap.add_argument("--out_csv", required=True, help="New PRODUCT_MASTER_v2.csv")
    args = ap.parse_args()

    with open(args.in_csv, "r", encoding="utf-8", errors="replace", newline="") as f:
        r = csv.DictReader(f)
        in_headers = r.fieldnames or []
        rows = list(r)

    # New columns to add
    new_cols = [
        "CanonicalBarcode",
        "CanonicalBarcode_Source",
        "CanonicalBarcode_IsHouse",
    ]

    out_headers = list(in_headers)
    for c in new_cols:
        if c not in out_headers:
            out_headers.append(c)

    changed = 0
    total = 0
    missing_all_modes = 0

    for row in rows:
        total += 1
        merkey = norm(row.get("MERKEY", ""))
        b1 = norm(row.get("BARCODE_MODE1", ""))
        b2 = norm(row.get("BARCODE_MODE2", ""))
        b3 = norm(row.get("BARCODE_MODE3", ""))

        canonical, src = choose_canonical(merkey, b1, b2, b3)
        if not (b1 or b2 or b3):
            missing_all_modes += 1

        old = norm(row.get("CanonicalBarcode", ""))
        if old != canonical:
            changed += 1

        row["CanonicalBarcode"] = canonical
        row["CanonicalBarcode_Source"] = src
        row["CanonicalBarcode_IsHouse"] = "Y" if is_house_barcode(canonical) else "N"

    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)
    with open(args.out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=out_headers, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({h: row.get(h, "") for h in out_headers})

    print(f"Read rows: {total:,}")
    print(f"Rows updated/filled CanonicalBarcode: {changed:,}")
    print(f"Rows with no mode barcodes (fallback to MERKEY): {missing_all_modes:,}")
    print(f"Wrote: {args.out_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())