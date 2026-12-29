@echo off
cd /d "%~dp0"
echo ========================================================
echo   AnimeMediaTagger Windows ONNX Runtime Switcher
echo   Please close start_local.bat before switching!
echo ========================================================
echo   1. NVIDIA CUDA 12 GPU (onnxruntime-gpu 1.23.2 + cuDNN 9)
echo   2. NVIDIA CUDA 13 GPU (latest onnxruntime-gpu[cuda,cudnn])
echo   3. Windows DirectML (NVIDIA / AMD / Intel iGPU, no CUDA needed)
echo   4. CPU Only (onnxruntime)
echo ========================================================
set /p CHOICE=Select [1/2/3/4]: 
if "%CHOICE%"=="1" goto CUDA12
if "%CHOICE%"=="2" goto CUDA13
if "%CHOICE%"=="3" goto DML
if "%CHOICE%"=="4" goto CPU
echo Cancelled.
pause
exit /b 0
:CUDA12
".venv\Scripts\pip.exe" uninstall -y onnxruntime onnxruntime-directml onnxruntime-gpu
".venv\Scripts\pip.exe" install --force-reinstall "onnxruntime-gpu==1.23.2" nvidia-cudnn-cu12 nvidia-cublas-cu12
goto DONE
:CUDA13
".venv\Scripts\pip.exe" uninstall -y onnxruntime onnxruntime-directml onnxruntime-gpu
".venv\Scripts\pip.exe" install --force-reinstall "onnxruntime-gpu[cuda,cudnn]" "nvidia-cublas~=13.0"
goto DONE
:DML
".venv\Scripts\pip.exe" uninstall -y onnxruntime onnxruntime-directml onnxruntime-gpu
".venv\Scripts\pip.exe" install --force-reinstall onnxruntime-directml
goto DONE
:CPU
".venv\Scripts\pip.exe" uninstall -y onnxruntime onnxruntime-directml onnxruntime-gpu
".venv\Scripts\pip.exe" install --force-reinstall onnxruntime
:DONE
echo Done! You can now start start_local.bat.
pause
