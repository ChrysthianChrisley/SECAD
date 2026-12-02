@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
if not exist "%ROOT%\secad_painel.py" (
  echo ERRO: secad_painel.py nao encontrado em: %ROOT%
  echo Mantenha build_exe.bat dentro da pasta do projeto SECAD.
  pause
  exit /b 1
)
pushd "%ROOT%"
set "APP_VER=0.5.0"
for /f "usebackq delims=" %%v in (`python -c "import secad_version; print(secad_version.APP_VERSION)"`) do set "APP_VER=%%v"
set "EXE_NAME=SECAD_Andamentos_v%APP_VER%"
echo Pasta do projeto: %CD%
echo Gerando executavel portatil %EXE_NAME%.exe...
python -m PyInstaller --noconfirm --clean --onefile --name "%EXE_NAME%" --distpath "%ROOT%\dist" --workpath "%ROOT%\build" --specpath "%ROOT%" --paths "%ROOT%" --add-data "%ROOT%\painel_pdf.html;." --add-data "%ROOT%\assets\pguerj-uerj.png;." "%ROOT%\secad_painel.py"
if errorlevel 1 (
  echo.
  echo Falha ao gerar o executavel. Verifique se o PyInstaller esta instalado:
  echo   python -m pip install pyinstaller
  popd
  pause
  exit /b 1
)
echo.
echo Executavel gerado com sucesso em: %ROOT%\dist\%EXE_NAME%.exe
popd
pause
