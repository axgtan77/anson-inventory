#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
from typing import Any, Dict, List


def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def truthy(v: Any) -> bool:
    return norm(v).lower() in ("true", "t", "yes", "y", "1", "x", "xx")


def clean_price(v: Any) -> str:
    """
    Converts price to string.
    Blanks out 0, 0.0, 0.00, empty.
    """
    s = norm(v)
    if not s:
        return ""
    try:
        val = float(s)
        if val == 0:
            return ""
        return f"{val:.2f}"
    except:
        return ""


def excel_text(v: Any) -> str:
    """
    Protect leading zeros in Excel.
    """
    s = norm(v)
    if not s:
        return ""
    return "\t" + s


def detect_delimiter_and_headers(path: str, encoding: str) -> (str, List[str]):
    with open(path, "r", encoding=encoding, errors="replace", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample)
            delim = dialect.delimiter
        except:
            delim = ","
        reader = csv.reader(f, delimiter=delim)
        headers = next(reader, [])
    return delim, headers


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--product_master_csv", required=True)
    parser.add_argument("--activity_24m_csv", required=True)
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    # -------------------------------
    # Load PRODUCT MASTER (IMPORTANT: utf-8-sig to handle BOM)
    # -------------------------------
    pm_path = args.product_master_csv
    pm_delim, pm_headers = detect_delimiter_and_headers(pm_path, encoding="utf-8-sig")
    print(f"Product master delimiter detected: {repr(pm_delim)}")
    print(f"Product master first headers: {pm_headers[:12]}")

    with open(pm_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        pm_reader = csv.DictReader(f, delimiter=pm_delim)
        pm_rows = list(pm_reader)

    pm_by_merkey: Dict[str, Dict[str, str]] = {}
    for row in pm_rows:
        mk = norm(row.get("MERKEY"))
        if mk:
            pm_by_merkey[mk] = row

    print(f"Loaded PRODUCT_MASTER rows: {len(pm_rows):,}")
    print(f"Indexed PRODUCT_MASTER by MERKEY: {len(pm_by_merkey):,}")

    # -------------------------------
    # Load ACTIVITY 24M (utf-8-sig is safest here too)
    # -------------------------------
    act_path = args.activity_24m_csv
    act_delim, act_headers = detect_delimiter_and_headers(act_path, encoding="utf-8-sig")
    print(f"Activity CSV delimiter detected: {repr(act_delim)}")
    print(f"Activity CSV first headers: {act_headers[:12]}")

    with open(act_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        act_reader = csv.DictReader(f, delimiter=act_delim)
        act_rows = list(act_reader)

    act_by_merkey: Dict[str, Dict[str, str]] = {}
    active_flag_values_seen = {}
    for row in act_rows:
        mk = norm(row.get("MERKEY"))
        if mk:
            act_by_merkey[mk] = row
            af = norm(row.get("Active_24M"))
            if af:
                active_flag_values_seen[af] = active_flag_values_seen.get(af, 0) + 1

    print(f"Loaded Activity_24M rows: {len(act_rows):,}")
    print(f"Indexed Activity_24M by MERKEY: {len(act_by_merkey):,}")
    if active_flag_values_seen:
        top = sorted(active_flag_values_seen.items(), key=lambda x: x[1], reverse=True)[:8]
        print("Top Active_24M values seen:", top)
    else:
        print("WARNING: No non-empty Active_24M values seen.")

    # -------------------------------
    # Output headers for Awesome Table
    # -------------------------------
    headers = [
        "MERKEY",
        "Name",
        "Brand",
        "Size",
        "Description",
        "Photo",

        "SRP_MODE1",
        "SRP_MODE2",
        "SRP_MODE3",

        "Barcode",
        "CanonicalBarcode",
        "Barcode_Mode1",
        "Barcode_Mode2",
        "Barcode_Mode3",
        "Barcode_Scan",
        "AllBarcodes",

        "Txn_Count_24M",
        "Qty_Sum_24M",
        "Last_Sale_Date",
        "Priority",
    ]

    photo_ready_rows: List[Dict[str, str]] = []
    all_active_rows: List[Dict[str, str]] = []

    missing_in_product_master = 0
    active_candidates = 0

    for mk, act in act_by_merkey.items():
        # Filter active items
        if not truthy(act.get("Active_24M")):
            continue

        active_candidates += 1

        pm = pm_by_merkey.get(mk)
        if not pm:
            missing_in_product_master += 1
            continue

        # Prices (use SRP_MODE fields directly)
        price1 = clean_price(pm.get("SRP_MODE1"))
        price2 = clean_price(pm.get("SRP_MODE2"))
        price3 = clean_price(pm.get("SRP_MODE3"))

        # Barcodes: prefer existing curated fields if present
        canonical = norm(pm.get("CanonicalBarcode") or pm.get("DEFAULT_BARCODE") or pm.get("BARCD1"))
        b1 = norm(pm.get("BARCODE_MODE1") or pm.get("SUSTK1") or "")
        b2 = norm(pm.get("BARCODE_MODE2") or pm.get("SUSTK2") or "")
        b3 = norm(pm.get("BARCODE_MODE3") or pm.get("SUSTOK") or "")
        scan = norm(act.get("DEFAULT_BARCODE") or "")

        all_barcodes = " ".join([x for x in [canonical, b1, b2, b3, scan] if x])

        row = {
            "MERKEY": excel_text(mk),
            "Name": pm.get("Name") or pm.get("MEDESC") or "",
            "Brand": pm.get("Brand", ""),
            "Size": pm.get("Size", ""),
            "Description": pm.get("Description") or pm.get("LongDescription") or pm.get("MEDESC") or "",
            "Photo": pm.get("Photo") or pm.get("ImageURL_Main") or "",

            "SRP_MODE1": price1,
            "SRP_MODE2": price2,
            "SRP_MODE3": price3,

            "Barcode": excel_text(canonical),
            "CanonicalBarcode": excel_text(canonical),
            "Barcode_Mode1": excel_text(b1),
            "Barcode_Mode2": excel_text(b2),
            "Barcode_Mode3": excel_text(b3),
            "Barcode_Scan": excel_text(scan),
            "AllBarcodes": excel_text(all_barcodes),

            "Txn_Count_24M": act.get("Txn_Count_24M", ""),
            "Qty_Sum_24M": act.get("Qty_Sum_24M", ""),
            "Last_Sale_Date": act.get("Last_Sale_Date", ""),
            "Priority": act.get("Priority", ""),
        }

        all_active_rows.append(row)
        if norm(row["Photo"]):
            photo_ready_rows.append(row)

    # -------------------------------
    # Write output
    # -------------------------------
    def write_csv(path: str, rows: List[Dict[str, str]]):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for r in rows:
                writer.writerow(r)

    out_all = os.path.join(args.out_dir, "Products_AllActive24M.csv")
    out_photo = os.path.join(args.out_dir, "Products_PhotoReady_Active24M.csv")

    write_csv(out_all, all_active_rows)
    write_csv(out_photo, photo_ready_rows)

    print("Export complete.")
    print(f"Active candidates (Activity_24M Active_24M truthy): {active_candidates:,}")
    print(f"Missing in PRODUCT_MASTER: {missing_in_product_master:,}")
    print(f"All Active exported: {len(all_active_rows):,}")
    print(f"Photo Ready exported: {len(photo_ready_rows):,}")
    print("Files written to:", args.out_dir)


if __name__ == "__main__":
    main()