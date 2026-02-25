#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
generate_branch_inventory.py

Reads the latest snapshot of WI_LGR (DBF) from:
  D:\Projects\AnsonInventory\data\raw\wi_lgr_snapshots\WI_LGR_*.FPB

Computes branch-level on-hand (per MERKEY + DIRKEY):
  TOTAL_IN  = sum(IN_FIELDS)
  TOTAL_OUT = sum(OUT_FIELDS)
  ONHAND    = TOTAL_IN - TOTAL_OUT

User-confirmed:
  - ARS_FR is IN
  - BOR_RE is OUT

Adds branch name mapping:
  config\branch_mapping.csv (DIRKEY,BRANCH_NAME)

Outputs CSV to:
  data\processed\branch_inventory\BRANCH_INVENTORY_YYYY-MM-DD.csv
and also overwrites:
  data\processed\branch_inventory\BRANCH_INVENTORY_latest.csv

No external packages required.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ----------------------------
# PROJECT PATHS (EDIT IF NEEDED)
# ----------------------------
PROJECT_ROOT = r"D:\Projects\AnsonInventory"
SNAPSHOT_DIR = os.path.join(PROJECT_ROOT, "data", "raw", "wi_lgr_snapshots")
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "data", "processed", "branch_inventory")
BRANCH_MAP_CSV = os.path.join(PROJECT_ROOT, "config", "branch_mapping.csv")


# ----------------------------
# MOVEMENT FIELDS (LOCKED IN)
# ----------------------------
IN_FIELDS: List[str] = [
    "BFW_RE",
    "ARS_RE", "ARS_CN", "ARS_CO", "ARS_CW", "ARS_RP", "ARS_FR",  # ARS_FR is IN
    "LBR_BR",
    "SWD_XF", "SRQ_XF", "SXF_XF",
    "RTS_RE", "RTC_RE",
    "SAD_CR",
]

OUT_FIELDS: List[str] = [
    "PCS_RE",
    "LBR_LO",
    "SWD_XT", "SRQ_XT", "SXF_XT",
    "BOR_RE",  # BOR_RE is OUT
    "SAD_DR",
    "SLS_RT", "SLS_WD", "SLS_WP",
]


# ----------------------------
# STOCK CLASSIFICATION
# ----------------------------
def classify_stock(qty: float) -> str:
    # Tune thresholds anytime
    if qty <= 0:
        return "Out of Stock"
    if qty <= 3:
        return "Low Stock"
    if qty <= 11:
        return "Limited"
    return "In Stock"


# ----------------------------
# BRANCH MAP LOADER
# ----------------------------
def load_branch_map(path: str) -> Dict[str, str]:
    """
    Reads CSV with headers: DIRKEY, BRANCH_NAME
    Returns dict: {dirkey_str: branch_name}
    """
    if not os.path.exists(path):
        # Not fatal — we can still run without names
        return {}

    out: Dict[str, str] = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            k = str(row.get("DIRKEY", "")).strip()
            v = str(row.get("BRANCH_NAME", "")).strip()
            if k and v:
                out[k] = v
    return out


# ----------------------------
# LATEST SNAPSHOT PICKER
# ----------------------------
def get_latest_snapshot(snapshot_dir: str, pattern: str = "WI_LGR_*.FPB") -> str:
    files = glob.glob(os.path.join(snapshot_dir, pattern))
    if not files:
        raise FileNotFoundError(
            f"No snapshot files found in: {snapshot_dir}\n"
            f"Expected something like: {pattern}\n"
            f"Tip: Run copy_wi_lgr_snapshot.py first."
        )
    return max(files, key=os.path.getctime)


# ----------------------------
# MINIMAL DBF (dBase III) READER
# ----------------------------
def _read_u16_le(b: bytes) -> int:
    return b[0] | (b[1] << 8)

def _read_u32_le(b: bytes) -> int:
    return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)

def dbf_iter_records(
    path: str,
    wanted_fields: Optional[List[str]] = None,
    encoding: str = "cp437",
) -> Iterable[Tuple[dt.date, Dict[str, Any]]]:
    """
    Yield (last_update_date_from_header, record_dict) for each non-deleted record.
    Supports common DBF field types used by FoxPro/dBase.
    """
    with open(path, "rb") as f:
        header = f.read(32)
        if len(header) < 32:
            raise ValueError("File too small to be a DBF.")

        # DBF header: YY MM DD at bytes 1,2,3
        yy, mm, dd = header[1], header[2], header[3]

        # FIX: interpret 0-79 as 2000-2079, else 1900-1999
        year = (2000 + yy) if yy < 80 else (1900 + yy)
        last_update = dt.date(year, mm, dd)

        num_records = _read_u32_le(header[4:8])
        header_len = _read_u16_le(header[8:10])
        record_len = _read_u16_le(header[10:12])

        # Read field descriptors
        field_desc_bytes = f.read(header_len - 32)
        terminator_idx = field_desc_bytes.find(b"\x0D")
        if terminator_idx == -1:
            raise ValueError("DBF field descriptor terminator not found (0x0D).")

        desc = field_desc_bytes[:terminator_idx]
        fields: List[Dict[str, Any]] = []
        offset = 1  # deletion flag at start of record

        for i in range(0, len(desc), 32):
            chunk = desc[i:i+32]
            if len(chunk) < 32:
                break
            name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            ftype = chr(chunk[11])
            flen = chunk[16]
            fdec = chunk[17]
            fields.append({
                "name": name,
                "type": ftype,
                "length": flen,
                "decimals": fdec,
                "offset": offset,
            })
            offset += flen

        if wanted_fields is not None:
            wanted_set = set(wanted_fields)
            use_fields = [fd for fd in fields if fd["name"] in wanted_set]
        else:
            use_fields = fields

        # Seek to record area
        f.seek(header_len)

        def parse_field(raw: bytes, ftype: str) -> Any:
            if ftype == "C":  # character
                return raw.decode(encoding, errors="ignore").strip()
            if ftype in ("N", "F"):  # numeric/float
                s = raw.decode("ascii", errors="ignore").strip()
                if not s:
                    return 0.0
                try:
                    return float(s)
                except ValueError:
                    return 0.0
            if ftype == "L":  # logical
                ch = raw[:1].upper()
                return ch in (b"Y", b"T")
            if ftype == "D":  # date YYYYMMDD
                s = raw.decode("ascii", errors="ignore").strip()
                if len(s) == 8 and s.isdigit():
                    return dt.date(int(s[0:4]), int(s[4:6]), int(s[6:8]))
                return None
            return raw.decode(encoding, errors="ignore").strip()

        for _ in range(num_records):
            rec_bytes = f.read(record_len)
            if len(rec_bytes) < record_len:
                break
            if rec_bytes[0:1] == b"*":
                continue  # deleted row

            rec: Dict[str, Any] = {}
            for fd in use_fields:
                start = fd["offset"]
                end = start + fd["length"]
                rec[fd["name"]] = parse_field(rec_bytes[start:end], fd["type"])

            yield last_update, rec


