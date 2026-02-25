#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import csv
import os
from typing import Any, Dict, List, Tuple


HOUSE_PREFIXES = ("400100", "400200")


def norm_key(x: Any) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def truthy(x: Any) -> bool:
    s = str(x).strip().lower()
    return s in ("true", "t", "yes", "y", "1")


def non_empty(x: Any) -> bool:
    s = str(x).strip()
    return s != "" and s.lower() != "nan"


def is_house_barcode(bc: str) -> bool:
    bc = norm_key(bc)
    return any(bc.startswith(p) for p in HOUSE_PREFIXES)


def is_official_barcode(bc: str) -> bool:
    bc = norm_key(bc)
    if not bc:
        return False
    return not is_house_barcode(bc)


def sniff_dialect_and_headers(path: str) -> Tuple[csv.Dialect, List[str]]:
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        dialect = csv.Sniffer().sniff(sample)
        reader = csv.reader(f, dialect)
        headers = next(reader)
    headers = [h.strip() for h in headers]
    return dialect, headers


def read_csv_dict(path: str, dialect: csv.Dialect) -> List[Dict[str, str]]:
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        r = csv.DictReader(f, dialect=dialect)
        rows: List[Dict[str, str]] = []
        for row in r:
            cleaned: Dict[str, str] = {}
            for k, v in row.items():
                if k is None:
                    continue
                cleaned[k.strip()] = v if v is not None else ""
            rows.append(cleaned)
        return rows


