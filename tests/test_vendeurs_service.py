"""Annuaire des vendeurs d'un service : bouton, tableau, coordonnées, dates.

Deux entrées, un seul rendu : le lien jeton du client (/s/<code>/vendeurs) et la page
service ouverte par session (/service/<slug>/vendeurs). La page ne doit jamais laisser
fuir un mot de passe ni un numéro de tablette.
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
DB = RACINE / "test_vendeurs_service.db"
MOT_DE_PASSE = "Annuaire@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def texte(page: str) -> str:
    """Le visible seulement : les balises coupees, pour chercher du contenu, pas du code."""
    import re
    return re.sub(r"<[^>]+>", " ", page)


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "zebre", telephone="0700112233", zone="Soubre", prenom="paul",
                       email="zebre@exemple.com", nom_wifi="WIFI_TEST", civilite="M",
                       tablette="TAB-ZEBRE", mot_de_passe="SecretZebre2026")
    core.creer_vendeur(DB, "ALASSAM", telephone="0799697466", zone="Soubre", prenom="ali",
                       email="alassam@exemple.com", nom_wifi="WIFI_TEST", civilite="MME",
                       tablette="TAB-ALASSAM", mot_de_passe="SecretAlassam2026")
    core.creer_vendeur(DB, "SANSCOORD", zone="Soubre", nom_wifi="WIFI_TEST", civilite="M")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    service = next(s for s in core.services(DB) if s["wifi"] == "WIFI_TEST")
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=5)
    code, slug = service["code"], service["slug"]
    sesscli = {"sesscli": portail.jeton_client(service["wifi"])}

    print("== le bouton, sur le lien du client ==")
    r = client.get(f"/s/{code}")
    verifie("sans session client : renvoi vers la connexion",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    r = client.get(f"/s/{code}", cookies=sesscli)
    verifie("page du service servie", r.status_code == 200, str(r.status_code))
    verifie("bouton « Mes vendeurs » present",
            f'href="/s/{code}/vendeurs"' in r.text and "Mes vendeurs" in r.text, "")

    print("== l'annuaire (lien jeton + session client) ==")
    verifie("annuaire sans session : renvoi vers la connexion",
            client.get(f"/s/{code}/vendeurs").status_code == 302, "")
    r = client.get(f"/s/{code}/vendeurs", cookies=sesscli)
    verifie("annuaire servi sans session", r.status_code == 200, str(r.status_code))
    vue = texte(r.text)
    for etiquette in ("Nom", "Prénom", "Civilité", "Téléphone", "E-mail", "Ajouté le"):
        verifie(f"colonne {etiquette}", etiquette in vue, "")
    verifie("nom du vendeur", "ALASSAM" in vue, "")
    verifie("téléphone", "0799697466" in vue, "")
    verifie("e-mail", "alassam@exemple.com" in vue, "")
    verifie("date d'ajout affichee", "Ajouté le" in vue and "/2026" in vue, "")
    verifie("téléphone cliquable (tel:)", 'href="tel:0799697466"' in r.text, "")
    verifie("e-mail cliquable (mailto:)", 'href="mailto:alassam@exemple.com"' in r.text, "")
    verifie("tri par nom : ALASSAM avant SANSCOORD avant ZEBRE",
            vue.find("ALASSAM") < vue.find("SANSCOORD") < vue.find("ZEBRE"),
            f'{vue.find("ALASSAM")}/{vue.find("SANSCOORD")}/{vue.find("ZEBRE")}')
    verifie("lignes numerotees de 1 a 3",
            "<td>1</td>" in r.text and "<td>2</td>" in r.text and "<td>3</td>" in r.text, "")
    numero = core.fiche_vendeur(DB, "ALASSAM")["numero"]
    verifie("identifiant du vendeur affiche (numero)", f">{numero}<" in r.text, numero)
    verifie("vendeur sans coordonnees : un tiret, pas un vide", "—" in vue, "")
    verifie("ni mot de passe ni tablette sur la page",
            "SecretAlassam2026" not in r.text and "TAB-ALASSAM" not in r.text
            and "TAB-ZEBRE" not in r.text, "")
    verifie("retour vers le service", f'href="/s/{code}"' in r.text, "")

    print("== l'annuaire cote administration (session) ==")
    r = client.get(f"/service/{slug}/vendeurs")
    verifie("sans session : renvoi vers la connexion", r.status_code == 302, str(r.status_code))
    jeton = portail.jeton()
    r = client.get(f"/service/{slug}/vendeurs", cookies={"sess": jeton})
    verifie("avec session : annuaire servi", r.status_code == 200 and "ALASSAM" in r.text,
            str(r.status_code))
    r = client.get(f"/service/{slug}", cookies={"sess": jeton})
    verifie("bouton present sur la page service",
            f'href="/service/{slug}/vendeurs"' in r.text, str(r.status_code))

    print("== service inconnu ==")
    r = client.get("/s/0000000000/vendeurs")
    verifie("lien inconnu refuse", r.status_code == 404, str(r.status_code))
    r = client.get("/service/inconnu/vendeurs", cookies={"sess": jeton})
    verifie("service inconnu refuse", r.status_code == 404, str(r.status_code))

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
