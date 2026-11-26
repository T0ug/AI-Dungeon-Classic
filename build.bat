@echo off
setlocal
cd /d "%~dp0"
rem Gera dist\AI Dungeon Classic\ (programa) e dist\installer\AIDungeonClassic-Setup-<versao>.exe
rem Requer: setup.bat ja rodado, Inno Setup 6 (para o instalador) e, para embutir o
rem Ollama, o Ollama instalado nesta maquina.

if not exist ".venv\Scripts\python.exe" (
  echo Ambiente nao instalado. Rode setup.bat primeiro.
  exit /b 1
)
set "PY=.venv\Scripts\python.exe"
for /f "delims=" %%v in ('%PY% -c "import app; print(app.__version__)"') do set "VER=%%v"
echo === AI Dungeon Classic %VER% - build ===

echo [1/6] Dependencias de build
%PY% -m pip install --disable-pip-version-check -q -r requirements-build.txt
if errorlevel 1 exit /b 1

echo [2/6] Testes
%PY% -m pytest -q -p no:cacheprovider
if errorlevel 1 (
  echo [!!] Testes falharam; build interrompido.
  exit /b 1
)

echo [3/6] Icone e tokenizer
if not exist "assets\icon.ico" %PY% packaging\make_icon.py
%PY% -c "from app.tokenizer import get_tokenizer; import sys; sys.exit(0 if get_tokenizer('gpt2').exact else 1)"
if errorlevel 1 (
  echo [!!] Tokenizer do GPT-2 nao esta em .cache\tiktoken. Rode setup.bat com internet.
  exit /b 1
)

echo [4/6] Ollama embutido
%PY% packaging\collect_ollama.py build\ollama
if errorlevel 1 echo   [aviso] Ollama nao encontrado nesta maquina: o instalador sai sem Ollama embutido.

echo [5/6] Executavel (PyInstaller)
%PY% -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build\pyinstaller packaging\aidungeon.spec
if errorlevel 1 exit /b 1

echo [6/6] Instalador (Inno Setup)
set "ISCC="
for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do (
  if exist %%p if not defined ISCC set "ISCC=%%~p"
)
if not defined ISCC (
  for /f "delims=" %%i in ('where iscc 2^>nul') do if not defined ISCC set "ISCC=%%i"
)
if not defined ISCC (
  echo   [aviso] Inno Setup 6 nao encontrado. O programa esta em "dist\AI Dungeon Classic\".
  echo           Para gerar o instalador: winget install --id JRSoftware.InnoSetup -e
  exit /b 0
)
"%ISCC%" /Q /DAppVersion=%VER% packaging\installer.iss
if errorlevel 1 exit /b 1
echo.
echo Pronto: dist\installer\AIDungeonClassic-Setup-%VER%.exe
