"""Plateforme du client : création du mot de passe (deux choix), connexion, cloisonnement.

Ce que le client doit obtenir : son lien mène à SA plateforme (jamais celle de
l'administrateur), il choisit entre le mot de passe de son Wi-Fi et un nouveau, un mauvais
mot de passe est refusé, et une fois entré il ne voit que ses données. L'administrateur,
lui, lit tous les mots de passe groupés par zone pour les redonner.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_compte_client.db"
MOT_DE_PASSE_ADMIN = "AdminCompte@Test2026"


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
    # client A (Soubré) avec un vendeur qui a deja un mot de passe hotspot
    core.creer_vendeur(DB, "kouassi", telephone="0707070707", zone="Soubre", prenom="alain",
                       nom_wifi="WIFI_A", tablette="TAB-A", mot_de_passe="HotspotA2026")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur")
    # client B (Cocody) sans mot de passe hotspot
    core.creer_vendeur(DB, "yao", telephone="0101010101", zone="Cocody", prenom="paul",
                       nom_wifi="WIFI_B")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE_ADMIN)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=10)
    # httpx garde les cookies d'une reponse : un client separe pour les visites anonymes
    anon = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                        follow_redirects=False, timeout=10)
    admin = {"sess": portail.jeton()}

    print("== premiere visite : deux choix de mot de passe ==")
    r = client.get("/client/login?wifi=WIFI_A")
    page = r.text
    verifie("page de creation servie", r.status_code == 200 and "Créer votre mot de passe" in page,
            str(r.status_code))
    verifie("choix 1 : garder le mot de passe du Wi-Fi",
            'value="wifi"' in page and "mot de passe de mon Wi-Fi" in page, "")
    verifie("choix 1 coche par defaut (il en existe un)", 'value="wifi" checked' in page, "")
    verifie("aperçu masque du mot de passe Wi-Fi", "Ho••••" in page, page[:200])
    verifie("choix 2 : créer un nouveau mot de passe",
            'value="nouveau"' in page and "Créer un nouveau mot de passe" in page, "")
    r = client.get("/client/login?wifi=WIFI_B")
    verifie("aperçu du mot de passe Wi-Fi masque", "••" in r.text and "WIFI_B" in r.text, "")
    # aucun vendeur avec mot de passe pour ce Wi-Fi : le premier choix est desactive
    page_vide = portail.page_client_login(
        {"nom_wifi": "WIFI_SANS", "civilite": "", "nom_client": "", "prenom_client": ""},
        creation=True).decode()
    verifie("sans mot de passe Wi-Fi : choix 1 desactive",
            'value="wifi" disabled' in page_vide and "aucun mot de passe Wi-Fi" in page_vide, "")

    print("== creation avec le mot de passe du Wi-Fi ==")
    r = client.post("/client/login", data={"wifi": "WIFI_A", "action": "creer", "source": "wifi"})
    verifie("creation acceptee", r.status_code == 302 and "/mon-espace" in r.headers.get("location", ""),
            str(r.status_code))
    verifie("le mot de passe enregistre est celui du Wi-Fi",
            core.mot_de_passe_client(DB, "WIFI_A") == "HotspotA2026",
            core.mot_de_passe_client(DB, "WIFI_A"))
    cookie_a = r.headers.get("set-cookie", "")
    verifie("session client posee (sesscli)", "sesscli=" in cookie_a, cookie_a[:60])

    print("== creation d'un nouveau mot de passe ==")
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "creer", "source": "nouveau",
                                           "mdp": "MonSecret2026", "mdp2": "MonSecret2027"})
    verifie("confirmation differente refusee",
            r.status_code == 302 and "correspondent pas" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "creer", "source": "nouveau",
                                           "mdp": "court", "mdp2": "court"})
    verifie("mot de passe trop court refuse", r.status_code == 302
            and "court" in r.headers.get("location", "") and "mon-espace" not in
            r.headers.get("location", ""), r.headers.get("location", ""))
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "creer", "source": "nouveau",
                                           "mdp": "MonSecret2026", "mdp2": "MonSecret2026"})
    verifie("nouveau mot de passe cree", r.status_code == 302
            and "/mon-espace" in r.headers.get("location", ""), r.headers.get("location", ""))
    verifie("mot de passe stocke de facon lisible par l'admin",
            core.mot_de_passe_client(DB, "WIFI_B") == "MonSecret2026", "")

    print("== connexion : bon et mauvais mot de passe ==")
    portail.LIMITEUR = portail.Limiteur()
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "entrer",
                                           "mdp": "MauvaisMotDePasse"})
    verifie("mauvais mot de passe : refus nomme",
            r.status_code == 302 and "incorrect" in r.headers.get("location", "").lower(),
            r.headers.get("location", ""))
    verifie("mauvais mot de passe : aucune session posee", "sesscli=" not in r.headers.get("set-cookie", ""), "")
    r = client.post("/client/login", data={"wifi": "WIFI_B", "action": "entrer",
                                           "mdp": "MonSecret2026"})
    verifie("bon mot de passe : connexion", r.status_code == 302
            and "/mon-espace" in r.headers.get("location", ""), str(r.status_code))
    jeton_b = portail.jeton_client("WIFI_B")

    print("== la plateforme du client ne montre que SES donnees ==")
    r = client.get("/mon-espace", cookies={"sesscli": jeton_b})
    vue = r.text
    verifie("espace client servi", r.status_code == 200 and "Ma plateforme" in vue, str(r.status_code))
    verifie("ses vendeurs sont la", "YAO" in vue, "")
    verifie("son Wi-Fi est la", "WIFI_B" in vue, "")
    verifie("le vendeur d'un autre client est absent", "KOUASSI" not in vue, "")
    verifie("l'autre Wi-Fi est absent", "WIFI_A" not in vue, "")
    verifie("aucun lien vers l'administration",
            'href="/dashboard"' not in vue and 'href="/comptes"' not in vue, "")
    r = client.get("/dashboard", cookies={"sesscli": jeton_b})
    verifie("la session client n'ouvre pas le tableau de bord admin",
            r.status_code == 302 and r.headers.get("location") == "/", str(r.status_code))
    r = client.get("/comptes", cookies={"sesscli": jeton_b})
    verifie("la session client n'ouvre pas les mots de passe", r.status_code == 302, str(r.status_code))
    r = anon.get("/mon-espace")
    verifie("sans session : renvoi vers la connexion client",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""),
            r.headers.get("location", ""))

    print("== deconnexion ==")
    r = client.get("/client/logout")
    verifie("deconnexion : redirection vers la connexion",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""), "")
    verifie("deconnexion : cookie efface", "Max-Age=0" in r.headers.get("set-cookie", ""),
            r.headers.get("set-cookie", ""))

    print("== administrateur : tous les mots de passe, par zone ==")
    r = anon.get("/comptes")
    verifie("sans session admin : refuse", r.status_code == 302, str(r.status_code))
    r = client.get("/comptes", cookies=admin)
    vue = r.text
    verifie("page servie a l'administrateur", r.status_code == 200 and "Mots de passe des clients" in vue,
            str(r.status_code))
    verifie("mot de passe du client A affiche", "HotspotA2026" in vue, "")
    verifie("mot de passe du client B affiche", "MonSecret2026" in vue, "")
    verifie("regroupement par zone : SOUBRE", "SOUBRE" in vue, "")
    verifie("regroupement par zone : COCODY", "COCODY" in vue, "")
    r = client.get("/comptes?zone=SOUBRE", cookies=admin)
    verifie("filtre par zone applique",
            "HotspotA2026" in r.text and "MonSecret2026" not in r.text, "")

    print("== le lien /s/<code> exige le mot de passe du client ==")
    service_a = next(s for s in core.services(DB) if s["wifi"] == "WIFI_A")
    service_b = next(s for s in core.services(DB) if s["wifi"] == "WIFI_B")
    r = anon.get(f"/s/{service_a['code']}")
    verifie("lien sans session : renvoi vers la connexion",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    verifie("la page demandee est conservee pour le retour",
            "suite=" in r.headers.get("location", "")
            or "%2Fs%2F" in r.headers.get("location", ""), r.headers.get("location", ""))
    r = anon.get(f"/s/{service_a['code']}/vendeurs")
    verifie("annuaire des vendeurs aussi protege", r.status_code == 302, str(r.status_code))
    r = anon.get(f"/s/{service_a['code']}/pdf")
    verifie("pdf aussi protege", r.status_code == 302, str(r.status_code))
    jeton_a = portail.jeton_client("WIFI_A")
    r = anon.get(f"/s/{service_a['code']}", cookies={"sesscli": jeton_a})
    verifie("avec SA session : page servie", r.status_code == 200, str(r.status_code))
    r = anon.get(f"/s/{service_b['code']}", cookies={"sesscli": jeton_a})
    verifie("la session d'un client n'ouvre pas le lien d'un autre", r.status_code == 302,
            str(r.status_code))
    r = anon.get(f"/s/{service_a['code']}", cookies=admin)
    verifie("un jeton administrateur n'ouvre pas le lien client", r.status_code == 302,
            str(r.status_code))
    # retour : apres creation, le client revient sur la page demandee, pas sur /mon-espace
    core.supprimer_mot_de_passe_client(DB, "WIFI_A")
    r = anon.post("/client/login", data={"wifi": "WIFI_A", "action": "creer", "source": "wifi",
                                         "suite": f"/s/{service_a['code']}"})
    verifie("apres creation, retour sur le lien demande",
            r.status_code == 302 and r.headers.get("location") == f"/s/{service_a['code']}",
            r.headers.get("location", ""))
    r = anon.post("/client/login", data={"wifi": "WIFI_A", "action": "entrer",
                                         "mdp": "HotspotA2026", "suite": "/dashboard"})
    verifie("suite hors /s/ refusee (pas de redirection ouverte)",
            r.status_code == 302 and r.headers.get("location") == "/mon-espace",
            r.headers.get("location", ""))

    print("== restaurer : un nouveau mot de passe genere par l'admin ==")
    r = client.post("/comptes", cookies=admin, data={"action": "regenerer", "wifi": "WIFI_B"})
    verifie("regeneration acceptee", r.status_code == 302 and "regenere" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    nouveau = core.mot_de_passe_client(DB, "WIFI_B")
    verifie("le mot de passe a change", nouveau and nouveau != "MonSecret2026", nouveau)
    verifie("l'ancien mot de passe ne passe plus",
            not core.verifier_mot_de_passe_client(DB, "WIFI_B", "MonSecret2026"), "")
    verifie("le nouveau mot de passe passe",
            core.verifier_mot_de_passe_client(DB, "WIFI_B", nouveau), "")
    r = client.get("/comptes", cookies=admin)
    verifie("le nouveau est visible dans la plateforme de l'administrateur", nouveau in r.text, "")
    r = client.post("/comptes", cookies=admin, data={"action": "retirer", "wifi": "WIFI_B"})
    verifie("retrait du mot de passe", r.status_code == 302
            and not core.a_un_mot_de_passe_client(DB, "WIFI_B"), str(r.status_code))

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
