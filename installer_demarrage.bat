@echo off
rem Installe le demarrage silencieux de WifiBot au logon (aucune fenetre).
set DEST=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
copy /Y "%~dp0lancer_silencieux.vbs" "%DEST%\WifiBot.vbs" >nul
if errorlevel 1 (
  echo Echec de la copie vers "%DEST%"
) else (
  echo WifiBot demarrera silencieusement a chaque ouverture de session.
  echo Pour retirer : supprimer "%DEST%\WifiBot.vbs"
)
pause
