@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul 2>&1
title Instalador - Transforme Videos em Carrosseis
color 0A

echo ============================================
echo   INSTALADOR - Video para Carrossel
echo ============================================
echo.

:: ------------------------------------------
:: 1. Verificar Python
:: ------------------------------------------
echo [1/5] Verificando Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    py --version >nul 2>&1
    if %errorlevel% neq 0 (
        echo.
        echo  ERRO: Python nao encontrado!
        echo.
        echo  Baixe e instale o Python em: https://www.python.org/downloads/
        echo  IMPORTANTE: marque a opcao "Add Python to PATH" durante a instalacao.
        echo.
        echo  Depois de instalar, feche este terminal e execute instalar.bat novamente.
        echo.
        pause
        exit /b 1
    )
    set PYTHON_CMD=py
) else (
    set PYTHON_CMD=python
)

for /f "tokens=*" %%i in ('%PYTHON_CMD% --version 2^>^&1') do set PYTHON_VERSION=%%i
echo   %PYTHON_VERSION% encontrado.
echo.

:: ------------------------------------------
:: 2. Criar ambiente virtual
:: ------------------------------------------
echo [2/5] Criando ambiente virtual...
if exist "venv" (
    echo   Ambiente virtual ja existe. Pulando...
) else (
    %PYTHON_CMD% -m venv venv
    if %errorlevel% neq 0 (
        echo  ERRO ao criar ambiente virtual.
        pause
        exit /b 1
    )
    echo   Ambiente virtual criado.
)
echo.

:: ------------------------------------------
:: 3. Instalar dependencias Python
:: ------------------------------------------
echo [3/5] Instalando dependencias Python...
call venv\Scripts\activate.bat
pip install --upgrade pip >nul 2>&1
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo  ERRO ao instalar dependencias.
    pause
    exit /b 1
)
echo   Dependencias instaladas.
echo.

:: ------------------------------------------
:: 4. Verificar ffmpeg
:: ------------------------------------------
echo [4/5] Verificando ffmpeg...
ffmpeg -version >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo  AVISO: ffmpeg nao encontrado!
    echo  O app precisa do ffmpeg para extrair audio dos videos.
    echo.
    echo  Para instalar:
    echo    Opcao 1: Baixe em https://ffmpeg.org/download.html
    echo    Opcao 2: Se tiver winget, rode: winget install ffmpeg
    echo    Opcao 3: Se tiver choco, rode:  choco install ffmpeg
    echo.
    echo  Depois de instalar, reinicie o terminal.
    echo.
) else (
    echo   ffmpeg encontrado.
)
echo.

:: ------------------------------------------
:: 5. Configurar chaves de API
:: ------------------------------------------
echo [5/5] Configurando chaves de API...
if exist ".env" (
    echo   Arquivo .env ja existe.
    echo   Se precisar alterar as chaves, edite o arquivo .env na pasta do app.
) else (
    echo.
    echo  Voce precisa de duas chaves de API:
    echo    - Groq (para transcrever audio, gratis): https://console.groq.com/keys
    echo    - Anthropic (para gerar conteudo): https://console.anthropic.com/
    echo.
    set /p GROQ_KEY="  Digite sua chave Groq (gsk_...): "
    set /p ANTHROPIC_KEY="  Digite sua chave Anthropic (sk-ant-...): "
    (
        echo GROQ_API_KEY=!GROQ_KEY!
        echo ANTHROPIC_API_KEY=!ANTHROPIC_KEY!
    ) > .env
    echo   Chaves salvas no arquivo .env
)
echo.

:: ------------------------------------------
:: Finalizado
:: ------------------------------------------
echo ============================================
echo   INSTALACAO CONCLUIDA!
echo ============================================
echo.
echo  Para usar o app, execute: iniciar.bat
echo.
pause
