@echo off
rem Ecoa: prepara o ambiente na primeira vez e inicia o servidor.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Preparando o Ecoa pela primeira vez, isso leva um minuto...
  where py >nul 2>nul
  if not errorlevel 1 (py -3 -m venv .venv) else (python -m venv .venv)
  if not exist .venv\Scripts\python.exe (
    echo Nao achei o Python. Instale em https://www.python.org/downloads/ e rode de novo.
    pause
    exit /b 1
  )
  .venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
)
.venv\Scripts\python.exe -m ecoa %*
pause
