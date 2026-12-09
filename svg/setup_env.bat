@echo off
REM ============================================================================
REM  svg\setup_env.bat — ISOLATED env for baidu/Unlimited-SVG (image -> SVG).
REM
REM  Spike / go-no-go only. Its own Python 3.12 venv with torch 2.6.0+cu124 and
REM  transformers 4.46.3, separate from F:\relief\.venv (torch 2.5.1+cu121,
REM  shared with ComfyUI).
REM
REM  WRITES ONLY INSIDE THIS REPO: everything goes in svg\env\ (git-ignored):
REM  venv, weights (~6.7 GB), pip/HF/torch/CUDA caches and temp files. Caches
REM  are redirected with process-local env vars; nothing global is changed.
REM  F:\Python312 is used read-only as the base interpreter; if it is missing
REM  the script stops (it never runs a Python installer).
REM
REM  Run over SSH:
REM     cd /d F:\relief  &  git pull  &  svg\setup_env.bat
REM  Then:  svg\spike.bat
REM ============================================================================
setlocal
title Unlimited-SVG environment setup
call "%~dp0_env.bat" || exit /b 1

echo(
echo [1/5] base Python 3.12 (read-only) ...
if not exist "%BASEPY%" (
  echo %BASEPY% not found. Not installing anything: ask before proceeding.
  exit /b 1
)
"%BASEPY%" --version || goto err

echo(
echo [2/5] isolated venv in %ROOT%\.venv ...
if not exist "%VENV%" "%BASEPY%" -m venv "%ROOT%\.venv" || goto err
"%VENV%" -m pip install --upgrade pip || goto err

echo(
echo [3/5] torch 2.6.0 + cu124 (PyPI torch on Windows is CPU-only, so use the cu124 index) ...
"%VENV%" -m pip install torch==2.6.0+cu124 torchvision==0.21.0+cu124 --index-url https://download.pytorch.org/whl/cu124 || goto err

echo(
echo [4/5] README pins (minus torch) + Unlimited-SVG source ...
"%VENV%" -m pip install transformers==4.46.3 tokenizers==0.20.3 safetensors==0.8.0 pillow==13.0.0 einops==0.8.2 addict==2.4.0 easydict==1.14 accelerate==1.16.0 requests==2.34.2 huggingface_hub==0.36.0 || goto err
if not exist "%ROOT%\Unlimited-SVG\infer_hf.py" (
  git clone --depth 1 https://github.com/baidu/Unlimited-SVG.git "%ROOT%\Unlimited-SVG" || goto err
)

echo(
echo [5/5] weights baidu/Unlimited-SVG (~6.7 GB) into %HF_HOME% ...
"%VENV%" -c "from huggingface_hub import snapshot_download as s; print(s('baidu/Unlimited-SVG'))" || goto err

echo(
"%VENV%" -c "import torch, transformers; print('torch', torch.__version__, '| cuda', torch.cuda.is_available(), '| bf16', torch.cuda.is_available() and torch.cuda.is_bf16_supported(), '| transformers', transformers.__version__)" || goto err
echo(
echo ===== SETUP OK =====  next: svg\spike.bat
exit /b 0

:err
echo(
echo ***** SETUP FAILED at the step above (errorlevel %errorlevel%) *****
exit /b 1
