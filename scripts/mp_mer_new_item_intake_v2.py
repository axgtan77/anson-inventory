#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MP_MER New Item Intake (v2)
---------------------------
Find MERKEYs that exist in MP_MER.FPB but do NOT exist in your current master (MERCH_MASTER.csv and/or catalog.db),
then write an encoder queue CSV.

What's new in v2:
- Optional Activity_24M filter (recommended): keep only items where Activity_24M.Active_24M is truthy.
- Optional "only show items NOT in MERCH_MASTER BUT active in last 24 months" workflow to avoid huge queues.
- Safer DBF header date parsing: tries 1900+YY and 2000+YY, picks the more plausible year.

Usage (recommended):

  python mp_mer_new_item_intake_v2.py ^
    --mp_mer <path_to_MP_MER.FPB> ^
    --merch_master <path_to_MERCH_MASTER.csv> ^
    --activity_24m_csv <path_to_Operational_Master_Active_24M.csv> ^
    --only_active_24m ^
    --out_csv <path_to_output_csv>

If you want the full (possibly huge) queue, omit --only_active_24m.
"""

import argparse
import csv
import os
import sqlite3
import struct
from datetime import datetime
from typing import Any, Dict, List, Tuple, Set, Optional


def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def truthy(v: Any) -> bool:
    s = norm(v).lower()
    return s in {"1", "true", "t", "yes", "y", "x", "xx"}


def dbf_header_last_update(fp: str) -> str:
    with open(fp, "rb") as f:
        hdr = f.read(32)
    yy, mm, dd = hdr[1], hdr[2], hdr[3]

    y1 = 1900 + yy
    y2 = 2000 + yy

    now_y = datetime.now().year
    candidates = [y for y in (y2, y1) if 2000 <= y <= now_y + 1]
    yyyy = candidates[0] if candidates else y1
    return f"{yyyy:04d}-{mm:02d}-{dd:02d}"


def read_dbf_fields(fp: str) -> Tuple[List[Dict[str, Any]], int, int]:
    with open(fp, "rb") as f:
        hdr = f.read(32)
        header_len = struct.unpack("<H", hdr[8:10])[0]
        record_len = struct.unpack("<H", hdr[10:12])[0]

        f.seek(32)
        fields = []
        offset = 1  # delete flag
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
        row[fld["name"]] = raw.decode("latin-1", errors="replace").strip()
    return row


def iter_mp_mer_minimal(mp_mer_path: str) -> Tuple[str, List[Dict[str, str]]]:
    fields, header_len, record_len = read_dbf_fields(mp_mer_path)
    have = {f["name"] for f in fields}
    need = {"MERKEY", "MEDESC"}
    missing = sorted(list(need - have))
    if missing:
        raise RuntimeError(f"MP_MER missing required fields: {missing}")

    mp_date = dbf_header_last_update(mp_mer_path)
    rows: List[Dict[str, str]] = []
    with open(mp_mer_path, "rb") as f:
        f.seek(header_len)
        while True:
            rec = f.read(record_len)
            if not rec or len(rec) < record_len:
                break
            if rec[0:1] == b"\x1A":
                break
            if rec[0:1] == b"*":
                continue

            r = parse_dbf_record(rec, fields)
            mk = norm(r.get("MERKEY"))
            if not mk:
                continue
            rows.append({"MERKEY": mk, "MEDESC": norm(r.get("MEDESC"))})
    return mp_date, rows


def detect_csv_encoding(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            f.read(4096)
        return "utf-8-sig"
    except Exception:
        return "latin-1"


def load_merkeys_from_merch_master(csv_path: str) -> Set[str]:
    enc = detect_csv_encoding(csv_path)
    with open(csv_path, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        if not r.fieldnames or "MERKEY" not in r.fieldnames:
            raise RuntimeError("MERCH_MASTER.csv must contain a MERKEY header.")
        return {norm(row.get("MERKEY")) for row in r if norm(row.get("MERKEY"))}


def ensure_db_schema(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            MERKEY TEXT PRIMARY KEY,
            DisplayName TEXT,
            Brand TEXT,
            Department TEXT,
            SubDeptPrefix TEXT,
            SubDepartment TEXT,
            Size TEXT,
            UOM TEXT,
            PackCount TEXT,
            WeightVolume TEXT,
            Description TEXT,
            Photo TEXT,
            Active TEXT,
            UpdatedAt TEXT
        )
        """
    )
    conn.commit()


def load_merkeys_from_db(db_path: str) -> Set[str]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    ensure_db_schema(conn)
    cur = conn.cursor()
    rows = cur.execute("SELECT MERKEY FROM products").fetchall()
    conn.close()
    return {norm(r["MERKEY"]) for r in rows if norm(r["MERKEY"])}


