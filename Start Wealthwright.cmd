@echo off
title Wealthwright
cd /d "%~dp0"
rem Use Python from PATH if it is there, otherwise the Windows launcher or Anaconda.
set "PY=python"
where python >nul 2>nul || set "PY=py"
if "%PY%"=="py" where py >nul 2>nul || set "PY=%USERPROFILE%\anaconda3\python.exe"
"%PY%" app.py %*
if errorlevel 1 pause
