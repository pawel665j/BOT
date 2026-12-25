@echo off
cd /d S:\BOT

echo [1/2] Проверка и установка зависимостей...
if not exist "node_modules\mineflayer" (
    echo Установка mineflayer и axios...
    call npm install mineflayer axios
) else (
    echo Зависимости уже установлены. Пропускаем шаг.
)

echo.
echo [2/2] Запуск моста BotM...
echo ------------------------------------------
node bridge.js

pause