"""Verrou par COMPTE client : cinq essais ratés bloquent le compte, pas seulement l'IP.

Le limiteur par adresse existe déjà (5 essais / 15 min). Il ne protège pas un compte
attaqué depuis plusieurs adresses : ce test simule des IP différentes en remettant le
limiteur à zéro, et vérifie que le compteur du compte, lui, persiste en base.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_verrou_compte.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def erreur(reponse: httpx.Response) -> str:
    return parse_qs(urlparse(reponse.headers.get("location", "")).query).get("err", [""])[0]


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    for nom, zone in (("WIFI_A", "SOUBRE"), ("WIFI_B", "COCODY")):
        core.creer_vendeur(DB, f"v_{nom.lower()}", zone=zone, nom_wifi=nom)
        core.definir_client_wifi(DB, nom, zone, f"client_{nom.lower()}", "", "Monsieur")
        core.definir_mot_de_passe_client(DB, nom, f"Secret{nom}2026", par="test")

    portail.DB_CLIENT = DB
    portail.LIMITEUR = portail.Limiteur()
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=10)

    def tentative(wifi: str, mdp: str, ip_neuve: bool = True):
        if ip_neuve:
            portail.LIMITEUR = portail.Limiteur()      # simule une adresse differente
        return client.post("/client/login",
                           data={"wifi": wifi, "action": "entrer", "mdp": mdp})

    print("== quatre essais ratés : le compte prévient, l'IP est remise à zéro ==")
    for i in range(1, 5):
        r = tentative("WIFI_A", "MauvaisMotDePasse")
        verifie(f"essai {i} : refus nommé et compté",
                r.status_code == 302 and "incorrect" in erreur(r).lower()
                and "compte" in erreur(r), f"{r.status_code} {erreur(r)}")
    conn = core.connect(DB)
    ligne = conn.execute("SELECT echecs, bloque_jusqua FROM tentatives_client "
                         "WHERE nom_wifi = 'WIFI_A'").fetchone()
    conn.close()
    verifie("compteur du compte à 4", ligne and int(ligne["echecs"]) == 4, str(ligne))
    verifie("pas encore bloqué", core.blocage_compte_client(DB, "WIFI_A") == 0, "")

    print("== cinquième essai : le COMPTE est bloqué ==")
    r = tentative("WIFI_A", "MauvaisMotDePasse")
    verifie("5e échec : 429", r.status_code == 429, str(r.status_code))
    verifie("page « Connexion bloquée »", "Connexion bloquée" in r.text
            and "5 essais" in r.text, r.text[:120])
    verifie("blocage persistant en base", core.blocage_compte_client(DB, "WIFI_A") > 0, "")

    print("== le bon mot de passe ne contourne pas le blocage ==")
    r = tentative("WIFI_A", "SecretWIFI_A2026")
    verifie("bon mot de passe refusé pendant le blocage", r.status_code == 429,
            str(r.status_code))
    r = tentative("WIFI_B", "SecretWIFI_B2026")
    verifie("un autre client n'est pas bloqué", r.status_code == 302
            and "/mon-espace" in (r.headers.get("location") or ""),
            f"{r.status_code} {r.headers.get('location')}")

    print("== après les 15 minutes : déblocage, puis compteur remis à zéro ==")
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE tentatives_client SET bloque_jusqua = ? WHERE nom_wifi = 'WIFI_A'",
                     (int(core.time.time()) - 1,))
    conn.close()
    verifie("plus de blocage", core.blocage_compte_client(DB, "WIFI_A") == 0, "")
    r = tentative("WIFI_A", "SecretWIFI_A2026")
    verifie("connexion acceptée après le délai", r.status_code == 302
            and "/mon-espace" in (r.headers.get("location") or ""), str(r.status_code))
    conn = core.connect(DB)
    reste = conn.execute("SELECT COUNT(*) FROM tentatives_client WHERE nom_wifi = 'WIFI_A'").fetchone()[0]
    conn.close()
    verifie("compteur effacé après succès", reste == 0, str(reste))

    print("== le compteur repart de zéro, pas de blocage résiduel ==")
    r = tentative("WIFI_A", "MauvaisMotDePasse")
    verifie("un échec après succès = 1/5", r.status_code == 302 and "compte" in erreur(r), "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
