@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "SCRIPT_DIR=%~dp0"
if not defined LINGXI_PET_PYTHON (
  echo LINGXI_PET_PYTHON is required. Set it once to the python path returned by check_deps. 1>&2
  exit /b 2
)
"%LINGXI_PET_PYTHON%" "%SCRIPT_DIR%video_entry.py" %*
exit /b %ERRORLEVEL%