def load_active24m_merkeys(activity_csv: str) -> Set[str]:
    enc = detect_csv_encoding(activity_csv)
    with open(activity_csv, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        if not r.fieldnames or "MERKEY" not in r.fieldnames:
            raise RuntimeError("Activity_24M CSV must contain MERKEY header.")
        active_col = "Active_24M" if "Active_24M" in (r.fieldnames or []) else None
        if not active_col:
            raise RuntimeError("Activity_24M CSV missing Active_24M column.")
        out = set()
        for row in r:
            mk = norm(row.get("MERKEY"))
            if mk and truthy(row.get(active_col)):
                out.add(mk)
        return out


def write_queue_csv(out_path: str, new_rows: List[Dict[str, str]], mp_date: str, note: str) -> None:
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    headers = [
        "MERKEY",
        "MEDESC",
        "QueueStatus",
        "NeedsEncoderUpdate",
        "DisplayName_Suggested",
        "Description_Suggested",
        "Brand",
        "Department",
        "SubDeptPrefix",
        "SubDepartment",
        "Size",
        "UOM",
        "PackCount",
        "WeightVolume",
        "Photo",
        "Notes",
        "MP_MER_LAST_UPDATE",
        "QueueCreatedAt",
    ]
    now_iso = datetime.now().isoformat(timespec="seconds")
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for r in new_rows:
            medesc = r.get("MEDESC", "")
            w.writerow({
                "MERKEY": r["MERKEY"],
                "MEDESC": medesc,
                "QueueStatus": "NEW",
                "NeedsEncoderUpdate": "YES",
                "DisplayName_Suggested": medesc,
                "Description_Suggested": medesc,
                "Brand": "",
                "Department": "",
                "SubDeptPrefix": "",
                "SubDepartment": "",
                "Size": "",
                "UOM": "",
                "PackCount": "",
                "WeightVolume": "",
                "Photo": "",
                "Notes": note,
                "MP_MER_LAST_UPDATE": mp_date,
                "QueueCreatedAt": now_iso,
            })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB")
    ap.add_argument("--merch_master", default="", help="Path to MERCH_MASTER.csv (optional)")
    ap.add_argument("--db", default="", help="Path to catalog.db (optional)")
    ap.add_argument("--activity_24m_csv", default="", help="Path to Operational_Master_Active_24M.csv (optional)")
    ap.add_argument("--only_active_24m", action="store_true", help="If set, keep only items Active_24M==truthy")
    ap.add_argument("--out_csv", required=True, help="Output queue CSV path")
    args = ap.parse_args()

    if not args.merch_master and not args.db:
        raise SystemExit("ERROR: Provide at least one of --merch_master or --db to compare against.")

    mp_date, mp_rows = iter_mp_mer_minimal(args.mp_mer)
    mp_by_merkey = {r["MERKEY"]: r for r in mp_rows}
    mp_merkeys = set(mp_by_merkey.keys())

    print(f"MP_MER last update (header): {mp_date}")
    print(f"MP_MER MERKEY count: {len(mp_merkeys):,}")

    existing: Set[str] = set()
    if args.merch_master:
        mm = load_merkeys_from_merch_master(args.merch_master)
        existing |= mm
        print(f"MERCH_MASTER MERKEY count: {len(mm):,}")

    if args.db:
        dbk = load_merkeys_from_db(args.db)
        existing |= dbk
        print(f"DB MERKEY count: {len(dbk):,} (union now {len(existing):,})")

    new_keys = mp_merkeys - existing

    note = "New item from MP_MER"
    if args.only_active_24m:
        if not args.activity_24m_csv:
            raise SystemExit("ERROR: --only_active_24m requires --activity_24m_csv <path>")
        active_set = load_active24m_merkeys(args.activity_24m_csv)
        before = len(new_keys)
        new_keys = new_keys & active_set
        note = "New item from MP_MER AND Active_24M==True"
        print(f"Active_24M MERKEY count: {len(active_set):,}")
        print(f"Filtered new keys by Active_24M: {before:,} -> {len(new_keys):,}")

    new_keys_sorted = sorted(list(new_keys), key=lambda x: (len(x), x))
    new_rows = [mp_by_merkey[k] for k in new_keys_sorted]

    print(f"New MERKEYs found (after filters): {len(new_rows):,}")
    write_queue_csv(args.out_csv, new_rows, mp_date, note)
    print(f"Wrote queue CSV: {args.out_csv}")

    summary_path = os.path.splitext(args.out_csv)[0] + "_summary.txt"
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write(f"MP_MER_LAST_UPDATE={mp_date}\n")
        f.write(f"MP_MER_MERKEYS={len(mp_merkeys)}\n")
        f.write(f"EXISTING_MASTER_MERKEYS={len(existing)}\n")
        f.write(f"NEW_ITEMS={len(new_rows)}\n")
        f.write(f"OUT_CSV={args.out_csv}\n")
    print(f"Wrote summary: {summary_path}")


if __name__ == "__main__":
    main()
