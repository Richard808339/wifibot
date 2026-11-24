' WifiBot en mode silencieux : aucune fenetre, aucun console, tout dans logs\.
' Les cinq briques tournent en arriere-plan (pythonw = pas de console Windows).
Set shell = CreateObject("WScript.Shell")
dossier = "C:\Users\HP\Bureau\WifiBot\"
exe = dossier & ".venv\Scripts\pythonw.exe"
shell.CurrentDirectory = dossier

For Each script In Array("monitor.py", "bot_client.py", "bot_surveillance.py", "portail.py", "orchestrateur.py")
    shell.Run """" & exe & """ """ & dossier & script & """", 0, False
    WScript.Sleep 2500
Next