# ----------------------------
# MAIN COMPUTATION
# ----------------------------
def compute_branch_inventory(dbf_path: str, encoding: str = "cp437") -> Tuple[dt.date, Dict[Tuple[str, str], Tuple[float, float]]]:
    required_keys = ["MERKEY", "DIRKEY"]
    wanted = list(set(required_keys + IN_FIELDS + OUT_FIELDS))

    agg: Dict[Tuple[str, str], List[float]] = {}
    last_update: Optional[dt.date] = None

    for upd, rec in dbf_iter_records(dbf_path, wanted_fields=wanted, encoding=encoding):
        if last_update is None:
            last_update = upd

        merkey = str(rec.get("MERKEY", "")).strip()
        dirkey = str(rec.get("DIRKEY", "")).strip()
        if not merkey or not dirkey:
            continue

        total_in = 0.0
        for col in IN_FIELDS:
            v = rec.get(col, 0.0)
            try:
                total_in += float(v)
            except (TypeError, ValueError):
                pass

        total_out = 0.0
        for col in OUT_FIELDS:
            v = rec.get(col, 0.0)
            try:
                total_out += float(v)
            except (TypeError, ValueError):
                pass

        key = (merkey, dirkey)
        if key not in agg:
            agg[key] = [0.0, 0.0]
        agg[key][0] += total_in
        agg[key][1] += total_out

    if last_update is None:
        last_update = dt.date.today()

    out = {k: (v[0], v[1]) for k, v in agg.items()}
    return last_update, out


def write_outputs(
    agg: Dict[Tuple[str, str], Tuple[float, float]],
    last_update: dt.date,
    out_dir: str,
    branch_map: Dict[str, str],
) -> Tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)

    dated_path = os.path.join(out_dir, f"BRANCH_INVENTORY_{last_update.isoformat()}.csv")
    latest_path = os.path.join(out_dir, "BRANCH_INVENTORY_latest.csv")

    headers = [
        "MERKEY",
        "DIRKEY",
        "BRANCH_NAME",
        "TOTAL_IN",
        "TOTAL_OUT",
        "ONHAND_QTY",
        "AVAILABILITY_STATUS",
        "LAST_UPDATED_DATE",
    ]

    def _write_csv(path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(headers)
            for (merkey, dirkey), (tin, tout) in sorted(agg.items()):
                onhand = tin - tout
                status = classify_stock(onhand)
                branch_name = branch_map.get(dirkey, "")
                w.writerow([
                    merkey,
                    dirkey,
                    branch_name,
                    f"{tin:.2f}",
                    f"{tout:.2f}",
                    f"{onhand:.2f}",
                    status,
                    last_update.isoformat(),
                ])

    _write_csv(dated_path)
    _write_csv(latest_path)
    return dated_path, latest_path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot_dir", default=SNAPSHOT_DIR)
    ap.add_argument("--output_dir", default=OUTPUT_DIR)
    ap.add_argument("--branch_map", default=BRANCH_MAP_CSV)
    ap.add_argument("--encoding", default="cp437")
    ap.add_argument("--pattern", default="WI_LGR_*.FPB")
    ap.add_argument("--input", default="", help="Optional: explicitly set a specific snapshot file path")
    args = ap.parse_args()

    branch_map = load_branch_map(args.branch_map)
    if branch_map:
        print(f"Loaded branch map: {len(branch_map):,} DIRKEY entries")
    else:
        print("Branch map not found or empty (will output blank BRANCH_NAME)")

    if args.input:
        dbf_path = args.input
        if not os.path.exists(dbf_path):
            raise FileNotFoundError(f"--input file not found: {dbf_path}")
    else:
        dbf_path = get_latest_snapshot(args.snapshot_dir, args.pattern)

    print(f"Using snapshot: {dbf_path}")

    last_update, agg = compute_branch_inventory(dbf_path, encoding=args.encoding)
    dated_csv, latest_csv = write_outputs(agg, last_update, args.output_dir, branch_map)

    print(f"DBF last update date (header): {last_update.isoformat()}")
    print(f"Wrote rows: {len(agg):,}")
    print(f"Output (dated):  {dated_csv}")
    print(f"Output (latest): {latest_csv}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())