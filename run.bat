@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .venv\Scripts\python.exe (
  echo Dang tao moi truong Python...
  python -m venv .venv || goto :err
  .venv\Scripts\python.exe -m pip install -r requirements.txt || goto :err
)
.venv\Scripts\python.exe -m app.server
goto :eof
:err
echo Loi cai dat. Kiem tra Python da duoc cai chua.
pause
