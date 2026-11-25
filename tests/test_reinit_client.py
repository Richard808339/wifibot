"""Réinitialisation du mot de passe client : demande -> approbation -> lien à usage unique.

Ce que le test doit prouver :
  - un client qui a oublié son mot de passe peut DEMANDER une réinitialisation sans
    session administrateur, et cette demande ne change RIEN au mot de passe ;
  - seule une session administrateur approuve, et le lien n'est affiché qu'une fois
    (la base n'en garde que l'empreinte) ;
  - le lien vaut 15 minutes, ne sert qu'une fois, et ne touche que le Wi-Fi concerné ;
  - les demandes sont limitées en fréquence (par Wi-Fi et par IP) ;
  - aucun paramètre d'URL n'est réfléchi en HTML (le bandeau est échappé).
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_reinit_client.db"
MOT_DE_PASSE_ADMIN = "AdminReinit@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def demandes(statut: str = "en_attente") -> list[dict]:
    return core.demandes_reinit(DB, statut)


def param(reponse: httpx.Response, nom: str) -> str:
    """Valeur d'un parametre de la redirection (Location), deja decodee."""
    return parse_qs(urlparse(reponse.headers.get("location", "")).query).get(nom, [""])[0]


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", telephone="0707070707", zone="Soubre", prenom="alain",
                       nom_wifi="WIFI_A", tablette="TAB-A", mot_de_passe="HotspotA2026")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur")
    core.creer_vendeur(DB, "yao", telephone="0101010101", zone="Cocody", prenom="paul",
                       nom_wifi="WIFI_B")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "AncienSecretA", par="test")
    core.definir_mot_de_passe_client(DB, "WIFI_B", "AncienSecretB", par="test")
    # les tests viennent tous de 127.0.0.1 : on relève la limite par IP pour le parcours,
    # puis on la teste séparément en fin de fichier.
    core.MAX_DEMANDES_IP_HEURE = 50

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE_ADMIN)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=10)
    anon = httpx.Client(base_url=base, follow_redirects=False, timeout=10)
    admin = {"sess": portail.jeton()}

    print("== l'entrée existe sur l'écran de connexion ==")
    r = client.get("/client/login?wifi=WIFI_A")
    verifie("page de connexion servie", r.status_code == 200, str(r.status_code))
    verifie("lien « Mot de passe oublié » présent",
            "Mot de passe oublié" in r.text and "/client/reinit?wifi=WIFI_A" in r.text, "")
    verifie("identifiant du client conservé", "WIFI_A" in r.text, "")

    print("== la demande ne touche pas au mot de passe ==")
    r = client.get("/client/reinit?wifi=WIFI_A")
    verifie("page de demande servie", r.status_code == 200
            and "Demander la réinitialisation" in r.text, str(r.status_code))
    verifie("approbation annoncée", "15 minutes" in r.text and "administrateur" in r.text, "")
    r = client.post("/client/reinit", data={"wifi": "WIFI_A"})
    verifie("demande acceptée (redirection)", r.status_code == 302
            and "/client/reinit?wifi=WIFI_A&fait=" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    r = client.get(r.headers["location"])
    verifie("confirmation affichée", "Demande transmise" in r.text, "")
    verifie("mot de passe inchangé tant que non approuvé",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "AncienSecretA"), "")
    verifie("une seule demande en attente", len(demandes()) == 1, str(len(demandes())))
    premier = demandes()[0]

    r = client.post("/client/reinit", data={"wifi": "WIFI_A"})
    verifie("deuxième demande : pas de doublon", len(demandes()) == 1, str(len(demandes())))
    verifie("message « déjà en attente »",
            "déjà en attente" in parse_qs(urlparse(r.headers.get("location", "")).query)
            .get("fait", [""])[0], r.headers.get("location", ""))

    print("== seul un administrateur approuve ==")
    r = anon.get("/comptes")
    verifie("page /comptes fermée sans session", r.status_code == 302
            and r.headers.get("location") == "/", str(r.status_code))
    r = anon.post("/comptes", data={"action": "approuver_reinit", "id": premier["id"]})
    verifie("approbation refusée sans session", r.status_code == 302
            and r.headers.get("location") == "/", r.headers.get("location", ""))
    verifie("aucun jeton créé sans session",
            bool(demandes("en_attente")) and not demandes("approuvee"), "")
    r = anon.get("/client/reinit?wifi=WIFI_INCONNU")
    verifie("Wi-Fi inconnu : 404", r.status_code == 404, str(r.status_code))

    r = client.get("/comptes", cookies=admin)
    verifie("demande visible pour l'administrateur", r.status_code == 200
            and "Réinitialisations demandées" in r.text and "Approuver" in r.text, "")
    verifie("identité du client dans la demande", "CISSE" in r.text and "WIFI_A" in r.text, "")

    r = client.post("/comptes", cookies=admin,
                    data={"action": "approuver_reinit", "id": premier["id"]})
    verifie("approbation acceptée", r.status_code == 200, str(r.status_code))
    trouve = re.search(r"/client/reinit/([A-Za-z0-9_-]{20,})", r.text)
    verifie("lien de réinitialisation affiché", bool(trouve), r.text[:200])
    if not trouve:
        print("  (impossible de continuer sans jeton)")
        sys.exit(1)
    jeton = trouve.group(1)
    lien = f"/client/reinit/{jeton}"
    verifie("lien absolu vers la plateforme", f"http://127.0.0.1" in r.text, "")
    verifie("le jeton n'est pas stocké en clair", jeton.encode() not in DB.read_bytes(), "")
    verifie("empreinte SHA-256 en base",
            bool(core.jeton_reinit_valide(DB, jeton)), "")

    print("== le lien : 15 minutes, usage unique, un seul Wi-Fi ==")
    r = client.get(lien)
    verifie("formulaire de nouveau mot de passe", r.status_code == 200
            and "Choisir un nouveau mot de passe" in r.text, str(r.status_code))
    r = client.post(lien, data={"mdp": "court", "mdp2": "court"})
    verifie("mot de passe trop court refusé", r.status_code == 400
            and "8 caractères minimum" in r.text, str(r.status_code))
    verifie("jeton non consommé par un refus", bool(core.jeton_reinit_valide(DB, jeton)), "")
    r = client.post(lien, data={"mdp": "NouveauSecretA", "mdp2": "NouveauSecretB"})
    verifie("confirmation différente refusée", r.status_code == 400
            and "ne correspondent pas" in r.text, str(r.status_code))
    r = client.post(lien, data={"mdp": "NouveauSecretA", "mdp2": "NouveauSecretA"})
    verifie("nouveau mot de passe accepté", r.status_code == 302
            and "/client/login?wifi=WIFI_A" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    verifie("ancien mot de passe immédiatement refusé",
            not core.verifier_mot_de_passe_client(DB, "WIFI_A", "AncienSecretA"), "")
    verifie("nouveau mot de passe valable",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "NouveauSecretA"), "")
    verifie("l'autre client n'a pas bougé",
            core.verifier_mot_de_passe_client(DB, "WIFI_B", "AncienSecretB"), "")
    verifie("demande marquée utilisée", demandes("utilisee") != [], "")
    r = client.get(lien)
    verifie("lien déjà servi : 410", r.status_code == 410, str(r.status_code))
    r = client.post(lien, data={"mdp": "AutreSecret2026", "mdp2": "AutreSecret2026"})
    verifie("réutilisation refusée : 410", r.status_code == 410, str(r.status_code))
    verifie("mot de passe non écrasé par la réutilisation",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "NouveauSecretA"), "")
    r = client.get(f"/client/reinit/{'A' * 43}")
    verifie("jeton inventé : 410", r.status_code == 410, str(r.status_code))

    print("== expiration ==")
    client.post("/client/reinit", data={"wifi": "WIFI_A"})
    demande = demandes()[0]
    ok, _, infos = core.approuver_demande_reinit(DB, demande["id"], par="test")
    verifie("approbation directe acceptée", ok and infos is not None, str(ok))
    if not infos:
        sys.exit(1)
    verifie("jeton valable avant expiration",
            core.jeton_reinit_valide(DB, infos["jeton"]) is not None, "")
    conn = sqlite3.connect(str(DB))
    with conn:
        conn.execute("UPDATE demandes_reinit SET expire_ts = ? WHERE jeton_hash = ?",
                     (int(time.time()) - 1, core._empreinte_jeton(infos["jeton"])))
    conn.close()
    r = client.get(f"/client/reinit/{infos['jeton']}")
    verifie("lien expiré refusé : 410", r.status_code == 410, str(r.status_code))

    print("== refus et fréquence ==")
    client.post("/client/reinit", data={"wifi": "WIFI_A"})
    demande = demandes()[0]
    r = client.get("/comptes", cookies=admin)
    verifie("bouton Refuser proposé", "Refuser" in r.text, "")
    r = client.post("/comptes", cookies=admin,
                    data={"action": "refuser_reinit", "id": demande["id"]})
    verifie("refus enregistré", r.status_code == 302
            and "fait=refusee" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    verifie("plus aucune demande en attente", demandes() == [], str(demandes()))
    conn = sqlite3.connect(str(DB))
    refusee = conn.execute("SELECT statut, jeton_hash FROM demandes_reinit WHERE id = ?",
                           (demande["id"],)).fetchone()
    conn.close()
    verifie("refus sans jeton", refusee == ("refusee", ""), str(refusee))
    r = client.post("/comptes", cookies=admin,
                    data={"action": "approuver_reinit", "id": demande["id"]})
    verifie("approuver une demande refusée : refusé", r.status_code == 302, str(r.status_code))

    # 3 demandes par heure et par Wi-Fi ont déjà été créées (#1 utilisée, #2 expirée,
    # #3 refusée) : la suivante doit être refusée.
    r = client.post("/client/reinit", data={"wifi": "WIFI_A"})
    verifie("4e demande dans l'heure refusée",
            "Trop de demandes" in param(r, "err"), r.headers.get("location", ""))
    verifie("aucune 4e demande créée",
            core.demandes_reinit(DB, "en_attente", 50) == [], "")

    print("== limite par adresse IP ==")
    core.MAX_DEMANDES_IP_HEURE = 1
    r = client.post("/client/reinit", data={"wifi": "WIFI_B"})
    verifie("demande bloquée par l'IP", "depuis cette adresse" in param(r, "err"),
            r.headers.get("location", ""))
    core.MAX_DEMANDES_IP_HEURE = 50

    print("== demande possible même après blocage de l'IP ==")
    portail.LIMITEUR = portail.Limiteur()
    for essai in range(5):
        r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "entrer",
                                               "mdp": f"Faux{essai}"})
    verifie("5e échec : adresse bloquée", r.status_code == 429, str(r.status_code))
    r = client.get("/client/login?wifi=WIFI_B")
    verifie("page de connexion bloquée", r.status_code == 429, str(r.status_code))
    r = client.get("/client/reinit?wifi=WIFI_B")
    verifie("réinitialisation joignable malgré le blocage", r.status_code == 200,
            str(r.status_code))
    r = client.post("/client/reinit", data={"wifi": "WIFI_B"})
    verifie("demande acceptée malgré le blocage", "fait=" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    portail.LIMITEUR = portail.Limiteur()

    print("== une réinitialisation coupe la session déjà ouverte ==")
    # le 5e échec a bloqué l'IP ET le compte : on simule les 15 minutes écoulées
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE tentatives_client SET bloque_jusqua = ? WHERE nom_wifi = 'WIFI_B'",
                     (int(core.time.time()) - 1,))
    conn.close()
    # le 5e échec a bloqué l'IP : on repart d'un limiteur neuf pour se connecter
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "entrer",
                                           "mdp": "AncienSecretB"})
    verifie("connexion avec l'ancien mot de passe", r.status_code == 302
            and "/mon-espace" in r.headers.get("location", ""), str(r.status_code))
    ancienne_session = re.search(r"sesscli=([^;]+)", r.headers.get("set-cookie", ""))
    verifie("cookie de session émis", bool(ancienne_session), r.headers.get("set-cookie", ""))
    cookie = {"sesscli": ancienne_session.group(1)} if ancienne_session else {}
    r = client.get("/mon-espace", cookies=cookie)
    verifie("session valable avant la réinitialisation", r.status_code == 200,
            str(r.status_code))
    # la demande pour WIFI_B créée juste avant (malgré le blocage) est approuvée ici
    en_attente = core.demandes_reinit(DB)
    verifie("demande WIFI_B en attente", len(en_attente) == 1, str(en_attente))
    r = client.post("/comptes", cookies=admin,
                    data={"action": "approuver_reinit", "id": en_attente[0]["id"]})
    jeton_b = re.search(r"/client/reinit/([A-Za-z0-9_-]{20,})", r.text)
    verifie("lien créé pour WIFI_B", bool(jeton_b), r.text[:150])
    if jeton_b:
        r = client.post("/client/reinit/" + jeton_b.group(1),
                        data={"mdp": "NouveauSecretB26", "mdp2": "NouveauSecretB26"})
        verifie("nouveau mot de passe enregistré", r.status_code == 302, str(r.status_code))
    verifie("ancien mot de passe refusé",
            not core.verifier_mot_de_passe_client(DB, "WIFI_B", "AncienSecretB"), "")
    r = client.get("/mon-espace", cookies=cookie)
    verifie("ancienne session coupée par la réinitialisation", r.status_code == 302
            and r.headers.get("location", "").startswith("/client/login"),
            f"{r.status_code} {r.headers.get('location', '')}")
    r = client.get("/s/" + core.services(DB)[0]["code"], cookies=cookie)
    verifie("ancienne session sans effet sur le lien client", r.status_code == 302,
            str(r.status_code))
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "entrer",
                                           "mdp": "NouveauSecretB26"})
    nouvelle = re.search(r"sesscli=([^;]+)", r.headers.get("set-cookie", ""))
    verifie("connexion avec le nouveau mot de passe", r.status_code == 302
            and bool(nouvelle), str(r.status_code))
    if nouvelle:
        r = client.get("/mon-espace", cookies={"sesscli": nouvelle.group(1)})
        verifie("nouvelle session valable", r.status_code == 200, str(r.status_code))

    print("== pas de HTML réfléchi ==")
    r = client.get("/client/login?wifi=WIFI_A&err=%3Cscript%3Ealert(1)%3C/script%3E")
    verifie("paramètre err échappé", "&lt;script&gt;" in r.text
            and "<script>alert(1)</script>" not in r.text, "")
    r = client.get("/client/reinit?wifi=WIFI_A&err=%3Cimg%20src%3Dx%3E")
    verifie("paramètre err échappé (demande)", "&lt;img" in r.text
            and "<img src=x>" not in r.text, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
