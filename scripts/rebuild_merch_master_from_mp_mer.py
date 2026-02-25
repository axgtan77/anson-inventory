#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Rebuild MERCH_MASTER from updated MP_MER (guided by Active_24M)
--------------------------------------------------------------
Goal:
- Produce a fresh, complete MERCH_MASTER_REBUILT.csv that you can maintain going forward.
- Use MP_MER as the operational base (latest prices, barcodes, MEDESC).
- Bring forward enrichment fields from the old MERCH_MASTER where available (Brand/Name/Description/Photo/etc.).
- Use Operational_Master_Active_24M.csv to mark Active items + bring Priority metrics for encoder workflow.

This script DOES NOT modify any source files.

Typical run:

  python rebuild_merch_master_from_mp_mer.py ^
    --mp_mer D:\Projects\AnsonInventory\data\raw\MP_MER.FPB ^
    --old_merch_master D:\Projects\AnsonInventory\data\raw\MERCH_MASTER.csv ^
    --activity_24m_csv D:\Projects\AnsonInventory\data\raw\Operational_Master_Active_24M.csv ^
    --out_csv D:\Projects\AnsonInventory\data\processed\MERCH_MASTER_REBUILT.csv

Notes:
- One row per MERKEY.
- Enrichment precedence: OLD MERCH_MASTER (if non-empty) -> otherwise seeded from MP_MER (MEDESC).
- Prices refreshed from MP_MER:
    SRP_MODE1 = MEWHOP
    SRP_MODE2 = MERET2
    SRP_MODE3 = MERETP
- Barcodes refreshed from MP_MER:
    BARCODE_MODE1 = SUSTK1
    BARCODE_MODE2 = SUSTK2
    BARCODE_MODE3 = SUSTOK
