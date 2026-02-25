import os
import shutil
import datetime

SOURCE_PATH = r"F:\SSIMS\WI_LGR.FPB"
DEST_DIR = r"D:\Projects\AnsonInventory\data\raw\wi_lgr_snapshots"

def main():
    if not os.path.exists(SOURCE_PATH):
        raise FileNotFoundError("WI_LGR.FPB not found in F:\\SSIMS")

    os.makedirs(DEST_DIR, exist_ok=True)

    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    dest_file = os.path.join(DEST_DIR, f"WI_LGR_{timestamp}.FPB")

    shutil.copy2(SOURCE_PATH, dest_file)

    print(f"Snapshot saved to: {dest_file}")

if __name__ == "__main__":
    main()