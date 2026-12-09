@echo off
REM ============================================================================
REM  svg\spike2.bat — load-once measurement: weight dtypes, VRAM after load,
REM  generation time and tokens/s per image. Runs two modes, each in its own
REM  process: "asis" (exactly like upstream) and "bf16" (all weights forced bf16).
REM  Stop the relief app / ComfyUI / chat LLM first.
REM     cd /d F:\relief  &  git pull  &  svg\spike2.bat
REM  Writes only inside svg\env\results2\.
REM ============================================================================
setlocal
call "%~dp0_env.bat" || exit /b 1
set CUDA_VISIBLE_DEVICES=0
set A=%~dp0..\docs\ui-ux\project\assets
set R=%ROOT%\results
if not exist "%VENV%" ( echo Run svg\setup_env.bat first. & exit /b 1 )

nvidia-smi --query-gpu=memory.used,memory.total --format=csv
set IMGS="%A%\heightmap.png" "%A%\neon.jpg" "%A%\portrait.jpg" "%R%\synthetic_logo.png" "%R%\synthetic_lineart.png"

echo( & echo ===== mode: asis =====
"%VENV%" "%~dp0spike2.py" asis "%ROOT%\results2" %IMGS%
echo( & echo ===== mode: bf16 =====
"%VENV%" "%~dp0spike2.py" bf16 "%ROOT%\results2" %IMGS%
echo(
echo Paste back: svg\env\results2\asis\summary.txt and svg\env\results2\bf16\summary.txt
