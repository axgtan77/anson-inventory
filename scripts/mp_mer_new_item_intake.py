#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MP_MER New Item Intake
----------------------
Find MERKEYs that exist in MP_MER.FPB but do NOT exist in your current catalog master,
then generate an encoder queue CSV for enrichment (name/description/photo/etc.).

Supports two "current master" sources:
  A) MERCH_MASTER.csv (CSV-first workflow)
  B) SQLite DB (catalog.db) used by the local web app (optional)

Outputs:
  - New_Items_From_MP_MER.csv (encoder queue)
  - Optional: inserts placeholders into SQLite DB (if --db + --insert_into_db)

Usage (CSV-first) example (use your own paths):

  python mp_mer_new_item_intake.py ^
    --mp_mer <path_to_MP_MER.FPB> ^
    --merch_master <path_to_MERCH_MASTER.csv> ^
    --out_csv <path_to_output_csv>

Usage with local web app DB (optional placeholder insert):

  python mp_mer_new_item_intake.py ^
    --mp_mer <path_to_MP_MER.FPB> ^
    --db <path_to_catalog.db> ^
    --out_csv <path_to_output_csv> ^
    --insert_into_db

NOTE: This script never deletes anything. It only discovers "new" items.
"""
import argparse
import csv
import os
import sqlite3
import struct
from datetime import datetime
from typing import Any, Dict, List, Tuple, Set


def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def dbf_header_last_update(fp: str) -> str:
    with open(fp, "rb") as f:
        hdr = f.read(32)
    yy, mm, dd = hdr[1], hdr[2], hdr[3]
    yyyy = 1900 + yy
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


def insert_placeholders_into_db(db_path: str, new_rows: List[Dict[str, str]]) -> int:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    ensure_db_schema(conn)
    cur = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    inserted = 0
    for r in new_rows:
        mk = r["MERKEY"]
        if cur.execute("SELECT 1 FROM products WHERE MERKEY = ?", (mk,)).fetchone():
            continue
        medesc = r.get("MEDESC", "")
        cur.execute(
            """
            INSERT INTO products (
                MERKEY, DisplayName, Brand, Department, SubDeptPrefix, SubDepartment,
                Size, UOM, PackCount, WeightVolume, Description, Photo, Active, UpdatedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mk,
                medesc,
                "", "", "", "",
                "", "", "", "",
                medesc,
                "",
                "",  # Active blank so it doesn't publish automatically
                now,
            ),
        )
        inserted += 1

    conn.commit()
    conn.close()
    return inserted


def write_queue_csv(out_path: str, new_rows: List[Dict[str, str]], mp_date: str) -> None:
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
                "Notes": "",
                "MP_MER_LAST_UPDATE": mp_date,
                "QueueCreatedAt": now_iso,
            })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB")
    ap.add_argument("--merch_master", default="", help="Path to MERCH_MASTER.csv (optional)")
    ap.add_argument("--db", default="", help="Path to catalog.db (optional)")
    ap.add_argument("--out_csv", required=True, help="Output queue CSV path")
    ap.add_argument("--insert_into_db", action="store_true", help="Insert placeholders into --db")
    args = ap.parse_args()

    if not args.merch_master and not args.db:
        raise SystemExit("ERROR: Provide at least one of --merch_master or --db to compare against.")

    mp_date, mp_rows = iter_mp_mer_minimal(args.mp_mer)
    mp_by_merkey = {r["MERKEY"]: r for r in mp_rows}
    mp_merkeys = set(mp_by_merkey.keys())

    print(f"MP_MER last update (header): {mp_date}")
    print(f"MP_MER rows read: {len(mp_rows):,}")

    existing: Set[str] = set()
    if args.merch_master:
        existing |= load_merkeys_from_merch_master(args.merch_master)
        print(f"Existing MERKEYs from MERCH_MASTER: {len(existing):,}")

    if args.db:
        db_keys = load_merkeys_from_db(args.db)
        existing |= db_keys
        print(f"Existing MERKEYs from DB: {len(db_keys):,} (union now {len(existing):,})")

    new_keys = sorted(list(mp_merkeys - existing), key=lambda x: (len(x), x))
    new_rows = [mp_by_merkey[k] for k in new_keys]

    print(f"New MERKEYs found (in MP_MER but not in master): {len(new_rows):,}")

    write_queue_csv(args.out_csv, new_rows, mp_date)
    print(f"Wrote queue CSV: {args.out_csv}")

    if args.insert_into_db:
        if not args.db:
            raise SystemExit("ERROR: --insert_into_db requires --db <path_to_catalog.db>")
        inserted = insert_placeholders_into_db(args.db, new_rows)
        print(f"Inserted placeholders into DB: {inserted:,}")

    summary_path = os.path.splitext(args.out_csv)[0] + "_summary.txt"
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write(f"MP_MER_LAST_UPDATE={mp_date}\n")
        f.write(f"MP_MER_ROWS={len(mp_rows)}\n")
        f.write(f"NEW_ITEMS={len(new_rows)}\n")
        f.write(f"OUT_CSV={args.out_csv}\n")
        if args.merch_master:
            f.write(f"MERCH_MASTER={args.merch_master}\n")
        if args.db:
            f.write(f"DB={args.db}\n")
    print(f"Wrote summary: {summary_path}")


if __name__ == "__main__":
    main()