def write_csv(path: str, headers: List[str], rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({h: row.get(h, "") for h in headers})


def detect_merkey_column(headers: List[str]) -> str:
    if "MERKEY" in headers:
        return "MERKEY"
    for h in headers:
        hs = h.strip().upper()
        if hs.startswith("MERKEY"):
            return h.strip()
    for h in headers:
        if "MERKEY" in h.strip().upper():
            return h.strip()
    return ""


def choose_mode_fallback(pm: Dict[str, str], default_mode: int) -> Tuple[str, str]:
    """
    Fallback barcode if sales DEFAULT_BARCODE is blank and no official barcode exists.
    Choose by default mode first, then other modes.
    """
    b1 = norm_key(pm.get("BARCODE_MODE1", ""))
    b2 = norm_key(pm.get("BARCODE_MODE2", ""))
    b3 = norm_key(pm.get("BARCODE_MODE3", ""))

    if default_mode == 1:
        order = [("MP_MER_MODE1_SUSTK1", b1), ("MP_MER_MODE2_SUSTK2", b2), ("MP_MER_MODE3_SUSTOK", b3)]
    elif default_mode == 2:
        order = [("MP_MER_MODE2_SUSTK2", b2), ("MP_MER_MODE3_SUSTOK", b3), ("MP_MER_MODE1_SUSTK1", b1)]
    else:
        order = [("MP_MER_MODE3_SUSTOK", b3), ("MP_MER_MODE2_SUSTK2", b2), ("MP_MER_MODE1_SUSTK1", b1)]

    for src, bc in order:
        if bc:
            return bc, src
    return "", "MISSING"


def pick_official_first(pm: Dict[str, str]) -> Tuple[str, str]:
    """
    Prefer official barcodes, Mode2 > Mode3 > Mode1.
    Returns (barcode, source) or ("","") if none official.
    """
    b2 = norm_key(pm.get("BARCODE_MODE2", ""))
    b3 = norm_key(pm.get("BARCODE_MODE3", ""))
    b1 = norm_key(pm.get("BARCODE_MODE1", ""))

    if is_official_barcode(b2):
        return b2, "MP_MER_MODE2_OFFICIAL"
    if is_official_barcode(b3):
        return b3, "MP_MER_MODE3_OFFICIAL"
    if is_official_barcode(b1):
        return b1, "MP_MER_MODE1_OFFICIAL"
    return "", ""


def uniq_keep_order(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for x in items:
        x = norm_key(x)
        if not x:
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product_master_csv", required=True)
    ap.add_argument("--activity_24m_csv", required=True)
    ap.add_argument("--out_dir", required=True)
    ap.add_argument("--default_price_mode", type=int, default=3, choices=[1, 2, 3])
    args = ap.parse_args()

    # PRODUCT_MASTER
    with open(args.product_master_csv, "r", encoding="utf-8", errors="replace", newline="") as f:
        r = csv.DictReader(f)
        pm_rows = list(r)

    pm_by_merkey: Dict[str, Dict[str, str]] = {}
    for row in pm_rows:
        mk = norm_key(row.get("MERKEY", ""))
        if mk:
            pm_by_merkey[mk] = row

    # Activity
    dialect, act_headers = sniff_dialect_and_headers(args.activity_24m_csv)
    print("Activity CSV delimiter detected:", repr(dialect.delimiter))
    print("Activity CSV headers:", act_headers)

    merkey_col = detect_merkey_column(act_headers)
    if not merkey_col:
        raise SystemExit("ERROR: Could not detect MERKEY column in activity CSV.")
    print("Activity MERKEY column detected as:", merkey_col)

    act_rows = read_csv_dict(args.activity_24m_csv, dialect=dialect)
    act_by_merkey: Dict[str, Dict[str, str]] = {}
    for row in act_rows:
        mk = norm_key(row.get(merkey_col, ""))
        if mk:
            act_by_merkey[mk] = row

    price_field = {1: "SRP_MODE1", 2: "SRP_MODE2", 3: "SRP_MODE3"}[args.default_price_mode]

    out_headers = [
        "Brand", "Name", "Description", "Size", "Price", "Photo",
        "Cards", "Search", "MERKEY", "MEDESC", "PRICE2",
        # Awesome Table uses "Barcode" in your template search; keep it meaningful.
        "Barcode",
        # New fields for auditing / future migration
        "Barcode_Display", "Barcode_Scan", "AllBarcodes",
        "Barcode_Source_Display", "Barcode_Source_Scan",
        "Barcode_Mode1", "Barcode_Mode2", "Barcode_Mode3",
        "Active_24M", "Has_Photo", "Has_Barcode_Image",
        "Txn_Count_24M", "Qty_Sum_24M", "Last_Sale_Date", "Priority",
    ]

    photo_ready_rows: List[Dict[str, Any]] = []
    all_active_rows: List[Dict[str, Any]] = []
    barcode_missing_rows: List[Dict[str, Any]] = []

    missing_pm = 0
    total_active = 0
    missing_any_barcode = 0

    for mk, act in act_by_merkey.items():
        if not truthy(act.get("Active_24M", "")):
            continue

        total_active += 1
        pm = pm_by_merkey.get(mk)
        if not pm:
            missing_pm += 1
            continue

        # mode barcodes from PRODUCT_MASTER
        b1 = norm_key(pm.get("BARCODE_MODE1", ""))
        b2 = norm_key(pm.get("BARCODE_MODE2", ""))
        b3 = norm_key(pm.get("BARCODE_MODE3", ""))

        # scan barcode (what actually got scanned a lot)
        bc_scan = norm_key(act.get("DEFAULT_BARCODE", ""))
        bc_scan_src = "SALES_DEFAULT_BARCODE" if bc_scan else ""

        # display barcode: prefer official from mode fields, else scan, else mode fallback
        bc_display, bc_display_src = pick_official_first(pm)
        if not bc_display:
            if bc_scan:
                bc_display = bc_scan
                bc_display_src = "FALLBACK_TO_SCAN"
            else:
                bc_display, bc_display_src = choose_mode_fallback(pm, args.default_price_mode)

        # If scan is empty, we can still set it to the best available (for consistency)
        if not bc_scan:
            bc_scan = bc_display
            bc_scan_src = "FALLBACK_TO_DISPLAY" if bc_scan else "MISSING"

        all_barcodes = uniq_keep_order([
            bc_display, bc_scan,
            b2, b3, b1,  # keep mode barcodes in consistent priority order for search
        ])
        all_barcodes_str = " ".join(all_barcodes)

        if not all_barcodes:
            missing_any_barcode += 1

        desc = pm.get("LongDescription", "") or pm.get("Description", "") or pm.get("MEDESC", "")
        name = pm.get("DisplayName", "") or pm.get("Name", "") or pm.get("MEDESC", "")

        photo = pm.get("ImageURL_Main", "") or pm.get("Photo", "")
        has_barcode_image = truthy(act.get("Has_Barcode_Image", ""))
        has_photo = non_empty(photo) or has_barcode_image

        row = {
            "Brand": pm.get("Brand", ""),
            "Name": name,
            "Description": desc,
            "Size": pm.get("Size", ""),
            "Price": pm.get(price_field, "") or pm.get("SRP_DEFAULT", ""),
            "Photo": photo,
            "Cards": "",
            "Search": "",
            "MERKEY": mk,
            "MEDESC": pm.get("MEDESC", ""),
            "PRICE2": pm.get("SRP_MODE2", ""),

            # Keep this as the website-friendly barcode
            "Barcode": bc_display,

            "Barcode_Display": bc_display,
            "Barcode_Scan": bc_scan,
            "AllBarcodes": all_barcodes_str,
            "Barcode_Source_Display": bc_display_src,
            "Barcode_Source_Scan": bc_scan_src,

            "Barcode_Mode1": b1,
            "Barcode_Mode2": b2,
            "Barcode_Mode3": b3,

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
        if not all_barcodes:
            barcode_missing_rows.append(row)

    out_photo = os.path.join(args.out_dir, "Products_PhotoReady_Active24M.csv")
    out_all = os.path.join(args.out_dir, "Products_AllActive24M.csv")
    out_missing_bc = os.path.join(args.out_dir, "Barcode_Missing_Active24M.csv")

    write_csv(out_photo, out_headers, photo_ready_rows)
    write_csv(out_all, out_headers, all_active_rows)
    write_csv(out_missing_bc, out_headers, barcode_missing_rows)

    print(f"Loaded PRODUCT_MASTER rows: {len(pm_by_merkey):,}")
    print(f"Loaded Activity_24M indexed rows: {len(act_by_merkey):,}")
    print(f"Active_24M items exported: {total_active:,}")
    print(f"Missing in PRODUCT_MASTER: {missing_pm:,}")
    print(f"Active_24M missing ANY barcode (display/scan/mode): {missing_any_barcode:,}")
    print(f"Wrote: {out_photo} (rows={len(photo_ready_rows):,})")
    print(f"Wrote: {out_all}   (rows={len(all_active_rows):,})")
    print(f"Wrote: {out_missing_bc} (rows={len(barcode_missing_rows):,})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())