import tkinter as tk
from tkinter import ttk, messagebox
import csv
import os

CSV_PATH = r"D:\Projects\AnsonInventory\data\raw\MERCH_MASTER.csv"

EDITABLE_FIELDS = [
    "DisplayName",
    "Brand",
    "Department",
    "SubDeptPrefix",
    "SubDepartment",
    "Size",
    "UOM",
    "PackCount",
    "WeightVolume",
    "Description",
    "Photo",
    "Active"
]

READONLY_FIELDS = [
    "MERKEY",
    "SRP_MODE1",
    "SRP_MODE2",
    "SRP_MODE3",
    "CanonicalBarcode"
]

class CatalogEditor:

    def __init__(self, root):
        self.root = root
        self.root.title("Anson Catalog Editor")

        self.data = []
        self.headers = []
        self.current_index = None

        self.load_csv()
        self.create_ui()

    def load_csv(self):
        with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            self.headers = reader.fieldnames
            self.data = list(reader)

    def save_csv(self):
        backup = CSV_PATH.replace(".csv", "_backup.csv")
        if not os.path.exists(backup):
            os.rename(CSV_PATH, backup)

        with open(CSV_PATH, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.headers)
            writer.writeheader()
            writer.writerows(self.data)

        messagebox.showinfo("Saved", "MERCH_MASTER saved successfully.")

    def create_ui(self):

        left_frame = tk.Frame(self.root)
        left_frame.pack(side="left", fill="y")

        self.search_var = tk.StringVar()
        tk.Entry(left_frame, textvariable=self.search_var).pack(fill="x")
        tk.Button(left_frame, text="Search", command=self.search).pack(fill="x")

        self.listbox = tk.Listbox(left_frame, width=40)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.load_selected)

        right_frame = tk.Frame(self.root)
        right_frame.pack(side="right", fill="both", expand=True)

        self.entries = {}

        row = 0

        for field in READONLY_FIELDS:
            tk.Label(right_frame, text=field).grid(row=row, column=0, sticky="w")
            entry = tk.Entry(right_frame, state="readonly", width=50)
            entry.grid(row=row, column=1, sticky="w")
            self.entries[field] = entry
            row += 1

        for field in EDITABLE_FIELDS:
            tk.Label(right_frame, text=field).grid(row=row, column=0, sticky="w")
            entry = tk.Entry(right_frame, width=50)
            entry.grid(row=row, column=1, sticky="w")
            self.entries[field] = entry
            row += 1

        tk.Button(right_frame, text="Save Changes", command=self.save_changes).grid(row=row, column=0)
        tk.Button(right_frame, text="Save All to File", command=self.save_csv).grid(row=row, column=1)

        self.populate_listbox()

    def populate_listbox(self):
        self.listbox.delete(0, tk.END)
        for i, row in enumerate(self.data):
            display = f"{row.get('MERKEY','')} - {row.get('DisplayName','')}"
            self.listbox.insert(tk.END, display)

    def search(self):
        query = self.search_var.get().lower()
        self.listbox.delete(0, tk.END)

        for i, row in enumerate(self.data):
            if query in row.get("MERKEY","").lower() or \
               query in row.get("DisplayName","").lower():
                display = f"{row.get('MERKEY','')} - {row.get('DisplayName','')}"
                self.listbox.insert(tk.END, display)

    def load_selected(self, event):
        selection = self.listbox.curselection()
        if not selection:
            return

        index = selection[0]
        text = self.listbox.get(index)
        merkey = text.split(" - ")[0]

        for i, row in enumerate(self.data):
            if row.get("MERKEY") == merkey:
                self.current_index = i
                break

        self.display_record()

    def display_record(self):
        if self.current_index is None:
            return

        row = self.data[self.current_index]

        for field, entry in self.entries.items():
            entry.config(state="normal")
            entry.delete(0, tk.END)
            entry.insert(0, row.get(field,""))
            if field in READONLY_FIELDS:
                entry.config(state="readonly")

    def save_changes(self):
        if self.current_index is None:
            return

        for field in EDITABLE_FIELDS:
            self.data[self.current_index][field] = self.entries[field].get().strip()

        messagebox.showinfo("Updated", "Changes saved in memory.\nClick 'Save All to File' to commit.")

if __name__ == "__main__":
    root = tk.Tk()
    app = CatalogEditor(root)
    root.mainloop()