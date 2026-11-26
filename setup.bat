@echo off
setlocal
cd /d "%~dp0"
echo.
echo === AI Dungeon Classic - instalacao ===
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [!!] Python nao encontrado. Instale o Python 3.10+ em https://www.python.org/downloads/
  echo      e marque "Add python.exe to PATH" durante a instalacao.
  pause
  exit /b 1
)

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo [!!] E preciso Python 3.10 ou mais novo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Criando ambiente virtual em .venv ...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [!!] Falha ao criar o ambiente virtual.
    pause
    exit /b 1
  )
)

echo Instalando dependencias...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
  echo [!!] Falha ao instalar as dependencias.
  pause
  exit /b 1
)

echo Baixando o tokenizer do GPT-2 para uso offline...
".venv\Scripts\python.exe" -c "from app.tokenizer import get_tokenizer; t = get_tokenizer('gpt2'); print('  [ok]' if t.exact else '  [!!] falhou:', t.name)"

echo.
echo Verificando o Ollama...
".venv\Scripts\python.exe" run.py --check
echo.
echo Instalacao concluida. Use start.bat para jogar.
pause
