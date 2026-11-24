"""Page Sécurité : référentiel des 34 risques, version admin et version client."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402

import auth  # noqa: E402
import config  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402
import securite  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_securite.db"
MOT_DE_PASSE = "Secu@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    print("== structure du référentiel ==")
    numeros = [r["n"] for r in securite.RISQUES]
    verifie("34 lignes", len(securite.RISQUES) == 34, str(len(securite.RISQUES)))
    verifie("numéros 1..34 sans trou", numeros == list(range(1, 35)), str(numeros))
    verifie("statuts connus", all(r["statut"] in securite.STATUTS for r in securite.RISQUES))
    champs = ("nom", "pourquoi", "defense", "chez_nous", "verifier")
    vides = [f'{r["n"]}:{c}' for r in securite.RISQUES for c in champs if not str(r[c]).strip()]
    verifie("aucun champ vide", vides == [], str(vides))
    familles = {r["famille"] for r in securite.RISQUES}
    verifie("familles déclarées", familles <= set(securite.FAMILLES), str(familles))
    r = securite.resume()
    verifie("résumé cohérent", r["total"] == 34
            and r["couvert"] + r["partiel"] + r["sans_objet"] == 34, str(r))
    verifie("au moins 8 risques applicables", r["couvert"] + r["partiel"] >= 8, str(r))
    verifie("aucun modèle : les risques de prompt sont sans objet",
            all(x["statut"] == "sans_objet" for x in securite.RISQUES if x["famille"] == "prompt"))
    verifie("8 garanties client", len(securite.GARANTIES) == 8, str(len(securite.GARANTIES)))

    print("== pages ==")
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", "0707", "soubré", "aristide", "k@exemple.com",
                       "million wifi", "M", tablette="TAB-014")
    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=8)

    r = client.get("/securite")
    verifie("référentiel protégé sans session",
            r.status_code == 302 and r.headers["location"] == "/", str(r.status_code))

    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    client.cookies.set("sess", r.headers.get("set-cookie", "").split("sess=")[1].split(";")[0])

    r = client.get("/securite")
    admin_html = r.text
    verifie("référentiel servi à l'admin", r.status_code == 200, str(r.status_code))
    manquants = [x["nom"] for x in securite.RISQUES if x["nom"] not in admin_html]
    verifie("les 34 vulnérabilités sont listées", manquants == [], str(manquants[:3]))
    verifie("compteur de couverts affiché",
            f'<b class="on">{securite.resume()["couvert"]}</b>' in admin_html,
            str(securite.resume()))
    import html as _html
    verifie("chaque ligne donne un moyen de vérifier",
            all(_html.escape(x["verifier"]) in admin_html for x in securite.RISQUES),
            "au moins une ligne sans preuve rendue")
    verifie("les écarts sont écrits, pas cachés",
            "Nuance" in admin_html and "à faire" in admin_html)

    print("== aucun secret dans la page ==")
    secrets = [v for v in (os.environ.get("BOT_TOKEN"), os.environ.get("SURVEILLANCE_TOKEN"),
                           os.environ.get("PORTAL_SECRET"), os.environ.get("ADMIN_PASSWORD_HASH"))
               if v and len(v) > 8]
    fuites = [s[:6] + "…" for s in secrets if s in admin_html]
    verifie("jetons et clés absents du HTML", fuites == [], str(fuites))
    verifie("pas de mot de passe en clair", MOT_DE_PASSE not in admin_html)

    print("== page client ==")
    r = client.get("/client/million-wifi/securite")
    public = r.text
    verifie("page servie sans session", r.status_code == 200, str(r.status_code))
    verifie("les 8 garanties sont là",
            all(_html.escape(titre) in public for titre, _ in securite.GARANTIES),
            "garanties manquantes")
    verifie("aucun nom de fichier interne", ".py" not in public and "portail.py" not in public)
    verifie("aucun détail d'architecture", "orchestrateur" not in public.lower()
            and "/service/" not in public and "sqlite" not in public.lower())
    verifie("aucun chemin de base", "million_wifi.db" not in public)
    verifie("lien de retour vers le portail", 'href="/client/million-wifi"' in public)
    verifie("client inconnu = 404", client.get("/client/inconnu/securite").status_code == 404)

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
