#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
from typing import Any, Dict, List


def norm(v: Any) -> str:
    return ("" if v is None else str(v)).strip()


def truthy(v: Any) -> bool:
    return norm(v).lower() in ("true", "t", "yes", "y", "1")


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--product_master_csv", required=True)
    parser.add_argument("--activity_24m_csv", required=True)
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()

    # -------------------------------
    # Load PRODUCT MASTER
    # -------------------------------
    with open(args.product_master_csv, "r", encoding="utf-8", errors="replace") as f:
        pm_reader = csv.DictReader(f)
        pm_rows = list(pm_reader)

    pm_by_merkey = {}
    for row in pm_rows:
        mk = norm(row.get("MERKEY"))
        if mk:
            pm_by_merkey[mk] = row

    # -------------------------------
    # Load ACTIVITY 24M
    # -------------------------------
    with open(args.activity_24m_csv, "r", encoding="utf-8-sig", errors="replace") as f:
        act_reader = csv.DictReader(f)
        act_rows = list(act_reader)

    act_by_merkey = {}
    for row in act_rows:
        mk = norm(row.get("MERKEY"))
        if mk:
            act_by_merkey[mk] = row

    # -------------------------------
    # Prepare Output
    # -------------------------------
    os.makedirs(args.out_dir, exist_ok=True)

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

    photo_ready_rows = []
    all_active_rows = []

    for mk, act in act_by_merkey.items():

        if not truthy(act.get("Active_24M")):
            continue

        pm = pm_by_merkey.get(mk)
        if not pm:
            continue

        # Prices
        price1 = clean_price(pm.get("SRP_MODE1"))
        price2 = clean_price(pm.get("SRP_MODE2"))
        price3 = clean_price(pm.get("SRP_MODE3"))

        # Barcodes
        canonical = norm(pm.get("CanonicalBarcode"))
        b1 = norm(pm.get("BARCODE_MODE1"))
        b2 = norm(pm.get("BARCODE_MODE2"))
        b3 = norm(pm.get("BARCODE_MODE3"))
        scan = norm(act.get("DEFAULT_BARCODE"))

        all_barcodes = " ".join(
            [x for x in [canonical, b1, b2, b3, scan] if x]
        )

        row = {
            "MERKEY": excel_text(mk),
            "Name": pm.get("Name") or pm.get("MEDESC"),
            "Brand": pm.get("Brand", ""),
            "Size": pm.get("Size", ""),
            "Description": pm.get("LongDescription") or pm.get("Description") or "",
            "Photo": pm.get("ImageURL_Main") or pm.get("Photo") or "",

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

        if row["Photo"]:
            photo_ready_rows.append(row)

    # -------------------------------
    # Write Files
    # -------------------------------
    def write_csv(path, rows):
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for r in rows:
                writer.writerow(r)

    out_all = os.path.join(args.out_dir, "Products_AllActive24M.csv")
    out_photo = os.path.join(args.out_dir, "Products_PhotoReady_Active24M.csv")

    write_csv(out_all, all_active_rows)
    write_csv(out_photo, photo_ready_rows)

    print("Export complete.")
    print(f"All Active: {len(all_active_rows):,}")
    print(f"Photo Ready: {len(photo_ready_rows):,}")
    print("Files written to:", args.out_dir)


if __name__ == "__main__":
    main()