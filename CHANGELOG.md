# Changelog

## 1.0.0
- First public release.
- Window app: choose folders, preview, sort, stop, undo.
- Sorts videos into `Camera / Year / Date` folders and keeps their original filenames.
- Recognises DJI, Sony (via the clip XML), GoPro, iPhone, Android phones, Insta360 (including newer models
  such as the Luna Ultra, read straight from the clip) and more.
- Proxy and sidecar files (.LRF, .LRV, .SRT, .THM, Sony .XML and Sony proxies) go next to their video.
- Every run is logged, so **Undo** can put everything back. Older sorts can be undone from `catalog.csv`.
- Your own camera rules live in `camera_rules.json` (button: **Camera rules…**) and survive updates.
