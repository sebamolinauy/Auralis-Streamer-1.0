@echo off
title PDP Auralis — Servidor Barix
color 0A
cd /d "%~dp0"

echo.
echo  ==========================================
echo   PDP AURALIS — 118.300 MHz
echo   Sistema de Monitoreo Barix
echo  ==========================================
echo.

:: Verificar Python
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python no encontrado en el sistema.
    echo  Instala Python desde https://python.org
    echo.
    pause
    exit /b 1
)

:: Verificar Flask
python -c "import flask" >nul 2>&1
if errorlevel 1 (
    echo  [INFO] Instalando dependencias...
    python -m pip install -r requirements.txt
    echo.
)

echo  Puerto TCP Barix : 8000
echo  Panel web        : http://localhost:5000
echo.
echo  Presiona Ctrl+C para detener el servidor.
echo  ==========================================
echo.

python server.py

echo.
echo  Servidor detenido.
pause
