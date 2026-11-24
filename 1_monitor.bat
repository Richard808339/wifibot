@echo off
REM Service de surveillance (port 8099) - laisser ouvert
cd /d "%~dp0"
".venv\Scripts\python.exe" monitor.py
