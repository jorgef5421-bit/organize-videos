# Organize Videos

Sort a messy drive of footage into tidy folders by **camera** and **date**, without renaming anything.

```
Sorted/
  Sony A7 IV/
    2026/
      2026-05-01/
        C0001.MP4
        C0001M01.XML        <- sidecar files travel with their video
  DJI Osmo Action 5 Pro/
  Insta360 Luna Ultra/
  ...
  catalog.csv               <- searchable list of every file
  undo_log.jsonl            <- lets you put everything back
```

<!-- Add a screenshot here:  ![Organize Videos window](docs/screenshot.png) -->

## Download

1. Go to the **[Releases](../../releases/latest)** page and download `OrganizeVideos-…-windows.zip`.
2. Unzip it anywhere and double-click **OrganizeVideos.exe**. Keep the folder together. ExifTool is included.

> **"Windows protected your PC"?** The program isn't code-signed (that costs money), so Windows shows this
> for new programs. Click **More info → Run anyway**. The source code is all in this repository, and the
> release is built automatically by GitHub from it.

## How to use it

1. **Choose your folders.** Where your videos are, and where to sort them to. Subfolders are included.
2. **Preview.** Shows how many videos were found, per camera. Nothing is changed.
3. **Sort.** Confirm, and watch the progress bar. **Stop** is there if you change your mind.

**Move** (the default) is fast and uses no extra space. **Copy** keeps your originals but needs room for a second copy.

### Undo

Press **Undo last sort…**. It shows how many files will go back, asks first, and puts every file where it came
from. Sorts made with an older version that kept no log can still be undone from `catalog.csv`.

### Editing software

Video editors (DaVinci Resolve, Premiere, …) will show moved clips as **offline** until you relink them.
Sort *before* you start a project when you can.

## What it recognises

- **DJI**: exact model from the clip (Osmo Action, Pocket, Mini, …)
- **Sony**: exact body from the clip's XML sidecar (A7 IV, FX3, ZV-E10, …)
- **Insta360**: exact model read from the clip, including newer cameras such as the Luna Ultra
- **GoPro, iPhone, Samsung, Pixel, Android phones, Canon, Panasonic, Nikon**: from camera tags or filename patterns
- Anything else goes into its own `Make Model` folder, or `Unknown`

Dates come from the **filename when it has the local time** (metadata is stored in UTC and would push evening
clips to the next day), otherwise from the video's metadata.

Related files go next to their video: `.LRF .LRV .SRT .THM`, Sony `.XML` and Sony proxy clips.

## Adding your own cameras

Press **Camera rules…**. It opens `camera_rules.json`, which you can edit in Notepad. Your rules are checked
before the built-in ones, and the file lives in `%APPDATA%\OrganizeVideos`, so **updating the program never
loses it**.

```json
{
  "filename_rules": [["^GOPR", "My GoPro"]],
  "path_rules":     [["DJI", "pocket", "DJI Osmo Pocket"]],
  "sony_models":    {"ILCE-7M4": "Sony A7 IV"}
}
```

See `camera_rules.example.json` for all the options. Invalid rules are ignored and mentioned in **Show details**.

## Safety

This program **moves files on your drive**. It has been tested, and every run can be undone, but it comes with
no warranty (see the license). Please:

- try a small folder, or **Copy** mode, the first time;
- keep a backup of anything irreplaceable;
- don't remove the `undo_log.jsonl` or `catalog.csv` in your sorted folder if you may want Undo later.

## Updating

Download the newest zip from Releases and unzip it over the old folder. Your settings and camera rules are kept.

## For developers

Windows, Python 3.10+ (tkinter included), and [ExifTool](https://exiftool.org) on your PATH or next to the program.

```
python organize_videos_gui.py                         # run the window
python organize_videos.py SOURCE DEST                 # command line, dry run
python organize_videos.py SOURCE DEST --execute --move
python organize_videos.py SOURCE DEST --undo --execute
python -m unittest discover -s tests -v               # tests (no ExifTool needed)
```

**Releasing:** change `__version__` in `organize_videos.py`, add a line to `CHANGELOG.md`, commit, then tag it
(`git tag v1.0.1 && git push --tags`, or draft a release on GitHub with that tag). GitHub Actions runs the tests,
builds the program, adds ExifTool and publishes the zip.

## Credits and license

MIT licensed (see `LICENSE`). Uses [ExifTool](https://exiftool.org) by Phil Harvey, which is distributed
with its own license.
