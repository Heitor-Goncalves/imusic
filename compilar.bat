@echo off
setlocal
title Compilar Vitrola
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Nao encontrei o Python. Instale em https://www.python.org/downloads/
  goto falhou
)

echo [1/4] Preparando o Python...
if not exist build\py\Scripts\python.exe python -m venv build\py
if errorlevel 1 goto falhou
build\py\Scripts\python -m pip install -q --upgrade -r requirements.txt pyinstaller
if errorlevel 1 goto falhou

echo [2/4] Baixando o ffmpeg e o QuickJS...
if not exist bin mkdir bin
if not exist bin\ffprobe.exe (
  curl.exe -fL -o build\ff.zip https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-lgpl.zip || goto falhou
  powershell -NoProfile -Command "$ErrorActionPreference='Stop'; Expand-Archive -Force build\ff.zip build\ff; Copy-Item build\ff\*\LICENSE.txt licencas\ffmpeg.txt; Copy-Item build\ff\*\bin\ffmpeg.exe bin; Copy-Item build\ff\*\bin\ffprobe.exe bin" || goto falhou
)
if not exist bin\qjs.exe (
  curl.exe -fL -o bin\qjs.exe https://github.com/quickjs-ng/quickjs/releases/latest/download/qjs-windows-x86_64.exe || goto falhou
)

echo [3/4] Compilando...
build\py\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --log-level WARN --name Vitrola --icon vitrola.ico --add-data "vitrola.html;." --add-data "LICENSE;." --add-data "licencas;licencas" --add-binary "bin\ffmpeg.exe;bin" --add-binary "bin\ffprobe.exe;bin" --add-binary "bin\qjs.exe;bin" --collect-all yt_dlp_ejs vitrola.py
if errorlevel 1 goto falhou

echo [4/4] Testando o executavel...
del build\teste.txt 2>nul
start "" /wait dist\Vitrola.exe --autoteste "%CD%\build\teste.txt"
if not exist build\teste.txt (
  echo O executavel nao passou no teste. Veja %LOCALAPPDATA%\Vitrola\vitrola.log
  goto falhou
)
type build\teste.txt
echo.
echo Pronto! O Vitrola.exe esta na pasta dist.
explorer dist
pause
exit /b 0

:falhou
echo.
echo Nao deu certo. Copie as mensagens acima para descobrir o motivo.
pause
exit /b 1
