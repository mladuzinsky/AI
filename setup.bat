@echo off
REM Windows launcher: runs the local LLM setup with Python 3.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 setup_local_llm.py %*& goto :eof)
where python >nul 2>nul && (python setup_local_llm.py %*& goto :eof)
echo Python 3 is required. Install it with:  winget install Python.Python.3.12
echo or from https://www.python.org/downloads/windows/
exit /b 1
