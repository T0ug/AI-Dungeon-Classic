@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Ambiente nao instalado. Rode setup.bat primeiro.
  pause
  exit /b 1
)
rem Abre o jogo em janela propria, sem console. Logs em %APPDATA%\AI Dungeon Classic\logs
start "" ".venv\Scripts\pythonw.exe" desktop.py %*
