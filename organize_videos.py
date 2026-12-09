#!/usr/bin/env python3
"""
Organize videos by camera model and date, keeping original filenames.

Result layout:
    DEST/<Camera model>/<Year>/<YYYY-MM-DD>/<original filename>
    DEST/catalog.csv   (searchable list of every file, with exact date/time)

Proxy and sidecar files (.LRF .SRT .THM .LRV, Sony .XML and Sony proxy
"C0001S03.MP4") are placed in the same folder as their matching video.

How the camera is identified:
    DJI     -> "Encoder" tag inside the video (e.g. "DJI OsmoAction5 Pro")
    Sony    -> model name inside the clip's .XML sidecar (e.g. ILCE-7M4)
    Others  -> Make/Model tags if present, then filename patterns, then folder names

Requires ExifTool: https://exiftool.org  (must be on your PATH)

Usage:
    python organize_videos.py SOURCE DEST              # dry run (changes nothing, prints summary)
    python organize_videos.py SOURCE DEST --verbose    # dry run, also lists every file
    python organize_videos.py SOURCE DEST --execute    # copy files
    python organize_videos.py SOURCE DEST --execute --move   # move files

Undo (every real run is logged to DEST/undo_log.jsonl):
    python organize_videos.py SOURCE DEST --undo             # preview what would be put back
    python organize_videos.py SOURCE DEST --undo --execute   # put moved files back where they were
                                                             # (copies made by a copy run are deleted,
                                                             #  but only if the original still exists)
    python organize_videos.py SOURCE DEST --undo-catalog     # for runs made BEFORE the log existed:
    python organize_videos.py SOURCE DEST --undo-catalog --execute   # rebuilds the undo from catalog.csv
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

__version__ = "1.0.0"

JOURNAL_NAME = "undo_log.jsonl"

# Hooks used by the window version (organize_videos_gui.py)
CANCEL = threading.Event()      # set() to stop a running sort after the current file
PROGRESS = None                 # optional callable(n, total) called before each file is handled

VIDEO_EXTS = ["mp4", "mov", "m4v", "mts", "m2ts", "avi", "mkv", "3gp", "insv"]
SIDECAR_EXTS = {".lrf", ".srt", ".thm", ".lrv", ".xml"}

SONY_PROXY_RX = re.compile(r"^C\d{4}S\d{2}$", re.I)       # C0262S03.MP4
SONY_XML_RX = re.compile(r"^C\d{4}M\d{2}\.xml$", re.I)    # C0262M01.XML  (other .xml files are ignored)

# Sony model codes (found in the XML sidecar) -> folder names. Add your own if one shows up as "Sony ILCE-xxxx".
SONY_MODELS = {
    "ILCE-7M4": "Sony A7 IV",   "ILCE-7M3": "Sony A7 III",  "ILCE-7M2": "Sony A7 II",
    "ILCE-7SM3": "Sony A7S III", "ILCE-7RM5": "Sony A7R V", "ILCE-7RM4": "Sony A7R IV",
    "ILCE-7C": "Sony A7C",      "ILCE-7CM2": "Sony A7C II", "ILCE-7CR": "Sony A7CR",
    "ILCE-9M3": "Sony A9 III",  "ILCE-1": "Sony A1",
    "ILCE-6700": "Sony A6700",  "ILCE-6600": "Sony A6600",  "ILCE-6400": "Sony A6400",
    "ILCE-6100": "Sony A6100",  "ILCE-6000": "Sony A6000",
    "ILME-FX3": "Sony FX3",     "ILME-FX30": "Sony FX30",   "ILME-FX6V": "Sony FX6",
    "ZV-E1": "Sony ZV-E1",      "ZV-E10": "Sony ZV-E10",    "ZV-1": "Sony ZV-1",
}

# Checked FIRST, by filename, before any metadata.
PRIORITY_FILENAME_RULES = [
    (r"^(VID|LRV|PRO_VID|PRO_LRV)_\d{8}_\d{6}_\d{2}_\d{3}", "Insta360"),
    (r"\.insv$", "Insta360"),
    (r"^lv_0_\d{14}", "CapCut Exports"),   # re-exported clips, no camera info
]

# (regex matched against "make model encoder" lowercased, folder name). First match wins.
CAMERA_RULES = [
    (r"gopro|hero\d", "GoPro"),
    (r"iphone|apple", "iPhone"),
    (r"samsung|sm-[a-z]\d", "Samsung Phone"),
    (r"pixel|google", "Google Pixel"),
    (r"sony|ilce|zv-|fx\d|ilme|dsc-|hdr-", "Sony"),
    (r"canon", "Canon"),
    (r"panasonic|lumix", "Panasonic"),
    (r"nikon", "Nikon"),
    (r"insta360", "Insta360"),
    (r"dji", "DJI"),
]

# Fallback when metadata has no make/model: guess from the filename
FILENAME_RULES = [
    (r"^DJI_", "DJI"),
    (r"^PXL_", "Google Pixel"),
    (r"^(GX|GH|GOPR)", "GoPro"),
    (r"^C\d{4}(S\d{2})?\.", "Sony"),
    (r"^MVI_", "Canon"),
    (r"^IMG_\d+\.mov$", "iPhone"),
    (r"^VID_\d{8}_\d{6}", "Android Phone"),
    (r"^\d{8}_\d{6}", "Samsung Phone"),
]

# Last resort for files whose exact model couldn't be read: use the FOLDER name.
# (generic camera, regex matched against the full source path in lowercase, folder name)
# Empty by default. Add your own in camera_rules.json (see the README).
PATH_RULES = []

# Filenames that contain the LOCAL recording time. Preferred over metadata,
# because video metadata is stored in UTC and shifts evening clips to the next day.
FILENAME_DATE_RULES = [
    re.compile(r"^DJI_(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})_"),
    re.compile(r"^(?:VID|LRV|PRO_VID|PRO_LRV)_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:[_.]|$)"),
    re.compile(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})"),
]


# ---- user-editable rules --------------------------------------------------------
# Your own rules live in camera_rules.json inside the app's settings folder
# (%APPDATA%\\OrganizeVideos on Windows), so they survive program updates.
RULES_FILE_NAME = "camera_rules.json"

RULES_TEMPLATE = {
    "_help": ("Add your own camera rules here, save the file, then press Preview again. "
              "Your rules are checked BEFORE the built-in ones. Patterns are regular expressions. "
              "camera_rules patterns are matched against lowercase 'make model encoder'; "
              "path_rules patterns against the lowercase full path. Examples are in _examples "
              "(move an example up to the real key to use it)."),
    "sony_models": {},
    "camera_rules": [],
    "filename_rules": [],
    "path_rules": [],
    "_examples": {
        "sony_models": {"ILCE-7M4": "Sony A7 IV"},
        "camera_rules": [["samsung|sm-[a-z]\\d", "Samsung Phone"]],
        "filename_rules": [["^PXL_", "Google Pixel"]],
        "path_rules": [["DJI", "pocket", "DJI Osmo Pocket"]],
    },
}

_BUILTIN_RULES = None


def config_dir() -> Path:
    base = os.environ.get("APPDATA")
    return (Path(base) if base else Path.home() / ".config") / "OrganizeVideos"


def rules_path() -> Path:
    return config_dir() / RULES_FILE_NAME


def ensure_rules_file() -> Path:
    """Create camera_rules.json from the template if it doesn't exist yet."""
    p = rules_path()
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(RULES_TEMPLATE, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def apply_user_rules():
    """Rebuild the rule tables from the built-in rules plus the user's camera_rules.json."""
    global _BUILTIN_RULES
    if _BUILTIN_RULES is None:
        _BUILTIN_RULES = {"priority": list(PRIORITY_FILENAME_RULES), "camera": list(CAMERA_RULES),
                          "filename": list(FILENAME_RULES), "path": list(PATH_RULES),
                          "sony": dict(SONY_MODELS)}
    PRIORITY_FILENAME_RULES[:] = _BUILTIN_RULES["priority"]
    CAMERA_RULES[:] = _BUILTIN_RULES["camera"]
    FILENAME_RULES[:] = _BUILTIN_RULES["filename"]
    PATH_RULES[:] = _BUILTIN_RULES["path"]
    SONY_MODELS.clear()
    SONY_MODELS.update(_BUILTIN_RULES["sony"])

    p = rules_path()
    if not p.exists():
        return 0
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("the file should contain a JSON object")
    except (OSError, ValueError) as e:
        print(f"Could not read your camera rules ({p}): {e}\nUsing the built-in rules only.")
        return 0

    def regex_ok(rx):
        try:
            re.compile(rx)
            return True
        except re.error:
            return False

    added = 0
    tables = (("priority_filename_rules", PRIORITY_FILENAME_RULES, 2, 0),
              ("camera_rules", CAMERA_RULES, 2, 0),
              ("filename_rules", FILENAME_RULES, 2, 0),
              ("path_rules", PATH_RULES, 3, 1))
    for key, table, width, rx_index in tables:
        mine = []
        for item in data.get(key) or []:
            if (isinstance(item, (list, tuple)) and len(item) == width
                    and all(isinstance(x, str) for x in item) and regex_ok(item[rx_index])):
                mine.append(tuple(item))
            else:
                print(f"Ignoring a rule in '{key}' that isn't valid: {item}")
        table[:] = mine + table              # your rules win over the built-in ones
        added += len(mine)
    sony = data.get("sony_models") or {}
    if isinstance(sony, dict):
        for k, v in sony.items():
            SONY_MODELS[str(k).strip().upper()] = str(v)
            added += 1
    if added:
        print(f"Using {added} of your own camera rules from {p}")
    return added


def find_exiftool():
    """Look for exiftool next to the program first, then on PATH. Returns a path or None."""
    here = []
    if getattr(sys, "frozen", False):
        here.append(Path(sys.executable).parent)
        if getattr(sys, "_MEIPASS", None):
            here.append(Path(sys._MEIPASS))
    else:
        here.append(Path(__file__).resolve().parent)
    for folder in here:
        for name in ("exiftool.exe", "exiftool(-k).exe", "exiftool"):
            cand = folder / name
            if cand.is_file():
                return str(cand)
    return shutil.which("exiftool")


def run_exiftool(source: Path):
    exe = find_exiftool()
    if not exe:
        sys.exit("ExifTool not found. Put exiftool.exe (and its exiftool_files folder) in the same folder "
                 "as this program, or install it from https://exiftool.org and add it to your PATH.")
    cmd = [exe, "-json", "-r", "-charset", "filename=utf8",
           "-Make", "-Model", "-Encoder", "-CreateDate", "-MediaCreateDate",
           "-DateTimeOriginal", "-Duration", "-ImageWidth", "-ImageHeight",
           "-VideoFrameRate"]
    for ext in VIDEO_EXTS:
        cmd += ["-ext", ext]
    cmd.append(str(source))
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.DEVNULL, check=False, creationflags=flags)
    except FileNotFoundError:
        sys.exit("ExifTool could not be started. Check that exiftool.exe is next to this program.")
    if not out.stdout.strip():
        return []
    return json.loads(out.stdout)


