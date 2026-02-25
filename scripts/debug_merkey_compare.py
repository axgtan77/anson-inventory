import csv
import struct

MP_MER_PATH = r"D:\Projects\AnsonInventory\data\raw\MP_MER.FPB"
MERCH_MASTER_PATH = r"D:\Projects\AnsonInventory\data\raw\MERCH_MASTER.csv"


def norm(v):
    return "" if v is None else str(v).strip()


# -----------------------------
# Load MERKEYs from MERCH_MASTER
# -----------------------------
print("Loading MERCH_MASTER...")

merch_keys = set()
with open(MERCH_MASTER_PATH, "r", encoding="utf-8-sig", errors="replace") as f:
    r = csv.DictReader(f)
    for row in r:
        mk = norm(row.get("MERKEY"))
        if mk:
            merch_keys.add(mk)

print("MERCH_MASTER MERKEY count:", len(merch_keys))
print("Sample MERCH_MASTER MERKEYs:", list(merch_keys)[:10])


# -----------------------------
# Load MERKEYs from MP_MER
# -----------------------------
print("\nLoading MP_MER...")

with open(MP_MER_PATH, "rb") as f:
    header = f.read(32)
    header_len = struct.unpack("<H", header[8:10])[0]
    record_len = struct.unpack("<H", header[10:12])[0]

    # read field definitions
    f.seek(32)
    fields = []
    offset = 1
    while True:
        desc = f.read(32)
        if not desc or desc[0] == 0x0D:
            break
        name = desc[0:11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        flen = desc[16]
        fields.append((name, offset, flen))
        offset += flen

    # find MERKEY field
    merkey_field = None
    for name, off, flen in fields:
        if name == "MERKEY":
            merkey_field = (off, flen)
            break

    if not merkey_field:
        print("MERKEY field not found in MP_MER")
        exit()

    off, flen = merkey_field

    f.seek(header_len)
    mp_keys = set()

    while True:
        rec = f.read(record_len)
        if not rec or rec[0:1] == b"\x1A":
            break
        if rec[0:1] == b"*":
            continue

        mk = rec[off:off+flen].decode("latin-1", errors="replace").strip()
        if mk:
            mp_keys.add(mk)

print("MP_MER MERKEY count:", len(mp_keys))
print("Sample MP_MER MERKEYs:", list(mp_keys)[:10])


# -----------------------------
# Compare
# -----------------------------
diff = mp_keys - merch_keys

print("\nDifference (MP_MER - MERCH_MASTER):", len(diff))
print("Sample difference:", list(diff)[:20])