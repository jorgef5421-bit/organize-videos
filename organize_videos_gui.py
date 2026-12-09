#!/usr/bin/env python3
"""
Organize Videos - a simple window for sorting footage by camera and date.

Keep this file in the same folder as organize_videos.py (the engine).
Build the .exe with build_exe.bat.
"""
import contextlib
import ctypes
import io
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import organize_videos as ov

APP_NAME = "Organize Videos"

# ---- look ------------------------------------------------------------------
BG = "#F3F4F6"
CARD = "#FFFFFF"
TEXT = "#111827"
MUTED = "#6B7280"
ACCENT = "#2563EB"
ACCENT_DARK = "#1D4ED8"
BORDER = "#D1D5DB"
GOOD = "#15803D"
BAD = "#B91C1C"
FONT = "Segoe UI"


def settings_path() -> Path:
    return ov.config_dir() / "settings.json"


class QueueWriter(io.TextIOBase):
    """Catches everything the engine prints and hands it to the window, line by line."""

    def __init__(self, q):
        self.q = q
        self.buf = ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.q.put(("log", line))
        return len(text)

    def flush(self):
        if self.buf:
            self.q.put(("log", self.buf))
            self.buf = ""


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.mutating = False          # True while files are actually being moved
        self.kind = None
        self.summary = None
        self.previewed_key = None
        self.undo_plan = None
        self.exiftool = ov.find_exiftool()

        root.title(f"{APP_NAME}  {ov.__version__}")
        root.configure(bg=BG)
        root.minsize(780, 600)
        self._styles()

        self.source_var = tk.StringVar()
        self.dest_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="move")
        self._load_settings()

        self._build()
        for v in (self.source_var, self.dest_var, self.mode_var):
            v.trace_add("write", self._on_input_changed)

        if not self.exiftool:
            self._banner("ExifTool wasn't found. Put exiftool.exe (and its exiftool_files folder) "
                         "in the same folder as this program, then open it again.")
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(100, self._poll)

    # ---- styling -----------------------------------------------------------
    def _styles(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=(FONT, 10))
        s.configure("TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=TEXT)
        s.configure("Card.TLabel", background=CARD)
        s.configure("Title.TLabel", font=(FONT, 20, "bold"))
        s.configure("Sub.TLabel", foreground=MUTED)
        s.configure("Step.TLabel", background=CARD, font=(FONT, 12, "bold"))
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(FONT, 9))
        s.configure("Big.TLabel", background=CARD, foreground=ACCENT, font=(FONT, 20, "bold"))
        s.configure("Status.TLabel", font=(FONT, 10))
        s.configure("TEntry", fieldbackground=CARD, bordercolor=BORDER, lightcolor=BORDER,
                    darkcolor=BORDER, padding=6)
        s.configure("Card.TRadiobutton", background=CARD, font=(FONT, 10, "bold"))
        s.map("Card.TRadiobutton", background=[("active", CARD)])
        s.configure("TButton", background=CARD, foreground=TEXT, bordercolor=BORDER, lightcolor=CARD,
                    darkcolor=CARD, focusthickness=0, focuscolor=CARD, padding=(14, 7))
        s.map("TButton", background=[("active", "#F9FAFB"), ("disabled", BG)],
              foreground=[("disabled", "#9CA3AF")])
        s.configure("Accent.TButton", background=ACCENT, foreground="white", bordercolor=ACCENT,
                    lightcolor=ACCENT, darkcolor=ACCENT, padding=(22, 9), font=(FONT, 10, "bold"))
        s.map("Accent.TButton", background=[("active", ACCENT_DARK), ("disabled", "#BFDBFE")],
              foreground=[("disabled", "white")], bordercolor=[("disabled", "#BFDBFE")],
              lightcolor=[("disabled", "#BFDBFE")], darkcolor=[("disabled", "#BFDBFE")])
        s.configure("Stop.TButton", foreground=BAD)
        s.configure("Link.TButton", background=BG, bordercolor=BG, lightcolor=BG, darkcolor=BG,
                    foreground=ACCENT, padding=(6, 4))
        s.map("Link.TButton", background=[("active", BG)], foreground=[("disabled", "#9CA3AF")])
        s.configure("Blue.Horizontal.TProgressbar", troughcolor="#E5E7EB", background=ACCENT,
                    bordercolor="#E5E7EB", lightcolor=ACCENT, darkcolor=ACCENT, thickness=10)
        s.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=26, borderwidth=0,
                    font=(FONT, 10))
        s.configure("Treeview.Heading", background="#F9FAFB", foreground=MUTED, font=(FONT, 9, "bold"),
                    relief="flat", padding=(8, 5))
        s.map("Treeview", background=[("selected", "#DBEAFE")], foreground=[("selected", TEXT)])
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    def _card(self, parent):
        return tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)

    # ---- layout --------------------------------------------------------------
    def _build(self):
        outer = ttk.Frame(self.root, padding=(26, 22, 26, 18))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        self.outer = outer

        ttk.Label(outer, text="Organize Videos", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(outer, text="Sort your footage into folders by camera and date. "
                              "Nothing changes until you press Sort.",
                  style="Sub.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 14))
        self.banner_row = 2

        # --- step 1: folders
        c1 = self._card(outer)
        c1.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        c1.columnconfigure(1, weight=1)
        pad = {"padx": 18}
        ttk.Label(c1, text="1   Choose your folders", style="Step.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(14, 8), **pad)

        ttk.Label(c1, text="Videos are in", style="Card.TLabel").grid(row=1, column=0, sticky="w", **pad)
        self.source_entry = ttk.Entry(c1, textvariable=self.source_var)
        self.source_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self.source_btn = ttk.Button(c1, text="Browse…", command=lambda: self._browse(self.source_var))
        self.source_btn.grid(row=1, column=2, padx=(8, 18), pady=4)

        ttk.Label(c1, text="Sort them into", style="Card.TLabel").grid(row=2, column=0, sticky="w", **pad)
        self.dest_entry = ttk.Entry(c1, textvariable=self.dest_var)
        self.dest_entry.grid(row=2, column=1, sticky="ew", pady=4)
        self.dest_btn = ttk.Button(c1, text="Browse…", command=lambda: self._browse(self.dest_var))
        self.dest_btn.grid(row=2, column=2, padx=(8, 18), pady=4)

        ttk.Label(c1, text="Subfolders are included. Videos already inside the destination are left alone.",
                  style="Muted.TLabel").grid(row=3, column=1, sticky="w", pady=(0, 8))

        modes = tk.Frame(c1, bg=CARD)
        modes.grid(row=4, column=0, columnspan=3, sticky="ew", padx=18, pady=(2, 14))
        self.move_rb = ttk.Radiobutton(modes, text="Move files  (recommended)", value="move",
                                       variable=self.mode_var, style="Card.TRadiobutton")
        self.move_rb.grid(row=0, column=0, sticky="w")
        ttk.Label(modes, text="Files leave their old folders. Fast, uses no extra disk space, and can be undone.",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=(24, 0))
        self.copy_rb = ttk.Radiobutton(modes, text="Copy files", value="copy",
                                       variable=self.mode_var, style="Card.TRadiobutton")
        self.copy_rb.grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Label(modes, text="Originals stay where they are. You need free space for a second copy of everything.",
                  style="Muted.TLabel").grid(row=3, column=0, sticky="w", padx=(24, 0))

        # --- step 2: preview
        c2 = self._card(outer)
        c2.grid(row=4, column=0, sticky="ew", pady=(0, 12))
        c2.columnconfigure(1, weight=1)
        ttk.Label(c2, text="2   Preview", style="Step.TLabel").grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 6))
        self.preview_btn = ttk.Button(c2, text="Preview what will happen", command=self.on_preview)
        self.preview_btn.grid(row=0, column=2, sticky="e", padx=18, pady=(12, 4))

        self.preview_hint = ttk.Label(c2, text="Press Preview to see what was found. This changes nothing.",
                                      style="Muted.TLabel")
        self.preview_hint.grid(row=1, column=0, columnspan=3, sticky="w", padx=18, pady=(0, 14))

        self.result_frame = tk.Frame(c2, bg=CARD)
        self.result_frame.columnconfigure(0, weight=1)
        stats = tk.Frame(self.result_frame, bg=CARD)
        stats.grid(row=0, column=0, sticky="w")
        self.videos_big = ttk.Label(stats, text="0", style="Big.TLabel")
        self.videos_big.grid(row=0, column=0, sticky="w")
        ttk.Label(stats, text="videos found", style="Muted.TLabel").grid(row=1, column=0, sticky="w")
        self.extra_big = ttk.Label(stats, text="0", style="Big.TLabel")
        self.extra_big.grid(row=0, column=1, sticky="w", padx=(40, 0))
        ttk.Label(stats, text="related files (proxies, subtitles, XML)", style="Muted.TLabel").grid(
            row=1, column=1, sticky="w", padx=(40, 0))
        tree_wrap = tk.Frame(self.result_frame, bg=CARD)
        tree_wrap.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        tree_wrap.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(tree_wrap, columns=("camera", "count"), show="headings", height=4)
        self.tree.heading("camera", text="Camera folder", anchor="w")
        self.tree.heading("count", text="Videos", anchor="e")
        self.tree.column("camera", anchor="w", stretch=True)
        self.tree.column("count", anchor="e", width=90, stretch=False)
        self.tree.grid(row=0, column=0, sticky="ew")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)

        # --- step 3: sort
        c3 = self._card(outer)
        c3.grid(row=5, column=0, sticky="ew", pady=(0, 12))
        c3.columnconfigure(1, weight=1)
        ttk.Label(c3, text="3   Sort", style="Step.TLabel").grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 6))
        btns = tk.Frame(c3, bg=CARD)
        btns.grid(row=0, column=2, sticky="e", padx=18, pady=(12, 4))
        self.stop_btn = ttk.Button(btns, text="Stop", style="Stop.TButton", command=self.on_stop)
        self.stop_btn.grid(row=0, column=0, padx=(0, 8))
        self.sort_btn = ttk.Button(btns, text="Sort my videos", style="Accent.TButton", command=self.on_sort)
        self.sort_btn.grid(row=0, column=1)
        self.sort_hint = ttk.Label(c3, text="Available after a preview. You'll be asked to confirm first.",
                                   style="Muted.TLabel")
        self.sort_hint.grid(row=1, column=0, columnspan=3, sticky="w", padx=18, pady=(0, 14))

        # --- status + progress
        self.status = ttk.Label(outer, text="", style="Status.TLabel", wraplength=700, justify="left")
        self.status.grid(row=6, column=0, sticky="w", pady=(2, 4))
        self.progress = ttk.Progressbar(outer, style="Blue.Horizontal.TProgressbar", mode="determinate")
        self.progress.grid(row=7, column=0, sticky="ew")
        self.progress.grid_remove()

        # --- footer
        foot = ttk.Frame(outer)
        foot.grid(row=8, column=0, sticky="ew", pady=(10, 0))
        foot.columnconfigure(3, weight=1)
        self.undo_btn = ttk.Button(foot, text="Undo last sort…", command=self.on_undo)
        self.undo_btn.grid(row=0, column=0)
        self.open_btn = ttk.Button(foot, text="Open sorted folder", command=self.on_open)
        self.open_btn.grid(row=0, column=1, padx=(8, 0))
        self.rules_btn = ttk.Button(foot, text="Camera rules…", command=self.on_rules)
        self.rules_btn.grid(row=0, column=2, padx=(8, 0), sticky="w")
        self.details_btn = ttk.Button(foot, text="Show details ▾", style="Link.TButton",
                                      command=self._toggle_details)
        self.details_btn.grid(row=0, column=4, sticky="e")

        self.details_frame = tk.Frame(outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.details_frame.columnconfigure(0, weight=1)
        self.log = tk.Text(self.details_frame, height=10, wrap="none", bg="#F9FAFB", fg=TEXT, relief="flat",
                           font=("Consolas", 9), padx=8, pady=6, state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        lsb = ttk.Scrollbar(self.details_frame, orient="vertical", command=self.log.yview)
        lsb.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=lsb.set)
        self.details_open = False

        self.locked = [self.source_entry, self.source_btn, self.dest_entry, self.dest_btn,
                       self.move_rb, self.copy_rb]

    # ---- small helpers ---------------------------------------------------------
    def _banner(self, text):
        b = tk.Label(self.outer, text=text, bg="#FEF2F2", fg=BAD, anchor="w", justify="left",
                     wraplength=720, padx=12, pady=8, font=(FONT, 10),
                     highlightbackground="#FECACA", highlightthickness=1)
        b.grid(row=self.banner_row, column=0, sticky="ew", pady=(0, 12))

    def _set_status(self, text, color=TEXT):
        self.status.configure(text=text, foreground=color)

    def _log(self, line):
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _toggle_details(self, force_open=False):
        if self.details_open and not force_open:
            self.details_frame.grid_remove()
            self.details_btn.configure(text="Show details ▾")
            self.details_open = False
        else:
            self.details_frame.grid(row=9, column=0, sticky="ew", pady=(8, 0))
            self.details_btn.configure(text="Hide details ▴")
            self.details_open = True
        self.root.geometry("")

    def _browse(self, var):
        start = var.get().strip() or str(Path.home())
        folder = filedialog.askdirectory(initialdir=start if Path(start).exists() else str(Path.home()),
                                         title="Choose a folder")
        if not folder:
            return
        var.set(os.path.normpath(folder))
        if var is self.source_var and not self.dest_var.get().strip():
            self.dest_var.set(os.path.normpath(str(Path(folder) / "Sorted")))

    def _key(self):
        return (self.source_var.get().strip(), self.dest_var.get().strip(), self.mode_var.get())

    def _on_input_changed(self, *_):
        if self.busy:
            return
        self.previewed_key = None
        self.summary = None
        self._show_summary(None)
        self._set_status("")
        self.refresh()

    def _load_settings(self):
        try:
            data = json.loads(settings_path().read_text(encoding="utf-8"))
            self.source_var.set(data.get("source", ""))
            self.dest_var.set(data.get("dest", ""))
            self.mode_var.set(data.get("mode", "move") if data.get("mode") in ("move", "copy") else "move")
        except (OSError, ValueError):
            pass

    def _save_settings(self):
        try:
            p = settings_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"source": self.source_var.get().strip(),
                                     "dest": self.dest_var.get().strip(),
                                     "mode": self.mode_var.get()}), encoding="utf-8")
        except OSError:
            pass

    def _validate(self):
        src, dest = self.source_var.get().strip(), self.dest_var.get().strip()
        if not src:
            return "Choose the folder your videos are in."
        if not Path(src).is_dir():
            return f"That videos folder can't be found:\n{src}"
        if not dest:
            return "Choose the folder to sort your videos into."
        try:
            if Path(src).resolve() == Path(dest).resolve():
                return "The two folders must be different."
        except OSError:
            pass
        return None

    def _show_summary(self, summary):
        for row in self.tree.get_children():
            self.tree.delete(row)
        if not summary:
            self.result_frame.grid_remove()
            self.preview_hint.grid()
            return
        self.preview_hint.grid_remove()
        self.videos_big.configure(text=f"{summary['videos']:,}")
        self.extra_big.configure(text=f"{summary['sidecars']:,}")
        for cam, n in summary["cameras"]:
            self.tree.insert("", "end", values=(cam, f"{n:,}"))
        self.result_frame.grid(row=1, column=0, columnspan=3, sticky="ew", padx=18, pady=(0, 14))

    def refresh(self):
        idle = not self.busy
        ready_inputs = bool(self.source_var.get().strip()) and bool(self.dest_var.get().strip())
        for w in self.locked:
            w.state(["!disabled"] if idle else ["disabled"])
        self.preview_btn.state(["!disabled"] if idle and ready_inputs and self.exiftool else ["disabled"])
        can_sort = (idle and self.summary is not None
                    and (self.summary["videos"] + self.summary["sidecars"]) > 0
                    and self.previewed_key == self._key())
        self.sort_btn.state(["!disabled"] if can_sort else ["disabled"])
        self.stop_btn.state(["!disabled"] if self.busy and self.kind == "sort" else ["disabled"])
        self.undo_btn.state(["!disabled"] if idle and self.dest_var.get().strip() else ["disabled"])
        self.open_btn.state(["!disabled"] if self.dest_var.get().strip()
                            and Path(self.dest_var.get().strip()).is_dir() else ["disabled"])
        if can_sort:
            self.sort_hint.configure(text="Ready. You'll be asked to confirm before anything is changed.")
        else:
            self.sort_hint.configure(text="Available after a preview. You'll be asked to confirm first.")

    # ---- running jobs in the background -------------------------------------------
    def _start(self, kind, job, *args, mutating=False, determinate=False):
        self.kind, self.busy, self.mutating = kind, True, mutating
        ov.CANCEL.clear()
        ov.PROGRESS = (lambda n, t: self.q.put(("progress", (n, t)))) if determinate else None
        self.progress.grid()
        if determinate:
            self.progress.configure(mode="determinate", value=0, maximum=100)
        else:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        self.refresh()
        threading.Thread(target=self._worker, args=(job,) + args, daemon=True).start()

    def _worker(self, job, *args):
        writer = QueueWriter(self.q)
        try:
            with contextlib.redirect_stdout(writer):
                result = job(*args)
            writer.flush()
            self.q.put(("done", result))
        except SystemExit as e:
            writer.flush()
            self.q.put(("error", str(e.code)))
        except Exception as e:      # shown to the person, never silently dropped
            writer.flush()
            self.q.put(("error", f"{type(e).__name__}: {e}"))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "progress":
                    n, total = payload
                    if str(self.progress.cget("mode")) != "determinate":
                        self.progress.stop()
                        self.progress.configure(mode="determinate")
                    self.progress.configure(maximum=max(total, 1), value=n)
                    verb = "Moving" if self.mode_var.get() == "move" else "Copying"
                    self._set_status(f"{verb} file {n:,} of {total:,}…")
                elif kind == "done":
                    self._finish()
                    self._on_done(payload)
                elif kind == "error":
                    self._finish()
                    self._on_error(payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _finish(self):
        self.progress.stop()
        self.progress.grid_remove()
        self.busy = False
        self.mutating = False
        ov.PROGRESS = None

    def _on_error(self, message):
        self._set_status("Something went wrong. Nothing else was changed after this point.", BAD)
        self._toggle_details(force_open=True)
        self.refresh()
        messagebox.showerror(APP_NAME, f"Something went wrong:\n\n{message}\n\nThe details panel has more.")

    # ---- actions ---------------------------------------------------------------------
    def on_preview(self):
        problem = self._validate()
        if problem:
            messagebox.showwarning(APP_NAME, problem)
            return
        self._save_settings()
        self._set_status("Reading your videos… this can take a few minutes on a big drive. "
                         "Nothing is being changed.")
        self._start("preview", ov.sort_files, self.source_var.get().strip(),
                    self.dest_var.get().strip(), False, self.mode_var.get() == "move")

    def on_sort(self):
        problem = self._validate()
        if problem:
            messagebox.showwarning(APP_NAME, problem)
            return
        move = self.mode_var.get() == "move"
        total = self.summary["videos"]
        extra = self.summary["sidecars"]
        verb = "Move" if move else "Copy"
        what = (f"{total:,} videos (and {extra:,} related files)" if total
                else f"{extra:,} leftover related files (next to their videos)")
        text = (f"{verb} {what} into:\n\n"
                f"{self.dest_var.get().strip()}\n\nYou can put everything back afterwards "
                f"with “Undo last sort”.")
        if move and Path(self.source_var.get().strip()).drive.lower() != \
                Path(self.dest_var.get().strip()).drive.lower():
            text += ("\n\nNote: the destination is on a different drive, so each file is copied and then "
                     "removed from the old place. That takes longer.")
        if move:
            text += ("\n\nVideo editors (like DaVinci Resolve) will show these clips as offline "
                     "until you relink them.")
        if not messagebox.askyesno(APP_NAME, text + "\n\nContinue?"):
            return
        self._save_settings()
        self._set_status("Starting…")
        self._start("sort", ov.sort_files, self.source_var.get().strip(), self.dest_var.get().strip(),
                    True, move, mutating=True, determinate=True)

    def on_stop(self):
        ov.CANCEL.set()
        self._set_status("Stopping after the current file…")
        self.stop_btn.state(["disabled"])

    def on_rules(self):
        try:
            path = ov.ensure_rules_file()
            if sys.platform == "win32":
                subprocess.Popen(["notepad.exe", str(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-t", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            self._set_status("Edit and save your camera rules, then press Preview again to use them.")
        except OSError as e:
            messagebox.showwarning(APP_NAME, f"Couldn't open the rules file:\n{e}")

    def on_open(self):
        folder = self.dest_var.get().strip()
        try:
            if sys.platform == "win32":
                os.startfile(folder)                       # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except OSError as e:
            messagebox.showwarning(APP_NAME, f"Couldn't open the folder:\n{e}")

    # --- undo (check first, then confirm, then do) ---
    @staticmethod
    def _undo_job(dest, execute):
        dest = Path(dest)
        if (dest / ov.JOURNAL_NAME).exists():
            from_catalog = False
        elif (dest / "catalog.csv").exists():
            from_catalog = True
        else:
            sys.exit("There is nothing to undo for this destination folder.")
        return (from_catalog,) + tuple(ov.undo(dest, execute, from_catalog))

    def on_undo(self):
        dest = self.dest_var.get().strip()
        if not dest or not Path(dest).is_dir():
            messagebox.showinfo(APP_NAME, "Choose the destination folder you sorted into, "
                                          "then press Undo.")
            return
        self._set_status("Checking what can be undone… nothing is being changed.")
        self._start("undo_check", self._undo_job, dest, False)

    # ---- results -----------------------------------------------------------------------
    def _on_done(self, result):
        kind = self.kind
        if kind == "preview":
            self.summary = result
            self.previewed_key = self._key()
            self._show_summary(result)
            left = (f" {result['orphans']:,} related files have no matching video and will stay where they are."
                    if result.get("orphans") else "")
            if result["videos"] == 0 and result["sidecars"] == 0:
                self._set_status("No new videos were found in that folder." + left, BAD)
            elif result["videos"] == 0:
                self._set_status(f"No new videos, but {result['sidecars']:,} leftover related files can be "
                                 f"filed next to their videos. Nothing has been changed yet." + left, GOOD)
            else:
                self._set_status("Preview ready. Nothing has been changed yet." + left, GOOD)
        elif kind == "sort":
            self.summary = None
            self.previewed_key = None
            self._show_summary(None)
            placed = result["placed"]
            extra = []
            if result["skipped"]:
                extra.append(f"{result['skipped']:,} were already there and skipped")
            if result["renamed"]:
                extra.append(f"{result['renamed']:,} got a _1 suffix because the name was taken")
            note = f" ({'; '.join(extra)})" if extra else ""
            if result["stopped"]:
                self._set_status(f"Stopped. {placed:,} files were sorted before you stopped{note}. "
                                 f"You can sort the rest later or press Undo.", BAD)
            else:
                self._set_status(f"Done! {placed:,} files sorted{note}. "
                                 f"A catalog.csv listing every file is in the destination folder.", GOOD)
        elif kind == "undo_check":
            from_catalog, restored, deleted, problems = result
            if restored == 0 and deleted == 0:
                self._set_status("Nothing can be put back.", BAD)
                if problems:
                    self._toggle_details(force_open=True)
                messagebox.showinfo(APP_NAME, "There is nothing to put back." +
                                    (f"\n\n{problems} files couldn't be restored (see details)."
                                     if problems else ""))
            else:
                parts = [f"{restored:,} files will be moved back to where they came from"]
                if deleted:
                    parts.append(f"{deleted:,} copies will be removed (the originals stay)")
                text = "; ".join(parts) + "."
                if problems:
                    text += f"\n\n{problems:,} files can't be restored and will be skipped (see details)."
                if from_catalog:
                    text += "\n\n(Using the catalog from an earlier sort.)"
                self._set_status("Undo is ready to run. Waiting for your OK.")
                if messagebox.askyesno(APP_NAME, text + "\n\nPut everything back now?"):
                    self._set_status("Putting files back…")
                    self._start("undo_run", self._undo_job, self.dest_var.get().strip(), True,
                                mutating=True)
                else:
                    self._set_status("Undo cancelled. Nothing was changed.")
        elif kind == "undo_run":
            _, restored, deleted, problems = result
            msg = f"Done. {restored:,} files put back"
            if deleted:
                msg += f", {deleted:,} copies removed"
            if problems:
                msg += f". {problems:,} couldn't be restored (see details)"
                if not self.details_open:
                    self._toggle_details(force_open=True)
            self._set_status(msg + ".", GOOD if not problems else BAD)
            self.summary = None
            self.previewed_key = None
            self._show_summary(None)
        self.refresh()

    def _on_close(self):
        if self.busy and self.mutating:
            messagebox.showinfo(APP_NAME, "Files are being changed right now. Press Stop and wait for it "
                                          "to finish, then close the window.")
            return
        self._save_settings()
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)     # crisp text on high-DPI screens
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
