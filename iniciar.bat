@echo off
chcp 65001 >nul 2>&1
title Video para Carrossel

:: Verificar se foi instalado
if not exist "venv" (
    echo  O app ainda nao foi instalado.
    echo  Execute instalar.bat primeiro.
    echo.
    pause
    exit /b 1
)

:: Ativar ambiente e iniciar
call venv\Scripts\activate.bat
echo.
echo  Abrindo o app no navegador...
echo  Para fechar, pressione Ctrl+C nesta janela.
echo.
streamlit run app.py --server.headless true