"""

import argparse
import csv
import os
import struct
from datetime import datetime
from typing import Any, Dict, List, Tuple, Set


# ----------------------------
# Helpers
# ----------------------------
def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def truthy(v: Any) -> bool:
    s = norm(v).lower()
    return s in {"1", "true", "t", "yes", "y", "x", "xx"}


def detect_csv_encoding(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            f.read(4096)
        return "utf-8-sig"
    except Exception:
        return "latin-1"


def dbf_header_last_update(fp: str) -> str:
    # Tries 1900+YY and 2000+YY and picks plausible.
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


def safe_num(s: str) -> str:
    # keep as string but normalize blanks
    s = norm(s)
    if s == "":
        return ""
    return s


def load_old_merch_master(path: str) -> Tuple[List[str], Dict[str, Dict[str, str]]]:
    enc = detect_csv_encoding(path)
    with open(path, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        headers = r.fieldnames or []
        if "MERKEY" not in headers:
            raise RuntimeError("OLD MERCH_MASTER must contain a MERKEY header.")
        data: Dict[str, Dict[str, str]] = {}
        for row in r:
            mk = norm(row.get("MERKEY"))
            if not mk:
                continue
            data[mk] = {h: norm(row.get(h)) for h in headers}
        return headers, data


def load_activity_24m(path: str) -> Tuple[List[str], Dict[str, Dict[str, str]]]:
    enc = detect_csv_encoding(path)
    with open(path, "r", encoding=enc, errors="replace", newline="") as f:
        r = csv.DictReader(f)
        headers = r.fieldnames or []
        if "MERKEY" not in headers:
            raise RuntimeError("Activity_24M must contain MERKEY header.")
        data: Dict[str, Dict[str, str]] = {}
        for row in r:
            mk = norm(row.get("MERKEY"))
            if not mk:
                continue
            data[mk] = {h: norm(row.get(h)) for h in headers}
        return headers, data


def pick(old_row: Dict[str, str], old_field: str, fallback: str) -> str:
    v = norm(old_row.get(old_field)) if old_row else ""
    return v if v != "" else fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp_mer", required=True, help="Path to MP_MER.FPB (updated)")
    ap.add_argument("--old_merch_master", required=True, help="Path to old MERCH_MASTER.csv")
    ap.add_argument("--activity_24m_csv", required=True, help="Path to Operational_Master_Active_24M.csv")
    ap.add_argument("--out_csv", required=True, help="Output rebuilt MERCH_MASTER csv path")
    args = ap.parse_args()

    mp_date = dbf_header_last_update(args.mp_mer)
    print(f"MP_MER last update (header): {mp_date}")

    old_headers, old_by_mk = load_old_merch_master(args.old_merch_master)
    print(f"Loaded old MERCH_MASTER rows: {len(old_by_mk):,}")

    act_headers, act_by_mk = load_activity_24m(args.activity_24m_csv)
    print(f"Loaded Activity_24M rows: {len(act_by_mk):,}")

    # Read MP_MER minimal + price/barcode fields
    fields, header_len, record_len = read_dbf_fields(args.mp_mer)
    have = {f["name"] for f in fields}
    required = {"MERKEY", "MEDESC", "MEWHOP", "MERET2", "MERETP", "SUSTK1", "SUSTK2", "SUSTOK"}
    missing = sorted(list(required - have))
    if missing:
        raise RuntimeError(f"MP_MER missing required fields for rebuild: {missing}")

    mp_rows = 0
    mp_by_mk: Dict[str, Dict[str, str]] = {}

    with open(args.mp_mer, "rb") as f:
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
            mp_rows += 1
            # Deduplicate by MERKEY (keep last occurrence)
            mp_by_mk[mk] = {
                "MERKEY": mk,
                "MEDESC": norm(r.get("MEDESC")),
                "MEWHOP": safe_num(r.get("MEWHOP", "")),
                "MERET2": safe_num(r.get("MERET2", "")),
                "MERETP": safe_num(r.get("MERETP", "")),
                "SUSTK1": norm(r.get("SUSTK1")),
                "SUSTK2": norm(r.get("SUSTK2")),
                "SUSTOK": norm(r.get("SUSTOK")),
            }

    print(f"MP_MER rows read: {mp_rows:,}")
    print(f"MP_MER unique MERKEYs: {len(mp_by_mk):,}")

    # Build output headers:
    # 1) Core fields for the catalog moving forward
    core = [
        "MERKEY",
        "MEDESC",
        "DisplayName",
        "Brand",
        "Description",
        "Size",
        "UOM",
        "Department",
        "SubDeptPrefix",
        "SubDepartment",
        "Photo",
        "Filename",
        "Active",
        "Date Updated",
        # Refreshed operational fields
        "SRP_MODE1",
        "SRP_MODE2",
        "SRP_MODE3",
        "BARCODE_MODE1",
        "BARCODE_MODE2",
        "BARCODE_MODE3",
        # Activity guidance
        "Active_24M",
        "Last_Sale_Date",
        "Txn_Count_24M",
        "Qty_Sum_24M",
        "Priority",
        "Has_Barcode_Image",
        # Traceability
        "FromOldMaster",
        "MP_MER_LAST_UPDATE",
    ]

    # 2) Carry forward any extra columns from old master that are not already in core
    extra_old = [h for h in old_headers if h not in core and h != "MERKEY"]

    out_headers = core + extra_old

    # Choose default column mapping from old MERCH_MASTER if present
    # We will try these commonly-used columns; if missing in old, they'll stay blank.
    # This lets you keep your current schema without forcing a perfect match.
    old_candidates = {
        "DisplayName": ["Name", "DisplayName", "Product Name"],
        "Brand": ["Brand"],
        "Description": ["Description", "Long Description", "Desc"],
        "Size": ["Size"],
        "UOM": ["UOM", "Unit of Measurement"],
        "Department": ["Department"],
        "SubDeptPrefix": ["Sub-Department Prefix", "SubDeptPrefix"],
        "SubDepartment": ["Sub-Department", "SubDepartment"],
        "Filename": ["Filename"],
        "Photo": ["Photo"],
        "Active": ["Active"],
        "Date Updated": ["Date Updated", "UpdatedAt", "Last Updated"],
    }

    def get_old_field(old_row: Dict[str, str], logical: str) -> str:
        if not old_row:
            return ""
        for cand in old_candidates.get(logical, []):
            if cand in old_row:
                v = norm(old_row.get(cand))
                if v != "":
                    return v
        return ""

    # Write output
    os.makedirs(os.path.dirname(args.out_csv), exist_ok=True)
    now_str = datetime.now().strftime("%Y-%m-%d")

    written = 0
    kept_enrichment = 0
    seeded_from_mp = 0
    active24m_true = 0

    with open(args.out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=out_headers)
        w.writeheader()

        for mk, mp in sorted(mp_by_mk.items(), key=lambda x: (len(x[0]), x[0])):
            old_row = old_by_mk.get(mk, {})
            act_row = act_by_mk.get(mk, {})

            medesc = mp.get("MEDESC", "")
            display_seed = medesc

            display = get_old_field(old_row, "DisplayName") or display_seed
            brand = get_old_field(old_row, "Brand")
            desc = get_old_field(old_row, "Description") or ""
            size = get_old_field(old_row, "Size") or ""
            uom = get_old_field(old_row, "UOM") or ""
            dept = get_old_field(old_row, "Department") or ""
            sdp = get_old_field(old_row, "SubDeptPrefix") or ""
            subd = get_old_field(old_row, "SubDepartment") or ""
            photo = get_old_field(old_row, "Photo") or ""
            filename = get_old_field(old_row, "Filename") or ""
            active = get_old_field(old_row, "Active") or ""

            # If no enrichment beyond MEDESC was found, we mark seeded
            if mk in old_by_mk:
                # "kept enrichment" if at least one of the human fields is present
                if any([brand, desc, photo, filename, dept, subd, size, uom]):
                    kept_enrichment += 1
                else:
                    seeded_from_mp += 1
            else:
                seeded_from_mp += 1

            # Activity fields
            a24 = norm(act_row.get("Active_24M"))
            if a24 == "":
                # if missing, treat as False for the column
                a24 = "False"
            if truthy(a24):
                active24m_true += 1

            row = {h: "" for h in out_headers}
            row.update({
                "MERKEY": mk,
                "MEDESC": medesc,
                "DisplayName": display,
                "Brand": brand,
                "Description": desc,
                "Size": size,
                "UOM": uom,
                "Department": dept,
                "SubDeptPrefix": sdp,
                "SubDepartment": subd,
                "Photo": photo,
                "Filename": filename,
                "Active": active,
                "Date Updated": get_old_field(old_row, "Date Updated") or now_str,

                "SRP_MODE1": mp.get("MEWHOP", ""),
                "SRP_MODE2": mp.get("MERET2", ""),
                "SRP_MODE3": mp.get("MERETP", ""),

                "BARCODE_MODE1": mp.get("SUSTK1", ""),
                "BARCODE_MODE2": mp.get("SUSTK2", ""),
                "BARCODE_MODE3": mp.get("SUSTOK", ""),

                "Active_24M": a24,
                "Last_Sale_Date": norm(act_row.get("Last_Sale_Date")),
                "Txn_Count_24M": norm(act_row.get("Txn_Count_24M")),
                "Qty_Sum_24M": norm(act_row.get("Qty_Sum_24M")),
                "Priority": norm(act_row.get("Priority")),
                "Has_Barcode_Image": norm(act_row.get("Has_Barcode_Image")),

                "FromOldMaster": "Y" if mk in old_by_mk else "N",
                "MP_MER_LAST_UPDATE": mp_date,
            })

            # Carry forward extra columns exactly as-is
            for h in extra_old:
                row[h] = norm(old_row.get(h))

            w.writerow(row)
            written += 1

    # Summary
    summary_path = os.path.splitext(args.out_csv)[0] + "_summary.txt"
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write(f"MP_MER_LAST_UPDATE={mp_date}\n")
        f.write(f"MP_MER_UNIQUE_MERKEYS={len(mp_by_mk)}\n")
        f.write(f"OLD_MASTER_ROWS={len(old_by_mk)}\n")
        f.write(f"ACTIVITY_24M_ROWS={len(act_by_mk)}\n")
        f.write(f"ROWS_WRITTEN={written}\n")
        f.write(f"FROM_OLD_MASTER={sum(1 for mk in mp_by_mk.keys() if mk in old_by_mk)}\n")
        f.write(f"KEPT_ENRICHMENT_ESTIMATE={kept_enrichment}\n")
        f.write(f"SEEDED_FROM_MP_MER_ESTIMATE={seeded_from_mp}\n")
        f.write(f"ACTIVE_24M_TRUE={active24m_true}\n")

    print(f"Wrote rebuilt master: {args.out_csv}")
    print(f"Wrote summary: {summary_path}")
    print(f"Rows written: {written:,}")
    print(f"Active_24M True (in output): {active24m_true:,}")
    print(f"Kept enrichment (estimate): {kept_enrichment:,}")
    print(f"Seeded from MP_MER (estimate): {seeded_from_mp:,}")


if __name__ == "__main__":
    main()
