#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import csv
import datetime as dt
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

def _read_u16_le(b: bytes) -> int:
    return b[0] | (b[1] << 8)

def _read_u32_le(b: bytes) -> int:
    return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)

def dbf_read_field_defs(f, header_len: int):
    if header_len < 33 or (header_len - 33) % 32 != 0:
        raise ValueError(f"Unexpected DBF header_len={header_len} (not standard layout).")
    num_fields = (header_len - 33) // 32
    desc = f.read(num_fields * 32)
    if len(desc) != num_fields * 32:
        raise ValueError("Could not read full DBF field descriptor block.")
    fields = []
    offset = 1
    for i in range(num_fields):
        chunk = desc[i*32:(i+1)*32]
        name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        ftype = chr(chunk[11])
        flen = chunk[16]
        fdec = chunk[17]
        fields.append({"name": name, "type": ftype, "length": flen, "decimals": fdec, "offset": offset})
        offset += flen
    _ = f.read(1)  # terminator
    return fields

def dbf_iter_records(path: str, wanted_fields: Optional[List[str]] = None, encoding: str = "cp437"):
    f = open(path, "rb")
    header = f.read(32)
    yy, mm, dd = header[1], header[2], header[3]
    year = (2000 + yy) if yy < 80 else (1900 + yy)
    last_update = dt.date(year, mm, dd)

    num_records = _read_u32_le(header[4:8])
    header_len = _read_u16_le(header[8:10])
    record_len = _read_u16_le(header[10:12])

    fields = dbf_read_field_defs(f, header_len)

    if wanted_fields is not None:
        wanted = set(wanted_fields)
        use_fields = [fd for fd in fields if fd["name"] in wanted]
    else:
        use_fields = fields

    def parse_field(raw: bytes, ftype: str) -> Any:
        if ftype == "C":
            return raw.decode(encoding, errors="ignore").strip()
        if ftype in ("N", "F"):
            return raw.decode("ascii", errors="ignore").strip()
        return raw.decode(encoding, errors="ignore").strip()

    def iterator():
        try:
            for _ in range(num_records):
                rec_bytes = f.read(record_len)
                if len(rec_bytes) < record_len:
                    break
                if rec_bytes[0:1] == b"*":
                    continue
                rec: Dict[str, Any] = {}
                for fd in use_fields:
                    start = fd["offset"]
                    end = start + fd["length"]
                    rec[fd["name"]] = parse_field(rec_bytes[start:end], fd["type"])
                yield rec
        finally:
            f.close()

    return last_update, iterator()

def norm_key(x: Any) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s

def main():
    mp_mer = r"D:\Projects\AnsonInventory\data\raw\MP_MER.FPB"
    out_csv = r"D:\Projects\AnsonInventory\data\processed\MP_MER_PRICE_DIAGNOSTIC.csv"

    wanted = ["MERKEY", "MEDESC", "STATUS", "MERETP", "MERETU", "MERETD", "MERET2", "ME2DRT", "MERDI2"]
    last_update, it = dbf_iter_records(mp_mer, wanted_fields=wanted)

    os.makedirs(os.path.dirname(out_csv), exist_ok=True)
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["MERKEY", "MEDESC", "STATUS", "MERETP", "MERETU", "MERETD", "MERET2", "ME2DRT", "MERDI2", "MP_MER_LAST_UPDATE"])
        for rec in it:
            w.writerow([
                norm_key(rec.get("MERKEY", "")),
                rec.get("MEDESC", ""),
                rec.get("STATUS", ""),
                rec.get("MERETP", ""),
                rec.get("MERETU", ""),
                rec.get("MERETD", ""),
                rec.get("MERET2", ""),
                rec.get("ME2DRT", ""),
                rec.get("MERDI2", ""),
                last_update.isoformat(),
            ])

    print("Wrote:", out_csv)

if __name__ == "__main__":
    main()