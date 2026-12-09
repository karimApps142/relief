@echo off
REM ============================================================================
REM  svg\spike.bat — measure Unlimited-SVG on this GPU (time, peak VRAM, quality).
REM  Run after svg\setup_env.bat. Stop the relief app / ComfyUI / chat LLM first
REM  so the GPU is empty (nvidia-smi below shows what is still loaded).
REM     cd /d F:\relief  &  svg\spike.bat
REM  Writes only inside svg\env\ (results: svg\env\results\summary.txt).
REM ============================================================================
setlocal
call "%~dp0_env.bat" || exit /b 1
set CUDA_VISIBLE_DEVICES=0
set A=%~dp0..\docs\ui-ux\project\assets

if not exist "%VENV%" ( echo Run svg\setup_env.bat first. & exit /b 1 )
echo --- GPU before (should be nearly empty) ---
nvidia-smi --query-gpu=memory.used,memory.total --format=csv
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv

"%VENV%" "%~dp0spike.py" "%ROOT%\Unlimited-SVG\infer_hf.py" "%ROOT%\results" "%A%\heightmap.png" "%A%\neon.jpg" "%A%\portrait.jpg"
exit /b %errorlevel%
