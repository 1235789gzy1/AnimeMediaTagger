@echo off
cd /d "%~dp0"
echo ========================================================
echo   AnimeMediaTagger LAN GPU Worker (One-Click Start)
echo   Web Dashboard: http://127.0.0.1:8790
echo ========================================================
set "PY_EXE=python"
if exist "..\backend\.venv\Scripts\python.exe" set "PY_EXE=..\backend\.venv\Scripts\python.exe"

set "MODELS_ARG="
if exist "..\backend\data\models" set "MODELS_ARG=--models-dir ..\backend\data\models"

echo Using Python: %PY_EXE%
echo Tip: Double-click to reuse worker_config.json, or pass CLI args like:
echo      start_worker.bat --server 192.168.0.60 --batch-size 16 --gpu-sub-batch 4
"%PY_EXE%" worker.py %MODELS_ARG% %*
pause
