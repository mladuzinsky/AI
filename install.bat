@echo off
REM Windows launcher for install_grok.py.
REM Uses Python 3 when available; otherwise runs xAI's official PowerShell installer directly.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 install_grok.py %*& goto :eof)
where python >nul 2>nul && (python -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>nul && (python install_grok.py %*& goto :eof))
echo [!] Python 3.8+ not found; running xAI's installer directly (https://x.ai/cli/install.ps1).
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://x.ai/cli/install.ps1 | iex"
if errorlevel 1 (echo [x] The installer failed. See the messages above.& exit /b 1)
echo.
echo Open a new terminal and run:  grok