def read_sony_model(xml_path: Path):
    """Sony clip XML contains <Device manufacturer="Sony" modelName="ILCE-7M4" .../>"""
    try:
        text = xml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r'modelName="([^"]+)"', text)
    return m.group(1).strip() if m else None


INSTA360_MAGIC = b"8db42d694ccc418790edff439fe026bf"


def read_insta360_model(path):
    """Every Insta360 clip ends with a small trailer that contains the exact camera model
    (e.g. "Insta360 Luna Ultra"). Read it directly so new models are recognised automatically."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size < 128:
                return None
            f.seek(-32, os.SEEK_END)
            if f.read(32) != INSTA360_MAGIC:
                return None
            f.seek(-min(size, 65536), os.SEEK_END)
            tail = f.read()
    except OSError:
        return None
    for m in re.finditer(rb"\x12([\x08-\x40])(Insta360[\x20-\x7e]*)", tail):
        length = m.group(1)[0]
        text = m.group(2)[:length].decode("ascii", "ignore").strip()
        if len(text) == length:
            return re.sub(r'[<>:"/\\|?*]', "", text)
    return None


def dji_model_name(encoder: str):
    """'DJI OsmoAction5 Pro' -> 'DJI Osmo Action 5 Pro'"""
    m = re.match(r"^DJI\s+(\S.*)$", encoder.strip(), re.I)
    if not m:
        return None
    rest = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Z])", " ", m.group(1).strip())
    rest = re.sub(r'[<>:"/\\|?*]', "", rest)
    return f"DJI {rest}" if rest else None


def detect_camera(info: dict) -> str:
    path = info["SourceFile"]
    name = Path(path).name
    for pattern, label in PRIORITY_FILENAME_RULES:
        if re.search(pattern, name, re.IGNORECASE):
            return label

    insta_model = read_insta360_model(path)
    if insta_model:
        return insta_model

    xml_model = str(info.get("XmlModel", "") or "").strip()
    if xml_model:
        return SONY_MODELS.get(xml_model.upper(), f"Sony {xml_model}")

    make = str(info.get("Make", "") or "")
    model = str(info.get("Model", "") or "")
    encoder = str(info.get("Encoder", "") or "")
    make_model = f"{make} {model}".strip()

    camera = dji_model_name(encoder)
    if camera is None:
        haystack = f"{make_model} {encoder}".lower().strip()
        for pattern, label in CAMERA_RULES:
            if re.search(pattern, haystack):
                camera = label
                break
    if camera is None and make_model:
        camera = re.sub(r'[<>:"/\\|?*]', "", make_model)
    if camera is None:
        for pattern, label in FILENAME_RULES:
            if re.search(pattern, name, re.IGNORECASE):
                camera = label
                break
    if camera is None:
        return "Unknown"

    lowered = path.lower().replace("\\", "/")
    for generic, pattern, label in PATH_RULES:
        if camera == generic and re.search(pattern, lowered):
            return label
    return camera


def filename_datetime(name: str):
    for rx in FILENAME_DATE_RULES:
        m = rx.match(name)
        if m:
            try:
                return datetime(*map(int, m.groups()))
            except ValueError:
                pass
    return None


def parse_date(info: dict):
    """Returns (datetime, source) where source says where the date came from."""
    dt = filename_datetime(Path(info["SourceFile"]).name)
    if dt:
        return dt, "filename"
    for key in ("DateTimeOriginal", "CreateDate", "MediaCreateDate"):
        val = info.get(key)
        if not val or str(val).startswith("0000"):
            continue
        try:
            return datetime.strptime(str(val)[:19], "%Y:%m:%d %H:%M:%S"), "metadata"
        except ValueError:
            continue
    return datetime.fromtimestamp(Path(info["SourceFile"]).stat().st_mtime), "file modified time"


def match_key(stem: str) -> str:
    """Normalize a filename stem so proxies/sidecars map to their main video."""
    s = stem.upper()
    m = re.match(r"^(C\d{4})(?:S\d{2}|M\d{2})$", s)          # Sony proxy / XML
    if m:
        return m.group(1)
    m = re.match(r"^LRV_(\d{8}_\d{6})_01_(\d{3})$", s)       # Insta360 low-res
    if m:
        return f"VID_{m.group(1)}_00_{m.group(2)}"
    m = re.match(r"^LRV_(\d{8}_\d{6}_\d{3})$", s)             # Luna Ultra low-res preview (.lrv)
    if m:
        return f"VID_{m.group(1)}"
    return s


def find_base(path: Path, key: str, mtime: float, index: dict):
    cands = index.get(key, [])
    if not cands:
        return None

    def rank(b):
        sp = b["src"]
        return (sp.parent != path.parent,
                sp.parent.parent != path.parent.parent,
                abs(b["mtime"] - mtime))

    best = min(cands, key=rank)
    r = rank(best)
    if r[0] and r[1] and r[2] > 3600:      # different folders AND not close in time: don't guess
        return None
    return best


def unique_path(path: Path) -> Path:
    i = 1
    while True:
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
        i += 1


class Journal:
    """Append-only log of every file operation, written to disk as it happens
    so the log is still complete if the run is interrupted."""

    def __init__(self, path: Path, run_id: str):
        self.run_id = run_id
        self.f = open(path, "a", encoding="utf-8")

    def record(self, action: str, src: Path, dst: Path):
        entry = {"run": self.run_id, "action": action, "src": str(src), "dst": str(dst),
                 "size": dst.stat().st_size}
        self.f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())

    def close(self):
        self.f.close()


def place(src: Path, target: Path, move: bool, duplicates: list, renamed: list, journal=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.stat().st_size == src.stat().st_size:
            duplicates.append(str(src))      # same name + same size: treat as duplicate, skip
            return None
        target = unique_path(target)         # same name, different file: keep both
        renamed.append(f"{src}  ->  {target.name}")
    (shutil.move if move else shutil.copy2)(str(src), str(target))
    if journal:
        journal.record("move" if move else "copy", src, target)
    return target


def undo(dest: Path, execute: bool, from_catalog: bool = False):
    log = dest / JOURNAL_NAME
    entries = []
    if from_catalog:
        # For runs made before the undo log existed: rebuild the moves from catalog.csv
        catalog = dest / "catalog.csv"
        if not catalog.exists():
            sys.exit(f"No catalog found at {catalog}. Can't rebuild the undo.")
        with open(catalog, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("original_path") and r.get("new_path"):
                    entries.append({"run": "catalog", "action": "move", "src": r["original_path"],
                                    "dst": r["new_path"], "size": 0})
    else:
        if not log.exists():
            sys.exit(f"No undo log found at {log}. Nothing to undo. "
                     f"(For runs made before the log existed, try --undo-catalog.)")
        with open(log, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    print("  (ignoring one unreadable log line, probably from an interrupted run)")
    state = "REAL RUN - files will be put back" if execute else "dry run - nothing will be changed"
    print(f"Mode: UNDO ({state})")
    print(f"Log has {len(entries)} recorded operations from {len({e['run'] for e in entries})} run(s).\n")

    restored = deleted = 0
    problems, samples = [], []
    done = [False] * len(entries)
    undone_paths = set()
    for idx in range(len(entries) - 1, -1, -1):          # newest first
        e = entries[idx]
        src, dst = Path(e["src"]), Path(e["dst"])
        if e["action"] == "move":
            if not dst.exists():
                problems.append(f"can't restore, file is missing: {dst}")
                continue
            if src.exists():
                problems.append(f"original spot is already occupied, left in place: {src}")
                continue
            if execute:
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
            restored += 1
            if len(samples) < 5:
                samples.append(f"{dst.name}  ->  {src}")
        else:                                            # copy run: undo = remove the copy
            if dst.exists():
                if not src.exists():
                    problems.append(f"original is gone, so the copy was kept: {dst}")
                    continue
                if dst.stat().st_size != e["size"]:
                    problems.append(f"copy has changed since it was made, kept: {dst}")
                    continue
                if execute:
                    dst.unlink()
                deleted += 1
        done[idx] = True
        undone_paths.add(str(dst))

    print(f"{'Put back' if execute else 'Would put back'} {restored} moved files"
          + (f" and {'removed' if execute else 'remove'} {deleted} copies." if deleted else "."))
    for s in samples:
        print("  e.g. " + s)
    if problems:
        print(f"\n{len(problems)} files could not be undone:")
        for p in problems[:10]:
            print("  " + p)
        if len(problems) > 10:
            print(f"  ...and {len(problems) - 10} more")

    if not execute:
        print("\nDry run only. Add --execute to actually undo.")
        return restored, deleted, len(problems)

    # tidy up: empty folders, catalog rows, and the log itself
    for root, dirs, files in os.walk(dest, topdown=False):
        if Path(root) != dest and not os.listdir(root):
            os.rmdir(root)
    catalog = dest / "catalog.csv"
    if catalog.exists():
        with open(catalog, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames
            keep = [r for r in reader if r["new_path"] not in undone_paths]
        if keep:
            with open(catalog, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(keep)
        else:
            catalog.unlink()
    if from_catalog:
        if any(not d for d in done):
            print("\nSome files could not be undone (listed above); their rows were kept in catalog.csv.")
        else:
            print("\nUndo complete.")
        return restored, deleted, len(problems)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archived = dest / f"undo_log.undone-{stamp}.jsonl"
    log.rename(archived)
    remaining = [e for e, d in zip(entries, done) if not d]
    if remaining:                                        # keep unresolved ones so a re-run can retry
        with open(log, "w", encoding="utf-8") as f:
            for e in remaining:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(f"\nUndo finished with problems. {len(remaining)} entries kept in {log} so you can re-run --undo.")
    else:
        print(f"\nUndo complete. Old log saved as {archived.name}")
    return restored, deleted, len(problems)


def main():
    ap = argparse.ArgumentParser(description="Organize videos by camera model and date")
    ap.add_argument("source", type=Path)
    ap.add_argument("dest", type=Path)
    ap.add_argument("--execute", action="store_true", help="actually copy/move files (default is dry run)")
    ap.add_argument("--move", action="store_true", help="move instead of copy")
    ap.add_argument("--verbose", action="store_true", help="list every file during a dry run")
    ap.add_argument("--undo", action="store_true",
                    help="reverse the logged runs in DEST (preview unless --execute is added)")
    ap.add_argument("--undo-catalog", action="store_true",
                    help="undo a run made before the undo log existed, using DEST/catalog.csv "
                         "(preview unless --execute is added)")
    args = ap.parse_args()

    if args.undo or args.undo_catalog:
        undo(args.dest, args.execute, from_catalog=args.undo_catalog)
        return

    sort_files(args.source, args.dest, args.execute, args.move, args.verbose)


def sort_files(source, dest, execute, move, verbose=False):
    """Does the whole job (dry run unless execute=True). Returns a summary dict."""
    args = argparse.Namespace(source=Path(source), dest=Path(dest), execute=execute, move=move, verbose=verbose)
    apply_user_rules()
    if not args.source.is_dir():
        sys.exit(f"Source folder not found: {args.source}")

    mode = "MOVE" if args.move else "COPY"
    state = "REAL RUN - files will be changed" if args.execute else "dry run - nothing will be changed"
    print(f"Mode: {mode} ({state})")
    print("Reading metadata...")
    infos = run_exiftool(args.source)
    junk = [i for i in infos if Path(i["SourceFile"]).name.startswith("._")]
    infos = [i for i in infos if not Path(i["SourceFile"]).name.startswith("._")]
    dest_res = args.dest.resolve()

    def under_dest(i):
        try:
            Path(i["SourceFile"]).resolve().relative_to(dest_res)
            return True
        except ValueError:
            return False

    infos = [i for i in infos if not under_dest(i)]     # skip files already organized

    # ---- split into main videos and Sony proxies -------------------------
    bases, proxies = [], []
    for info in infos:
        src = Path(info["SourceFile"])
        item = {"src": src, "info": info, "mtime": src.stat().st_mtime}
        (proxies if SONY_PROXY_RX.match(src.stem) else bases).append(item)

    def finish_video(item, kind="video", note=""):
        info, src = item["info"], item["src"]
        camera = detect_camera(info)
        dt, date_source = parse_date(info)
        item.update(type=kind, camera=camera, dt=dt, date_source=date_source, note=note,
                    folder=args.dest / camera / f"{dt:%Y}" / f"{dt:%Y-%m-%d}")
        item["target"] = item["folder"] / src.name
        return item

    index = defaultdict(list)
    for b in bases:
        index[b["src"].stem.upper()].append(b)

    def sorted_video_index():
        """Videos filed by an earlier run (found by walking the destination, no ExifTool needed),
        so leftover proxy/sidecar files can still be filed next to them."""
        idx = defaultdict(list)
        if not args.dest.is_dir():
            return idx
        for root, _dirs, files in os.walk(args.dest):
            for f in files:
                if Path(f).suffix.lower().lstrip(".") not in VIDEO_EXTS or SONY_PROXY_RX.match(Path(f).stem):
                    continue
                p = Path(root) / f
                try:
                    parts = p.relative_to(args.dest).parts
                    if len(parts) != 4:                  # expected: camera / year / date / file
                        continue
                    dt = datetime.strptime(parts[2], "%Y-%m-%d")
                    mtime = p.stat().st_mtime
                except (ValueError, OSError):
                    continue
                idx[p.stem.upper()].append({"src": p, "info": {}, "mtime": mtime, "camera": parts[0],
                                            "dt": dt, "date_source": "already sorted", "folder": p.parent})
        return idx

    # ---- find sidecar files on disk (.LRF .SRT .THM .LRV, Sony .XML) -----
    sidecars = []
    for root, dirs, files in os.walk(args.source):
        dirs[:] = [d for d in dirs if (Path(root) / d).resolve() != dest_res]
        for f in files:
            if f.startswith("._"):
                continue
            ext = Path(f).suffix.lower()
            if ext not in SIDECAR_EXTS:
                continue
            if ext == ".xml" and not SONY_XML_RX.match(f):
                continue
            p = Path(root) / f
            sidecars.append({"src": p, "mtime": p.stat().st_mtime, "kind": ext.lstrip(".").upper()})
    for p in proxies:
        p["kind"] = "proxy"
    sidecars += proxies

    # ---- match each sidecar/proxy to its video (and read Sony models) ----
    attached, matches, orphan_proxies, orphans = Counter(), [], [], []
    unmatched = []
    for s in sidecars:
        base = find_base(s["src"], match_key(s["src"].stem), s["mtime"], index)
        if base:
            attached[s["kind"]] += 1
            matches.append((s, base))
            if s["kind"] == "XML":
                model = read_sony_model(s["src"])
                if model:
                    base["info"]["XmlModel"] = model
        elif s["kind"] == "proxy":
            orphan_proxies.append(s)
        else:
            unmatched.append(s)

    if unmatched:                         # maybe their video was filed by an earlier run
        done_index = sorted_video_index()
        for s in unmatched:
            base = find_base(s["src"], match_key(s["src"].stem), s["mtime"], done_index)
            if base:
                attached[s["kind"]] += 1
                matches.append((s, base))
            else:
                orphans.append(s["src"])  # stray .LRF/.SRT/.XML etc: left where it is

    # ---- decide camera + destination for everything ----------------------
    plan = []
    for b in bases:
        plan.append(finish_video(b))
    for s, base in matches:
        i = s.get("info", {})
        plan.append({"src": s["src"], "info": {}, "type": s["kind"], "camera": base["camera"],
                     "dt": base["dt"], "date_source": base["date_source"],
                     "note": f"with {base['src'].name}", "folder": base["folder"],
                     "target": base["folder"] / s["src"].name})
    for s in orphan_proxies:
        # proxy video whose original isn't on this drive: file it by its own date
        plan.append(finish_video(s, kind="video", note="proxy, original not found"))

    videos = [p for p in plan if p["type"] == "video"]
    print(f"Found {len(videos)} videos "
          f"(+ {sum(attached.values())} proxy/sidecar files that go with them; "
          f"skipped {len(junk)} macOS '._' junk files).\n")

    # ---- summary ---------------------------------------------------------
    counts = Counter(v["camera"] for v in videos)
    models = defaultdict(Counter)
    folders = defaultdict(Counter)
    for v in videos:
        i = v["info"]
        label = " | ".join(x for x in (i.get("Make", ""), i.get("Model", ""),
                                       i.get("Encoder", ""), i.get("XmlModel", "")) if x)
        if label:
            models[v["camera"]][label] += 1
        try:
            rel = v["src"].parent.relative_to(args.source)
        except ValueError:
            rel = v["src"].parent
        folders[v["camera"]][str(rel) if str(rel) != "." else "(top level of source)"] += 1

    print("Summary by camera (and which source folders they came from):")
    for cam, n in counts.most_common():
        print(f"\n  {cam}: {n}")
        for label, k in models[cam].most_common(5):
            print(f"      {k:5d}  model: {label}")
        for fol, k in folders[cam].most_common(6):
            print(f"      {k:5d}  from folder: {fol}")
        if len(folders[cam]) > 6:
            print(f"            ...and {len(folders[cam]) - 6} more folders")

    if attached:
        print("\nAttached to their videos: " + ", ".join(f"{k} x{n}" for k, n in attached.most_common()))
    if orphan_proxies:
        print(f"{len(orphan_proxies)} Sony proxy files have no original on this drive; they are filed by their own date.")
    if orphans:
        print(f"\n{len(orphans)} sidecar files had no matching video and will be left where they are:")
        for o in orphans[:10]:
            print("  " + str(o))
        if len(orphans) > 10:
            print(f"  ...and {len(orphans) - 10} more")

    # ---- copy / move -----------------------------------------------------
    duplicates, renamed, rows = [], [], []
    stopped = False
    journal = None
    if args.execute and plan:
        args.dest.mkdir(parents=True, exist_ok=True)
        journal = Journal(args.dest / JOURNAL_NAME, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    for n, p in enumerate(plan, 1):
        src, target = p["src"], p["target"]
        if args.execute:
            if CANCEL.is_set():
                stopped = True
                print("\nStopped by user. Files already sorted can be put back with Undo.")
                break
            if PROGRESS:
                PROGRESS(n, len(plan))
            if n % 25 == 0 or n == len(plan):
                print(f"  {'moving' if args.move else 'copying'} file {n} of {len(plan)}...", flush=True)
            target = place(src, target, args.move, duplicates, renamed, journal)
            if target is None:
                continue
        elif args.verbose:
            print(f"{src.name}  ->  {target.relative_to(args.dest)}")
        i = p["info"]
        rows.append({
            "type": p["type"], "camera": p["camera"], "date": f"{p['dt']:%Y-%m-%d %H:%M:%S}",
            "date_source": p["date_source"], "original_path": str(src), "new_path": str(target),
            "note": p["note"], "make": i.get("Make", ""), "model": i.get("Model", ""),
            "encoder": i.get("Encoder", ""), "xml_model": i.get("XmlModel", ""),
            "duration": i.get("Duration", ""), "width": i.get("ImageWidth", ""),
            "height": i.get("ImageHeight", ""), "fps": i.get("VideoFrameRate", ""),
        })

    if journal:
        journal.close()

    if duplicates:
        print(f"\nSkipped {len(duplicates)} files that already exist at the destination (same name and size).")
    if renamed:
        print(f"\n{len(renamed)} files shared a name with a different file and got a _1 suffix:")
        for r in renamed:
            print("  " + r)

    if args.execute and rows:
        args.dest.mkdir(parents=True, exist_ok=True)
        catalog = args.dest / "catalog.csv"
        merged = {}
        if catalog.exists():                      # keep entries from earlier runs
            with open(catalog, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    merged[r["new_path"]] = r
        for r in rows:
            merged[r["new_path"]] = r
        fields = list(rows[0].keys())
        for r in merged.values():
            fields += [k for k in r if k not in fields]
        with open(catalog, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(sorted(merged.values(), key=lambda r: (r.get("camera", ""), r.get("date", ""), r.get("original_path", ""))))
        print(f"\nDone. Catalog written to {catalog}")
        print(f"Undo log: {args.dest / JOURNAL_NAME}   (to undo: run the same command with --undo, then --undo --execute)")
    elif not args.execute:
        print("\nDry run only. Add --execute to actually organize the files.")


    return {"videos": len(videos), "sidecars": sum(attached.values()),
            "cameras": counts.most_common(), "orphans": len(orphans), "placed": len(rows) if execute else 0,
            "skipped": len(duplicates), "renamed": len(renamed), "stopped": stopped}


if __name__ == "__main__":
    main()
