#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
print_mp_mer_fields.py
Print DBF (MP_MER.FPB) field list + types + lengths reliably (FoxPro-safe).
No external packages required.
"""

import datetime as dt
import os
import sys

def _read_u16_le(b: bytes) -> int:
    return b[0] | (b[1] << 8)

def _read_u32_le(b: bytes) -> int:
    return b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)

def print_dbf_fields(path: str) -> None:
    with open(path, "rb") as f:
        header = f.read(32)
        if len(header) < 32:
            raise ValueError("File too small to be a DBF.")

        yy, mm, dd = header[1], header[2], header[3]
        year = (2000 + yy) if yy < 80 else (1900 + yy)
        last_update = dt.date(year, mm, dd)

        num_records = _read_u32_le(header[4:8])
        header_len = _read_u16_le(header[8:10])
        record_len = _read_u16_le(header[10:12])

        # DBF header len includes:
        #   32 bytes file header
        #   32 * num_fields bytes field descriptors
        #   1 byte terminator (0x0D)
        if header_len < 33 or (header_len - 33) % 32 != 0:
            raise ValueError(f"Unexpected header_len={header_len}. Not a standard DBF layout.")

        num_fields = (header_len - 33) // 32

        # Read exactly num_fields * 32 bytes of descriptors
        desc = f.read(num_fields * 32)
        if len(desc) != num_fields * 32:
            raise ValueError("Could not read full field descriptor block.")

        fields = []
        for i in range(num_fields):
            chunk = desc[i*32:(i+1)*32]
            name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            ftype = chr(chunk[11])
            flen = chunk[16]
            fdec = chunk[17]
            fields.append((name, ftype, flen, fdec))

        print("DBF:", path)
        print("Last update (DBF header):", last_update.isoformat())
        print("Records:", f"{num_records:,}")
        print("Header length:", header_len, "Record length:", record_len)
        print("Num fields:", num_fields)
        print("\nFields:")
        for name, ftype, flen, fdec in fields:
            print(f"  {name:<16}  {ftype}  len={flen:<3}  dec={fdec}")

def main():
    if len(sys.argv) < 2:
        print("Usage: python print_mp_mer_fields.py D:\\path\\MP_MER.FPB")
        return 2
    path = sys.argv[1]
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    print_dbf_fields(path)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())