"""Endy Analyser Windows desktop application."""

from contextlib import closing
import json
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from store import DATASETS, LABELS, PAGE_SIZE, groups, import_file, mark, open_database


class Analyser:
    def __init__(self, root):
        self.root = root
        self.path = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "EndyAnalyser" / "review.sqlite3"
        self.database = open_database(self.path)
        self.results = Queue()
        self.page = 0
        self.rows = {}
        root.title("Endy Analyser")
        root.geometry("1120x660")
        root.minsize(820, 480)

        outer = ttk.Frame(root, padding=12)
        outer.pack(fill="both", expand=True)
        toolbar = ttk.Frame(outer)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Label(toolbar, text="Log source").pack(side="left")
        self.dataset = ttk.Combobox(toolbar, values=tuple(DATASETS), state="readonly", width=16)
        self.dataset.current(0)
        self.dataset.pack(side="left", padx=6)
        self.import_button = ttk.Button(toolbar, text="Import files…", command=self.choose_files)
        self.import_button.pack(side="left")
        ttk.Label(toolbar, text="Verdict").pack(side="left", padx=(18, 0))
        self.verdict = ttk.Combobox(toolbar, values=("All", *LABELS), state="readonly", width=13)
        self.verdict.current(0)
        self.verdict.pack(side="left", padx=6)
        self.verdict.bind("<<ComboboxSelected>>", self.search)
        ttk.Label(toolbar, text="Search events").pack(side="left", padx=(12, 0))
        self.query = ttk.Entry(toolbar)
        self.query.pack(side="left", padx=6, fill="x", expand=True)
        self.query.bind("<Return>", self.search)
        ttk.Button(toolbar, text="Search", command=self.search).pack(side="left")

        table_frame = ttk.Frame(outer)
        table_frame.pack(fill="both", expand=True)
        columns = {
            "verdict": ("Verdict", 92),
            "dataset": ("Source", 100),
            "kind": ("Type", 102),
            "description": ("Event group", 330),
            "occurrences": ("Count", 64),
            "last_seen": ("Last seen (UTC)", 165),
        }
        self.table = ttk.Treeview(table_frame, columns=tuple(columns), show="headings", selectmode="browse")
        for key, (label, width) in columns.items():
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key == "description")
        self.table.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind("<Double-1>", self.details)

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=10)
        for label in ("Safe", "Unsafe", "Unreviewed"):
            ttk.Button(controls, text=f"Mark {label.lower()}",
                       command=lambda value=label: self.set_verdict(value)).pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="View sample", command=self.details).pack(side="left")
        self.next = ttk.Button(controls, text="Next", command=lambda: self.change_page(1))
        self.next.pack(side="right")
        self.previous = ttk.Button(controls, text="Previous", command=lambda: self.change_page(-1))
        self.previous.pack(side="right", padx=6)
        self.status = tk.StringVar(value=f"Local database: {self.path}")
        ttk.Label(outer, textvariable=self.status, wraplength=780).pack(anchor="w")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    def close(self):
        if self.import_button.instate(("disabled",)):
            messagebox.showinfo("Import running", "Wait for the current import to finish.")
            return
        self.database.close()
        self.root.destroy()

    def choose_files(self):
        paths = filedialog.askopenfilenames(
            title="Open Endy exports", filetypes=[
                ("Endy exports and archives", "*.csv *.log *.jsonl *.gz"), ("All files", "*.*"),
            ],
        )
        if paths:
            dataset = DATASETS[self.dataset.get()]
            self.import_button.state(["disabled"])
            self.status.set(f"Importing {len(paths)} file(s) as {self.dataset.get()}…")
            Thread(target=self.import_files, args=(paths, dataset), daemon=True).start()
            self.root.after(100, self.poll_import)

    def import_files(self, paths, dataset):
        totals = [0, 0, 0]
        errors = []
        try:
            with closing(open_database(self.path)) as database:
                for filename in paths:
                    try:
                        counts = import_file(database, Path(filename), dataset)
                    except Exception as error:
                        errors.append(f"{Path(filename).name}: {error}")
                    else:
                        totals = [total + count for total, count in zip(totals, counts)]
        except Exception as error:
            errors.append(str(error))
        self.results.put((totals, errors))

    def poll_import(self):
        try:
            (added, duplicates, rejected), errors = self.results.get_nowait()
        except Empty:
            self.root.after(100, self.poll_import)
            return
        self.import_button.state(["!disabled"])
        self.status.set(f"Added {added:,} · Already imported {duplicates:,} · Rejected {rejected:,}")
        self.search()
        if errors:
            messagebox.showerror("Import errors", "\n".join(errors))

    def search(self, _event=None):
        self.page = 0
        self.refresh()

    def change_page(self, amount):
        self.page += amount
        self.refresh()

    def refresh(self):
        verdict = self.verdict.get()
        rows = groups(self.database, "" if verdict == "All" else verdict, self.query.get(), self.page)
        self.rows = {row["signature"]: row for row in rows[:PAGE_SIZE]}
        self.table.delete(*self.table.get_children())
        for signature, row in self.rows.items():
            last_seen = (row["last_seen"] or "")[:19].replace("T", " ")
            self.table.insert("", "end", iid=signature, values=(
                row["verdict"], row["dataset"], row["kind"], row["description"], row["occurrences"], last_seen,
            ))
        self.previous.state(["!disabled" if self.page > 0 else "disabled"])
        self.next.state(["!disabled" if len(rows) > PAGE_SIZE else "disabled"])

    def selected(self):
        ids = self.table.selection()
        return self.rows.get(ids[0]) if ids else None

    def set_verdict(self, verdict):
        if row := self.selected():
            try:
                mark(self.database, row["signature"], verdict)
            except Exception as error:
                messagebox.showerror("Could not save verdict", str(error))
                return
            self.status.set(f"Saved {verdict.lower()} verdict.")
            self.refresh()
            if row["signature"] in self.rows:
                self.table.selection_set(row["signature"])
        else:
            messagebox.showinfo("Select an event group", "Select a row to mark its verdict.")

    def details(self, _event=None):
        if row := self.selected():
            window = tk.Toplevel(self.root)
            window.title("Event group sample")
            view = tk.Text(window, wrap="word", width=94, height=25)
            view.pack(fill="both", expand=True, padx=10, pady=10)
            view.insert("end", f"{row['description']}\n\n{row['occurrences']} observations"
                        f" · {row['verdict']}\nFirst seen: {row['first_seen'] or 'Unknown'}"
                        f"\nLast seen: {row['last_seen'] or 'Unknown'}\n\n")
            view.insert("end", json.dumps(json.loads(row["sample"]), ensure_ascii=False, indent=2))
            view.configure(state="disabled")


if __name__ == "__main__":
    root = tk.Tk()
    try:
        Analyser(root)
    except Exception as error:
        messagebox.showerror("Endy Analyser could not start", str(error))
        root.destroy()
    else:
        root.mainloop()
