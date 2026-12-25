@echo off
cd /d S:\BOT

:loop
node farmer_core.js
echo [BOT] exited, restart in 5s...
timeout /t 5 /nobreak >nul
goto loop
