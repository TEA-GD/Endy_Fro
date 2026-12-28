@echo off
cd /d "%~dp0"
py -3 "%~dp0Analyser.pyw"
if errorlevel 1 pause
