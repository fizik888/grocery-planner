@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul
if errorlevel 1 if exist "python-path.txt" set /p "PY="<"python-path.txt"
if /I "%~1"=="--check" (
  "%PY%" --version
  exit /b
)
if exist ".testdeps\flask\__init__.py" set "PYTHONPATH=%CD%\.testdeps;%PYTHONPATH%"
"%PY%" -c "import flask, requests" 2>nul || "%PY%" -m pip install -r requirements.txt -q
if errorlevel 1 exit /b 1
"%PY%" app.py
pause
