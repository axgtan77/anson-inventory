@echo off
set PYTHONIOENCODING=utf-8

echo ==================================
echo ANSON INVENTORY PIPELINE START
echo ==================================

"C:\Program Files\Python311\python.exe" D:\Projects\AnsonInventory\scripts\copy_wi_lgr_snapshot.py

"C:\Program Files\Python311\python.exe" D:\Projects\AnsonInventory\scripts\generate_branch_inventory.py

echo ==================================
echo PIPELINE COMPLETE
echo ==================================