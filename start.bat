@echo off
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist ".testdeps\flask\__init__.py" set "PYTHONPATH=%CD%\.testdeps;%PYTHONPATH%"
"%PY%" -c "import flask, requests" 2>nul || "%PY%" -m pip install -r requirements.txt -q
"%PY%" app.py
pause
