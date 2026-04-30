@echo off
chcp 65001 >nul
echo ========================================
echo   Сборка Devices_Checker.exe 
echo ========================================

REM Проверка Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python не найден!
    pause
    exit /b 1
)

REM Создание venv (только если нет)
if not exist venv (
    echo [1/3] Создание виртуального окружения...
    python -m venv venv
) else (
    echo [1/3] Виртуальное окружение найдено.
)

call venv\Scripts\activate.bat

REM Установка зависимостей
echo [2/3] Установка зависимостей...
pip install --upgrade pip
REM тут прописал прокси, без прокси в корп сети не скачает и не соберет exe
pip install --proxy=http://@dm1n:@dm1n@172.24.230.4:8080 -r requirements.txt 

REM Очистка кэша PyInstaller
echo [3/3] Компиляция EXE...
rmdir /s /q build 2>nul
rmdir /s /q dist 2>nul
del *.spec 2>nul
rmdir /s /q %TEMP%\_MEI* 2>nul

REM 
pyinstaller --clean ^
    --name Devices_Checker ^
    --onefile ^
    --windowed ^
    --noupx ^
    --hidden-import checkers ^
    --hidden-import checkers.tk_checker ^
    --hidden-import checkers.inc_acc_checker ^
    --hidden-import checkers.modbus_checker ^
    --hidden-import checkers.di15_checker ^
    --hidden-import pymodbus ^
    --hidden-import serial ^
    --hidden-import socket ^
    --add-data "checkers;checkers" ^
    main.py

REM Проверка результата
if exist dist\Devices_Checker.exe (
    echo.
    echo ========================================
    echo   УСПЕШНО!
    echo   Размер: %~z1 байт
    echo   Путь: dist\Devices_Checker.exe
    echo ========================================
    explorer dist
) else (
    echo.
    echo ========================================
    echo   ОШИБКА! EXE не создан.
    echo ========================================
    pause
    exit /b 1
)
pause