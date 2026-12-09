@echo off
setlocal
chcp 65001 >nul
"%~dp0.venv\Scripts\python.exe" "%~dp0start_ollama.py" %*
exit /b %ERRORLEVEL%
