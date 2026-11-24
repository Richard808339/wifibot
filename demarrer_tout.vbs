' Demarre les briques WifiBot sans fenetre : monitor + bot client + bot surveillance.
' Deux bots = deux jetons distincts (aucun conflit 409).
' Copier ce fichier dans le dossier Demarrage si tu veux un lancement automatique au logon.
Set shell = CreateObject("WScript.Shell")
dossier = "C:\Users\HP\Bureau\WifiBot\"
exe = dossier & ".venv\Scripts\python.exe"
shell.CurrentDirectory = dossier
shell.Run """" & exe & """ """ & dossier & "monitor.py""", 0, False
WScript.Sleep 2000
shell.Run """" & exe & """ """ & dossier & "bot_client.py""", 0, False
shell.Run """" & exe & """ """ & dossier & "bot_surveillance.py""", 0, False
shell.Run """" & exe & """ """ & dossier & "portail.py""", 0, False

shell.Run """" & exe & """ """ & dossier & "orchestrateur.py""", 0, False
