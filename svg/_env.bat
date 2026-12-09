@echo off
REM svg\_env.bat — shared, process-local paths for the Unlimited-SVG env.
REM Called by setup_env.bat and spike.bat. Keeps EVERY write inside svg\env\
REM (git-ignored). Nothing here changes global/user environment or the registry.
for %%I in ("%~dp0env") do set ROOT=%%~fI
set BASEPY=F:\Python312\python.exe
set VENV=%ROOT%\.venv\Scripts\python.exe

REM caches that would otherwise land in C:\Users\<user>\...
set PIP_CACHE_DIR=%ROOT%\cache\pip
set PIP_DISABLE_PIP_VERSION_CHECK=1
set HF_HOME=%ROOT%\cache\hf
set HF_HUB_CACHE=%ROOT%\cache\hf\hub
set TORCH_HOME=%ROOT%\cache\torch
set CUDA_CACHE_PATH=%ROOT%\cache\cuda
set TEMP=%ROOT%\tmp
set TMP=%ROOT%\tmp
set PYTHONNOUSERSITE=1

for %%D in ("%ROOT%" "%ROOT%\cache" "%ROOT%\tmp") do if not exist "%%~D" mkdir "%%~D"
exit /b 0
