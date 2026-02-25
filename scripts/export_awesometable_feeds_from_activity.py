#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
from typing import Any, Dict, List, Tuple


def norm_key(x: Any) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def truthy(x: Any) -> bool:
    s = str(x).strip().lower()
    return s in ("true", "t", "yes", "y", "1")


def non_empty(x: Any) -> bool:
    return str(x).strip() != "" and str(x).strip().lower() != "nan"


def read_csv_dict(path: str, encoding: str = "utf-8") -> Tuple[List[str], List[Dict[str, str]]]:
    with open(path, "r", encoding=encoding, newline="") as f:
        r = csv.DictReader(f)
        headers = r.fieldnames or []
        rows = []
        for row in r:
            rows.append({k: (v if v is not None else "") for k, v in row.items()})
        return headers, rows


def write_csv(path: str, headers: List[str], rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({h: row.get(h, "") for h in headers})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product_master_csv", required=True)
    ap.add_argument("--activity_24m_csv", required=True)
    ap.add_argument("--out_dir", required=True)
    ap.add_argument("--default_price_mode", type=int, default=3, choices=[1, 2, 3],
                    help="Which price to export as Price. Default 3 (piece).")
    args = ap.parse_args()

    # Load Product Master
    pm_headers, pm_rows = read_csv_dict(args.product_master_csv, encoding="utf-8")
    pm_by_merkey: Dict[str, Dict[str, str]] = {}
    for r in pm_rows:
        mk = norm_key(r.get("MERKEY", ""))
        if mk:
            pm_by_merkey[mk] = r

    # Load Activity 24M
    act_headers, act_rows = read_csv_dict(args.activity_24m_csv, encoding="utf-8")
    act_by_merkey: Dict[str, Dict[str, str]] = {}
    for r in act_rows:
        mk = norm_key(r.get("MERKEY", ""))
        if mk:
            act_by_merkey[mk] = r

    # Decide which SRP to export
    if args.default_price_mode == 1:
        price_field = "SRP_MODE1"
    elif args.default_price_mode == 2:
        price_field = "SRP_MODE2"
    else:
        price_field = "SRP_MODE3"

    # Awesome Table "Products" sheet expected columns
    # (Keep it aligned with your current sheet headers.)
    out_headers = [
        "Brand",
        "Name",
        "Description",
        "Size",
        "Price",
        "Photo",
        "Cards",
        "Search",
        "MERKEY",
        "MEDESC",
        "PRICE2",
        "Barcode",
        # extra useful columns (won't break Awesome Table; you can ignore/hide)
        "Active_24M",
        "Has_Photo",
        "Has_Barcode_Image",
        "Txn_Count_24M",
        "Qty_Sum_24M",
        "Last_Sale_Date",
        "Priority",
    ]

    photo_ready_rows: List[Dict[str, Any]] = []
    all_active_rows: List[Dict[str, Any]] = []

    missing_pm = 0
    total_active = 0

    for mk, act in act_by_merkey.items():
        if not truthy(act.get("Active_24M", "")):
            continue

        total_active += 1
        pm = pm_by_merkey.get(mk)
        if not pm:
            missing_pm += 1
            # still export a minimal row if needed; but usually skip to avoid junk
            continue

        # Barcode authority: sales-derived DEFAULT_BARCODE
        barcode = act.get("DEFAULT_BARCODE", "") or act.get("BARCD1", "") or ""
        barcode = norm_key(barcode)  # preserve leading zeros if present in file

        # Description precedence: Modern long description, else MEDESC
        desc = pm.get("LongDescription", "")
        if not non_empty(desc):
            # try modern "Description" if present (depends on your modern columns)
            desc = pm.get("Description", "")
        if not non_empty(desc):
            desc = pm.get("MEDESC", "")

        # Name precedence
        name = pm.get("DisplayName", "")
        if not non_empty(name):
            name = pm.get("Name", "")
        if not non_empty(name):
            name = pm.get("MEDESC", "")

        # Photo: prefer explicit photo URL from modern file
        photo = pm.get("ImageURL_Main", "")
        if not non_empty(photo):
            photo = pm.get("Photo", "")

        has_barcode_image = truthy(act.get("Has_Barcode_Image", ""))
        has_photo = non_empty(photo) or has_barcode_image

        row = {
            "Brand": pm.get("Brand", ""),
            "Name": name,
            "Description": desc,
            "Size": pm.get("Size", ""),
            "Price": pm.get(price_field, "") or pm.get("SRP_DEFAULT", ""),
            "Photo": photo,  # if you use barcode-image system, you can later map it here too
            "Cards": "",     # leave blank; your Template sheet handles HTML rendering
            "Search": "",    # leave blank; Template can build search from fields
            "MERKEY": mk,
            "MEDESC": pm.get("MEDESC", ""),
            "PRICE2": pm.get("SRP_MODE2", ""),  # optional column you already had
            "Barcode": barcode,

            "Active_24M": act.get("Active_24M", ""),
            "Has_Photo": "Y" if has_photo else "N",
            "Has_Barcode_Image": act.get("Has_Barcode_Image", ""),
            "Txn_Count_24M": act.get("Txn_Count_24M", ""),
            "Qty_Sum_24M": act.get("Qty_Sum_24M", ""),
            "Last_Sale_Date": act.get("Last_Sale_Date", ""),
            "Priority": act.get("Priority", ""),
        }

        all_active_rows.append(row)
        if has_photo:
            photo_ready_rows.append(row)

    # Sort so photo-ready is “featured” naturally
    # Priority first, then higher txn count, then name
    def txn_int(x: str) -> int:
        try:
            return int(float(str(x).strip()))
        except Exception:
            return 0

    def sort_key(r: Dict[str, Any]):
        # PRIORITY_1_DESC etc: sort lexicographically works if consistent
        pr = str(r.get("Priority", "ZZZ"))
        tx = txn_int(r.get("Txn_Count_24M", "0"))
        nm = str(r.get("Name", ""))
        return (pr, -tx, nm)

    photo_ready_rows.sort(key=sort_key)
    all_active_rows.sort(key=sort_key)

    out_photo = os.path.join(args.out_dir, "Products_PhotoReady_Active24M.csv")
    out_all = os.path.join(args.out_dir, "Products_AllActive24M.csv")

    write_csv(out_photo, out_headers, photo_ready_rows)
    write_csv(out_all, out_headers, all_active_rows)

    print(f"Loaded PRODUCT_MASTER rows: {len(pm_by_merkey):,}")
    print(f"Loaded Activity_24M rows:   {len(act_by_merkey):,}")
    print(f"Active_24M items exported:  {total_active:,}")
    print(f"Missing in PRODUCT_MASTER:  {missing_pm:,}")
    print(f"Wrote: {out_photo}  (rows={len(photo_ready_rows):,})")
    print(f"Wrote: {out_all}    (rows={len(all_active_rows):,})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())