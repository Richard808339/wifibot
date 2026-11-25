"""Durcissement (suite) : jetons d'API nommés, rôles, relance bornée, scellement des journaux.

Ce que l'on verifie :
  #15  un jeton nommé ouvre /api, expire, se révoque, et n'est jamais stocké en clair ;
  #14  une session client ne peut pas servir de session admin (et l'inverse) ;
  #20  l'orchestrateur refuse tout script hors de sa liste fixe ;
  #32  un journal modifié après scellement est détecté.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402
import auth  # noqa: E402
import core  # noqa: E402
import orchestrateur  # noqa: E402
import portail  # noqa: E402
import scellement  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_jetons.db"
MOT_DE_PASSE = "MotDePasseTest2026!"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.definir_client_wifi(DB, "wifi a", "Soubre", "Kone", "Awa", "Madame")
    core.creer_vendeur(DB, "koffi", "0707", "soubre", "alain", "k@ex.com", "wifi a")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "Alino2026!")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.API_TOKEN = ""                      # on teste uniquement les jetons nommes
    portail.evts = type("FauxEvts", (), {
        "publier": staticmethod(lambda *a, **k: False),
        "acces_refuse": staticmethod(lambda *a, **k: False),
        "interroger": staticmethod(lambda *a, **k: None)})()
    serveur = portail.servir(port=0, bind="127.0.0.1")
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=5)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()

    print("== #15 jeton nomme, expiration, revocation ==")
    ok, msg, jeton = core.creer_jeton_api(DB, "collecteur", 30, par="test")
    verifie("jeton cree", ok and len(jeton) > 20, msg)
    verifie("verifie en base", (core.verifier_jeton_api(DB, jeton) or {}).get("nom") == "COLLECTEUR",
            str(core.verifier_jeton_api(DB, jeton)))
    r = client.get("/api/etat", headers={"X-Api-Token": jeton})
    verifie("le jeton ouvre /api", r.status_code == 200, str(r.status_code))
    verifie("un autre jeton est refuse",
            client.get("/api/etat", headers={"X-Api-Token": jeton + "x"}).status_code == 401, "faux")

    brut = open(DB, "rb").read().decode("latin-1", "ignore")
    verifie("le jeton n'est pas stocke en clair", jeton not in brut, "jeton en clair dans la base")

    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE jetons_api SET expire_ts = ? WHERE nom = 'COLLECTEUR'",
                     (int(time.time()) - 60,))
    conn.close()
    verifie("jeton expire : refuse",
            client.get("/api/etat", headers={"X-Api-Token": jeton}).status_code == 401, "expire")
    liste = {j["nom"]: j for j in core.jetons_api(DB)}
    verifie("la liste dit EXPIRE", liste["COLLECTEUR"]["actif"] is False, str(liste))

    ok, msg, jeton2 = core.creer_jeton_api(DB, "collecteur", 5)     # remplace, redevient actif
    verifie("un nouveau jeton remplace l'ancien",
            client.get("/api/etat", headers={"X-Api-Token": jeton}).status_code == 401
            and client.get("/api/etat", headers={"X-Api-Token": jeton2}).status_code == 200,
            "remplacement")
    verifie("revocation", core.revoquer_jeton_api(DB, "collecteur") is True, "revoque")
    verifie("jeton revoque : refuse",
            client.get("/api/etat", headers={"X-Api-Token": jeton2}).status_code == 401, "revoque")

    print("== #14 sessions separees (pas de confusion de role) ==")
    jeton_client = portail.jeton_client("WIFI_A")
    r = client.get("/dashboard", cookies={"sess": jeton_client})
    verifie("une session client n'ouvre pas le tableau de bord",
            r.status_code in (302, 404), str(r.status_code))
    r = client.get("/comptes", cookies={"sess": jeton_client})
    verifie("une session client n'ouvre pas les mots de passe", r.status_code == 302, str(r.status_code))
    r = client.get("/api/etat", cookies={"sess": jeton_client})
    verifie("une session client n'ouvre pas /api", r.status_code == 401, str(r.status_code))
    jeton_admin = portail.jeton("admin")
    r = client.get("/mon-espace", cookies={"sesscli": jeton_admin})
    verifie("une session admin n'ouvre pas l'espace client",
            r.status_code == 302 and "/client/login" in (r.headers.get("location") or ""),
            str(r.status_code))

    print("== #20 relance bornee par la liste fixe ==")
    for intrus in ("../../evil.py", "config.py", "C:/Windows/System32/cmd.exe", "", "portail.py.bak"):
        verifie(f"relancer({intrus!r}) refuse", orchestrateur.relancer(intrus) is False, intrus)
    verifie("la liste ne contient que des scripts simples",
            all("/" not in s and "\\" not in s and s.endswith(".py")
                for s in orchestrateur.SURVEILLES.values()),
            str(orchestrateur.SURVEILLES))

    print("== #32 scellement des journaux ==")
    dossier = Path(tempfile.mkdtemp(prefix="scelle_"))
    base_mon = dossier / "monitor.db"
    conn = sqlite3.connect(str(base_mon))
    with conn:
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, "
                     "bot_id TEXT, action TEXT, vendeur TEXT, montant REAL, detail TEXT)")
    conn.close()
    (dossier / "portail.log").write_text("ligne 1\nligne 2\n", encoding="utf-8")
    (dossier / "bot.log").write_text("demarrage\n", encoding="utf-8")
    resultat = scellement.sceller(dossier, base_mon)
    verifie("scellement de deux journaux", resultat["nombre"] == 2, str(resultat))
    etat = scellement.verifier(dossier, base_mon)
    verifie("intact juste apres scellement", etat["intact"] is True, str(etat))

    # le service ecrit : le journal grandit, ce n'est pas une falsification
    ajout = "ligne 3\n"
    with open(dossier / "portail.log", "ab") as flux:   # binaire : pas de traduction \n -> \r\n
        flux.write(ajout.encode("utf-8"))
    etat = scellement.verifier(dossier, base_mon)
    verifie("croissance signalee, pas une modification",
            etat["intact"] is True and etat["grandis"].get("portail.log") == len(ajout), str(etat))
    (dossier / "portail.log").write_text("ligne 1\nligne 2\n", encoding="utf-8")

    # troncature : les octets scelles ne sont plus la
    (dossier / "bot.log").write_text("demar", encoding="utf-8")
    etat = scellement.verifier(dossier, base_mon)
    verifie("troncature detectee", "bot.log" in etat["modifies"], str(etat))
    (dossier / "bot.log").write_text("demarrage\n", encoding="utf-8")

    (dossier / "portail.log").write_text("ligne 1 modifiee\nligne 2\n", encoding="utf-8")
    etat = scellement.verifier(dossier, base_mon)
    verifie("modification detectee", etat["intact"] is False and "portail.log" in etat["modifies"],
            str(etat))
    verifie("signature globale differente", etat["signature_changee"] is True, str(etat))

    (dossier / "portail.log").write_text("ligne 1\nligne 2\n", encoding="utf-8")
    (dossier / "nouveau.log").write_text("apparu\n", encoding="utf-8")
    etat = scellement.verifier(dossier, base_mon)
    verifie("fichier ajoute signale", "nouveau.log" in etat["ajoutes"], str(etat))
    os.remove(dossier / "nouveau.log")
    (dossier / "bot.log").unlink()
    etat = scellement.verifier(dossier, base_mon)
    verifie("fichier disparu signale", "bot.log" in etat["disparus"], str(etat))
    verifie("sans scellement, la verification le dit",
            scellement.verifier(dossier, dossier / "vide.db")["scelle"] is False, "sans scellement")

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
