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

' Copie scellee des journaux au logon : rattrape la tache de 3 h 10 quand le poste
' etait eteint. « copie-quotidienne » ne copie pas si la derniere copie a moins de 20 h.
shell.Run """" & dossier & "5_copie_journaux.bat""", 0, False
