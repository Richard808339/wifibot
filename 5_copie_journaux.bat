@echo off
rem Copie horodatee des journaux + sceau HMAC vers OneDrive, puis scellement local.
rem Tache « WifiBot-copie-journaux » : 3 h 10, rattrapage au logon si le poste etait eteint.
rem « copie-quotidienne » evite d'empiler une copie a chaque ouverture de session.
cd /d "%~dp0"
".venv\Scripts\python.exe" scellement.py copie-quotidienne "%USERPROFILE%\OneDrive\WifiBot\journaux"
".venv\Scripts\python.exe" scellement.py sceller
