@echo off
cd /d "%~dp0"
echo ========================================================
echo   AnimeMediaTagger LAN GPU Worker
echo ========================================================
set "PY_EXE=python"
if exist "..\backend\.venv\Scripts\python.exe" set "PY_EXE=..\backend\.venv\Scripts\python.exe"

set "MODELS_ARG="
if exist "..\backend\data\models" set "MODELS_ARG=--models-dir ..\backend\data\models"

set /p MASTER_URL=Master IP or URL (e.g. 192.168.1.100, default 192.168.1.100:8788): 
if "%MASTER_URL%"=="" set MASTER_URL=192.168.1.100:8788
set /p THROTTLE=Throttle sleep ms per image (0=full speed, 200=light load, default 0): 
if "%THROTTLE%"=="" set THROTTLE=0
set /p BATCH=Network pull batch size (default 16): 
if "%BATCH%"=="" set BATCH=16
set /p GPU_SUB=GPU sub-batch size (default 4 for 6-8GB VRAM, 8-16 for 12GB+): 
if "%GPU_SUB%"=="" set GPU_SUB=4
echo Using Python: %PY_EXE%
echo Starting LAN GPU Worker to %MASTER_URL% (Press Ctrl+C to stop safely)
"%PY_EXE%" worker.py --server "%MASTER_URL%" --batch-size %BATCH% --gpu-sub-batch %GPU_SUB% --throttle-ms %THROTTLE% %MODELS_ARG%
pause
