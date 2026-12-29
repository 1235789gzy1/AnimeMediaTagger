@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto RUN
echo [AnimeMediaTagger] Creating local Python venv and installing requirements...
python -m venv .venv
".venv\Scripts\pip.exe" install -r requirements.txt
:RUN
echo ========================================================
echo   AnimeMediaTagger Local Server
echo   Default URL: http://127.0.0.1:8788
echo   Press Ctrl+C to stop.
echo ========================================================
".venv\Scripts\python.exe" run_local.py
pause
