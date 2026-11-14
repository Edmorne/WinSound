@echo off
title WinSound - PC sesi telefona
cd /d "%~dp0"
".venv\Scripts\python.exe" server.py
pause
