"""Routeur MikroTik PAR CLIENT : stockage chiffre, page admin, premier choix a la creation.

Un client peut avoir son propre routeur (hôte, compte API, mot de passe). Le mot de passe
sert au premier choix de la plateforme client (« garder le mot de passe de mon routeur ») et
reste lisible par l'administrateur, groupé par zone, pour le redonner.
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
DB = RACINE / "test_routeur_client.db"
MOT_DE_PASSE_ADMIN = "Routeur@Test2026"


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
    core.creer_vendeur(DB, "kouassi", "0707", "Soubre", "alain", nom_wifi="WIFI_A",
                       tablette="TAB-A", mot_de_passe="HotspotA2026")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur")
    core.creer_vendeur(DB, "yao", "0101", "Cocody", "paul", nom_wifi="WIFI_B")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE_ADMIN)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    print("== stockage : chiffre en base, lisible par le code ==")
    ok, msg = core.definir_routeur_client(DB, "WIFI_A", "192.168.88.1", "api", "RouteurSecret2026")
    verifie("routeur enregistre", ok, msg)
    verifie("hote et compte relus",
            core.routeur_client(DB, "WIFI_A")["hote"] == "192.168.88.1"
            and core.routeur_client(DB, "WIFI_A")["utilisateur"] == "API",
            str(core.routeur_client(DB, "WIFI_A")))
    verifie("mot de passe relu en clair", core.mot_de_passe_mikrotik(DB, "WIFI_A")
            == "RouteurSecret2026", core.mot_de_passe_mikrotik(DB, "WIFI_A"))
    fiche = core.client_wifi(DB, "WIFI_A") or {}
    verifie("en base : chiffre, jamais en clair",
            fiche.get("mikrotik_mdp", "").startswith("v1.")
            and "RouteurSecret2026" not in fiche.get("mikrotik_mdp", ""),
            fiche.get("mikrotik_mdp", "")[:20])
    ok, msg = core.definir_routeur_client(DB, "WIFI_A", "192.168.88.2", "api", "")
    verifie("mot de passe vide : l'ancien est conserve",
            ok and core.mot_de_passe_mikrotik(DB, "WIFI_A") == "RouteurSecret2026"
            and core.routeur_client(DB, "WIFI_A")["hote"] == "192.168.88.2", msg)
    ok, msg = core.definir_routeur_client(DB, "INCONNU", "10.0.0.1")
    verifie("client inconnu refuse", not ok, msg)

    portail.DB_CLIENT = DB
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=10)
    admin = {"sess": portail.jeton()}

    print("== premier choix : le mot de passe du routeur ==")
    r = client.get("/client/login?wifi=WIFI_A")
    page = r.text
    verifie("page de creation servie", r.status_code == 200 and "Créer votre mot de passe" in page,
            str(r.status_code))
    verifie("option routeur proposee et cochee",
            'value="routeur" checked' in page and "routeur MikroTik" in page, "")
    verifie("aperçu masque du mot de passe routeur", "Ro••••" in page, "")
    verifie("option Wi-Fi encore proposee (non cochee)",
            'value="wifi"' in page and 'value="wifi" checked' not in page, "")
    verifie("option nouveau toujours proposee", 'value="nouveau"' in page, "")
    r = client.post("/client/login", data={"wifi": "WIFI_A", "action": "creer",
                                           "source": "routeur"})
    verifie("creation acceptee avec le mot de passe du routeur",
            r.status_code == 302 and "mon-espace" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    verifie("le mot de passe client est celui du routeur",
            core.mot_de_passe_client(DB, "WIFI_A") == "RouteurSecret2026",
            core.mot_de_passe_client(DB, "WIFI_A"))
    r = client.get("/client/login?wifi=WIFI_B")
    verifie("sans routeur ni choix : aucun mot de passe a reprendre",
            'value="routeur"' not in r.text, "")

    print("== connexion avec ce mot de passe ==")
    portail.LIMITEUR = portail.Limiteur()
    r = client.post("/client/login", data={"wifi": "WIFI_A", "action": "entrer",
                                           "mdp": "RouteurSecret2026"})
    verifie("bon mot de passe : connexion", r.status_code == 302
            and "/mon-espace" in r.headers.get("location", ""), r.headers.get("location", ""))

    print("== page administrateur, par zone ==")
    r = client.get("/comptes/routeurs")
    verifie("sans session admin : refuse", r.status_code == 302, str(r.status_code))
    r = client.get("/comptes/routeurs", cookies=admin)
    vue = r.text
    verifie("page servie", r.status_code == 200 and "Routeurs des clients" in vue,
            str(r.status_code))
    verifie("regroupement par zone SOUBRE", "SOUBRE" in vue, "")
    verifie("regroupement par zone COCODY", "COCODY" in vue, "")
    verifie("hote affiche", "192.168.88.2" in vue, "")
    verifie("mot de passe affiche", "RouteurSecret2026" in vue, "")
    verifie("client sans routeur : ligne quand meme presente", "WIFI_B" in vue, "")
    r = client.get("/comptes/routeurs?zone=COCODY", cookies=admin)
    verifie("filtre par zone", "WIFI_B" in r.text and "192.168.88.2" not in r.text, "")
    r = client.get("/comptes", cookies=admin)
    verifie("lien depuis la page des mots de passe", 'href="/comptes/routeurs"' in r.text, "")

    print("== enregistrer et retirer depuis la page ==")
    r = client.post("/comptes/routeurs", cookies=admin,
                    data={"action": "enregistrer", "wifi": "WIFI_B", "hote": "10.10.5.1",
                          "utilisateur": "admin", "mot_de_passe": "RouteurB2026"})
    verifie("enregistrement accepte", r.status_code == 302
            and "enregistre" in r.headers.get("location", ""), r.headers.get("location", ""))
    verifie("routeur B relu", core.routeur_client(DB, "WIFI_B")["hote"] == "10.10.5.1"
            and core.mot_de_passe_mikrotik(DB, "WIFI_B") == "RouteurB2026",
            str(core.routeur_client(DB, "WIFI_B")))
    r = client.get("/comptes/routeurs", cookies=admin)
    verifie("le nouveau routeur apparait", "RouteurB2026" in r.text, "")
    r = client.post("/comptes/routeurs", cookies=admin,
                    data={"action": "retirer", "wifi": "WIFI_B"})
    verifie("retrait accepte", r.status_code == 302
            and "retire" in r.headers.get("location", ""), r.headers.get("location", ""))
    verifie("routeur efface", not core.routeur_client(DB, "WIFI_B")["configure"]
            and core.mot_de_passe_mikrotik(DB, "WIFI_B") == "",
            str(core.routeur_client(DB, "WIFI_B")))
    verifie("le client garde son mot de passe de plateforme",
            core.mot_de_passe_client(DB, "WIFI_A") == "RouteurSecret2026", "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
