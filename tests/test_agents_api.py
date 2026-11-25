"""API des agents : chaque agent recoit SON perimetre, SES droits, SES champs.

Le contrat teste ici :
  - un jeton porte un perimetre (tous / WIFI:<NOM> / ZONE:<ZONE>) et des droits explicites ;
  - un agent ne voit jamais les vendeurs, ventes ou zones d'un autre client ;
  - aucune fiche rendue par /api ne contient un mot de passe ou un code d'acces ;
  - `reinitialiser` doit etre accorde nommement, et reste borne au perimetre : il rend un
    lien a usage unique, jamais un mot de passe en clair, et n'ouvre aucune session ;
  - perimetre vide, jeton expire ou revoque : acces ferme.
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

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_agents_api.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def jeton(nom: str, portee: str = "", droits: str = "") -> str:
    ok, msg, valeur = core.creer_jeton_api(DB, nom, 5, par="test", portee=portee, droits=droits)
    assert ok, msg
    return valeur


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", telephone="0707070707", zone="Soubre", prenom="alain",
                       nom_wifi="WIFI_A", tablette="TAB-A", mot_de_passe="HotspotA2026")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur",
                             telephone="0700000001")
    core.creer_vendeur(DB, "yao", telephone="0101010101", zone="Cocody", prenom="paul",
                       nom_wifi="WIFI_B", tablette="TAB-B")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur",
                             telephone="0100000002")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "SecretA2026", par="test")
    core.definir_mot_de_passe_client(DB, "WIFI_B", "SecretB2026", par="test")
    core.attribuer_lot(DB, "KOUASSI", 500, 5)
    core.creer_tickets(DB, "KOUASSI", 500, 2)
    core.verser(DB, "KOUASSI", 500)
    core.MAX_DEMANDES_IP_HEURE = 50

    portail.DB_CLIENT = DB
    portail.API_TOKEN = ""          # seuls les jetons nommes comptent ici
    portail.LIMITEUR = portail.Limiteur()
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    j_a = jeton("agent_a", "WIFI:WIFI_A", "etat,vendeurs,historique,rang,zones")
    j_zone = jeton("agent_cocody", "ZONE:COCODY", "vendeurs,zones")
    j_reset = jeton("agent_reset", "WIFI:WIFI_A", "reinitialiser")
    j_global = jeton("agent_global", "", "etat,vendeurs,historique,rang,zones,approbations")
    j_legacy = jeton("ancien")                       # aucun droit : lecture seule
    j_vide = jeton("agent_vide", "WIFI:INCONNU", "vendeurs")
    j_absent = jeton("agent_absent", "WIFI:WIFI_B", "reinitialiser")
    j_global_reset = jeton("agent_global_reset", "", "reinitialiser")

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=10)

    def api(chemin: str, jeton_api: str = "", **options):
        entetes = {"X-Api-Token": jeton_api} if jeton_api else {}
        return client.request(options.pop("methode", "GET"), chemin, headers=entetes, **options)

    print("== sans jeton, rien ==")
    verifie("sans jeton : 401", api("/api/vendeurs").status_code == 401, "")
    verifie("jeton inconnu : 401", api("/api/vendeurs", "faux-jeton").status_code == 401, "")

    print("== perimetre WIFI: un seul client ==")
    r = api("/api/vendeurs", j_a)
    corps = r.json()
    noms = [v["nom"] for v in corps["vendeurs"]]
    verifie("200 et perimetre annonce", r.status_code == 200
            and corps["perimetre"] == "WIFI:WIFI_A", str(r.status_code))
    verifie("ses vendeurs seulement", noms == ["KOUASSI"], str(noms))
    verifie("aucun vendeur d'un autre client", "YAO" not in r.text and "WIFI_B" not in r.text, "")
    verifie("aucun mot de passe ni code d'acces", "mot_de_passe" not in r.text
            and "code_acces" not in r.text and "HotspotA2026" not in r.text, r.text[:150])
    verifie("champs utiles conserves", "telephone" in r.text and "total_pris" in r.text, "")

    r = api("/api/etat", j_a)
    verifie("etat borne au perimetre", r.status_code == 200 and r.json()["clients"] == 1
            and all(v["wifi"] == "WIFI_A" for v in r.json()["vendeurs"]),
            r.text[:150])

    r = api("/api/historique", j_a)
    verifie("historique : son vendeur", r.status_code == 200
            and [v["vendeur"] for v in r.json()["vendeurs"]] == ["KOUASSI"], r.text[:150])
    verifie("historique : totaux reels", r.json()["vendeurs"][0]["vendu"] == 1000.0,
            str(r.json()["vendeurs"][0]))

    r = api("/api/rang", j_a)
    classement = r.json()["classement_clients"]
    verifie("rang : un seul client", r.status_code == 200 and len(classement) == 1
            and classement[0]["client_wifi"] == "WIFI_A", r.text[:150])
    verifie("rang : vendeur classe", [v["vendeur"] for v in r.json()["classement_vendeurs"]]
            == ["KOUASSI"], r.text[:150])

    r = api("/api/zones", j_a)
    verifie("zones : seulement sa zone", r.status_code == 200
            and list(r.json()["zones"]) == ["SOUBRE"], r.text[:150])

    print("== perimetre ZONE et global ==")
    r = api("/api/vendeurs", j_zone)
    verifie("zone COCODY : ses vendeurs", [v["nom"] for v in r.json()["vendeurs"]] == ["YAO"], "")
    verifie("zone COCODY : aucune fuite de SOUBRE", "KOUASSI" not in r.text, "")
    r = api("/api/vendeurs", j_global)
    verifie("jeton global : les deux clients", len(r.json()["vendeurs"]) == 2, r.text[:120])

    print("== droits explicites ==")
    verifie("lecture seule : reinitialiser refuse", api("/api/reinitialiser", j_legacy,
            methode="POST", json={"client": "WIFI_A"}).status_code == 403, "")
    verifie("droit absent : historique refuse", api("/api/historique", j_reset).status_code == 403, "")
    verifie("approbations hors perimetre refusee",
            api("/api/approbations", j_a).status_code == 403, "")
    verifie("approbations globales acceptees",
            api("/api/approbations", j_global).status_code == 200, "")

    print("== jeton du .env : lecture seule, jamais d'ecriture ==")
    portail.API_TOKEN = "master-api-test"
    verifie("env : lecture acceptee", api("/api/vendeurs", "master-api-test").status_code == 200, "")
    verifie("env : reinitialisation refusee", api(
        "/api/reinitialiser", "master-api-test", methode="POST",
        json={"client": "WIFI_A"}).status_code == 403, "")
    portail.API_TOKEN = ""

    print("== perimetre vide : ferme, jamais ouvert ==")
    r = api("/api/vendeurs", j_vide)
    verifie("portee inconnue : liste vide", r.status_code == 200 and r.json()["vendeurs"] == [],
            r.text[:120])
    verifie("portee inconnue : reset refuse", api("/api/reinitialiser", j_vide, methode="POST",
            json={"client": "WIFI_A"}).status_code == 403, "")

    print("== agent de reinitialisation : approbation humaine obligatoire ==")
    verifie("GET refuse sur la route d'ecriture",
            api("/api/reinitialiser", j_reset).status_code == 405, "")
    r = api("/api/reinitialiser", j_reset, methode="POST", json={"client": "WIFI_A"})
    verifie("sans approbation : 428 (jeton seul insuffisant)", r.status_code == 428,
            str(r.status_code))
    en_attente = core.creer_approbation(DB, "REINITIALISER_CLIENT", "WIFI_A", "test", "chat:99")
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": en_attente})
    verifie("approbation non validee : 409", r.status_code == 409, r.text[:120])
    core.decider_approbation(DB, en_attente, False, 4242)
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": en_attente})
    verifie("approbation refusee : 409", r.status_code == 409, r.text[:120])
    autre_type = core.creer_approbation(DB, "SUPPRIMER_VENDEUR", "WIFI_A", "test")
    core.decider_approbation(DB, autre_type, True, 4242)
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": autre_type})
    verifie("approbation d'un autre type : 409", r.status_code == 409, r.text[:120])
    app_b = core.creer_approbation(DB, "REINITIALISER_CLIENT", "WIFI_B", "test")
    core.decider_approbation(DB, app_b, True, 4242)
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": app_b})
    verifie("approbation d'un autre client : 409", r.status_code == 409, r.text[:120])
    r = api("/api/reinitialiser", j_absent, methode="POST",
            json={"client": "WIFI_A", "approbation": app_b})
    verifie("client hors perimetre : 403", r.status_code == 403, str(r.status_code))
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_B", "approbation": app_b})
    verifie("cible hors perimetre : 403", r.status_code == 403, str(r.status_code))

    app_a = core.creer_approbation(DB, "REINITIALISER_CLIENT", "WIFI_A", "test")
    core.decider_approbation(DB, app_a, True, 4242)
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": app_a})
    verifie("reset accepte apres validation humaine", r.status_code == 200, r.text[:150])
    infos = r.json()
    verifie("lien rendu, pas de mot de passe", infos.get("lien", "").startswith(base + "/client/reinit/")
            and "mot_de_passe" not in infos, str(infos)[:200])
    verifie("ancien mot de passe encore valable tant que le lien n'est pas utilise",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")
    r = api("/api/reinitialiser", j_reset, methode="POST",
            json={"client": "WIFI_A", "approbation": app_a})
    verifie("approbation rejouee : 409", r.status_code == 409, r.text[:120])
    chemin = infos["lien"][len(base):]
    r = client.get(chemin)
    verifie("lien ouvrable sans session", r.status_code == 200
            and "Choisir un nouveau mot de passe" in r.text, str(r.status_code))
    r = client.post(chemin, data={"mdp": "NouveauA2026", "mdp2": "NouveauA2026"})
    verifie("nouveau mot de passe enregistre", r.status_code == 302, str(r.status_code))
    verifie("ancien mot de passe refuse",
            not core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")
    verifie("nouveau mot de passe valable",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "NouveauA2026"), "")
    verifie("lien a usage unique", client.get(chemin).status_code == 410, "")

    # sans champ client : le perimetre ne contient qu'un client, il est utilise
    app_a2 = core.creer_approbation(DB, "REINITIALISER_CLIENT", "WIFI_A", "test")
    core.decider_approbation(DB, app_a2, True, 4242)
    r = api("/api/reinitialiser", j_reset, methode="POST", json={"approbation": app_a2})
    verifie("client deduit du perimetre", r.status_code == 200 and r.json()["client"] == "WIFI_A",
            r.text[:150])
    app_x = core.creer_approbation(DB, "REINITIALISER_CLIENT", "WIFI_B", "test")
    core.decider_approbation(DB, app_x, True, 4242)
    r = api("/api/reinitialiser", j_global_reset, methode="POST", json={"approbation": app_x})
    verifie("global sans client : 400 (ambigu)", r.status_code == 400, str(r.status_code))

    print("== expiration et revocation ==")
    core.revoquer_jeton_api(DB, "agent_a")
    verifie("jeton revoque : 401", api("/api/vendeurs", j_a).status_code == 401, "")
    ok, msg, j_expire = core.creer_jeton_api(DB, "agent_expire", 1, par="test",
                                             droits="vendeurs")
    assert ok, msg
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE jetons_api SET expire_ts = ? WHERE nom = 'AGENT_EXPIRE'",
                     (int(core.time.time()) - 1,))
    conn.close()
    verifie("jeton expire : 401", api("/api/vendeurs", j_expire).status_code == 401, "")

    print("== parametres refuses a la creation ==")
    ok, msg, _ = core.creer_jeton_api(DB, "mauvais_droit", 1, droits="tout")
    verifie("droit inconnu refuse", not ok and "inconnu" in msg, msg)
    ok, msg, _ = core.creer_jeton_api(DB, "mauvaise_portee", 1, portee="PAYS:CI")
    verifie("perimetre inconnu refuse", not ok, msg)

    print("== une session admin garde l'acces complet ==")
    r = client.get("/api/vendeurs", cookies={"sess": portail.jeton()})
    verifie("session admin : deux clients", r.status_code == 200
            and len(r.json()["vendeurs"]) == 2, str(r.status_code))

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
