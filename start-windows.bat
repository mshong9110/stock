@echo off
cd /d "%~dp0"
where python >/dev/null 2>/dev/null || (echo Python 3.12+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
if not exist .venv (
  echo First run: installing. This can take 1-2 minutes.
  python -m venv .venv || (pause & exit /b 1)
  .venv\Scripts\python -m pip install -q --upgrade pip
)
.venv\Scripts\python -m pip install -q -e . || (pause & exit /b 1)
.venv\Scripts\python -m msa.cli
pause
