@echo off
setlocal
cd /d "%~dp0"
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
  "%LocalAppData%\Programs\Python\Python312\python.exe" -B "%~dp0caption_keeper.py"
) else (
  py -3.12 -B "%~dp0caption_keeper.py"
)
if errorlevel 1 (
  echo.
  echo Check Python 3.12 x64 and requirements.txt for Caption Keeper 2.0.
  pause
)
