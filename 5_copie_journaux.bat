@echo off
rem Copie horodatee des journaux + sceau HMAC vers OneDrive, puis scellement local.
rem Tache « WifiBot-copie-journaux » : 3 h 10, rattrapage au logon si le poste etait eteint.
rem « copie-quotidienne » evite d'empiler une copie a chaque ouverture de session.
cd /d "%~dp0"
".venv\Scripts\python.exe" scellement.py copie-quotidienne "%USERPROFILE%\OneDrive\WifiBot\journaux"
".venv\Scripts\python.exe" scellement.py sceller
rem Les sceaux horodates (OpenTimestamps) et leurs preuves .ots partent aussi hors du poste :
rem sans eux, la copie des journaux ne prouve rien contre une reecriture de la base locale.
if exist "sceaux" xcopy /D /Y /I "sceaux\*" "%USERPROFILE%\OneDrive\WifiBot\sceaux" >nul
rem Une preuve datee d'hier est souvent devenue verifiable : on reclame l'ancrage Bitcoin.
".venv\Scripts\python.exe" scellement.py maj-sceaux
