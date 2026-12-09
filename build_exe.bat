@echo off
rem Builds a local copy of the program. (GitHub builds the official releases for you.)
cd /d "%~dp0"
echo Installing the build tool (one time)...
python -m pip install --upgrade pyinstaller
echo.
echo Building OrganizeVideos ...
python -m PyInstaller --onedir --windowed --clean --noconfirm --name OrganizeVideos organize_videos_gui.py
if exist exiftool.exe copy /y exiftool.exe dist\OrganizeVideos\ >nul
if exist "exiftool(-k).exe" copy /y "exiftool(-k).exe" dist\OrganizeVideos\exiftool.exe >nul
if exist exiftool_files xcopy /e /i /y exiftool_files dist\OrganizeVideos\exiftool_files >nul
echo.
echo Done. Your program is in dist\OrganizeVideos  (run OrganizeVideos.exe).
echo If ExifTool is not installed on this PC, put exiftool.exe and the
echo exiftool_files folder in that same folder.
pause
