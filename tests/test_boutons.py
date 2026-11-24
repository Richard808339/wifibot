"""Audit des boutons du portail : aucun bouton mort, aucun lien casse.

Le cas reel : `href="javascript:window.print()"` ne fait RIEN dans le navigateur integre
de Telegram (les URL javascript: y sont bloquees, window.print n'y existe pas) — le
bouton « Imprimer » paraissait mort cote client. Ce test tient la regle pour toutes les
pages : pas de javascript: dans un href, pas de lien vide, pas de bouton sans action.
"""
from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urljoin, urlparse

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_boutons.db"
MOT_DE_PASSE = "Boutons@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def boutons_morts(page: str) -> list[str]:
    """Un <button> qui ne fait rien : ni onclick, ni submit, ni form=, et hors formulaire."""
    morts = []
    for trouve in re.finditer(r"<button[^>]*>", page):
        balise = trouve.group(0)
        avant = page[:trouve.start()]
        dans_formulaire = avant.count("<form") > avant.count("</form>")
        if ("onclick=" in balise or 'type="submit"' in balise or "form=" in balise
                or dans_formulaire):
            continue
        morts.append(balise)
    return morts


def liens(page: str) -> list[str]:
    return [h for h in re.findall(r'<a [^>]*href="([^"]*)"', page)]


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", telephone="0707070707", zone="COCODY", prenom="alain",
                       email="k@exemple.com", nom_wifi="WIFI_TEST", civilite="M",
                       tablette="TAB-1", mot_de_passe="MotDePasseTest2026")
    core.definir_client_wifi(DB, "WIFI_TEST", "COCODY", "gabayoko", "odmp", "Monsieur")
    service = next(s for s in core.services(DB) if s["wifi"] == "WIFI_TEST")
    fiche = core.fiche_vendeur(DB, "KOUASSI")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=10)
    sess = {"sess": portail.jeton()}

    pages = [
        ("accueil", "/", None),
        ("lien client", f"/s/{service['code']}", {"sesscli": portail.jeton_client("WIFI_TEST")}),
        ("annuaire vendeurs", f"/s/{service['code']}/vendeurs",
         {"sesscli": portail.jeton_client("WIFI_TEST")}),
        ("page perso du vendeur", f"/client/{fiche['code_acces']}", None),
        ("tableau de bord", "/dashboard", sess),
        ("page service", f"/service/{service['slug']}", sess),
        ("fiche vendeur", f"/vendeur/{fiche['numero']}", sess),
        ("recherche par zone", "/zones?zone=COCODY", sess),
        ("annuaire clients", "/annuaire", sess),
        ("rapports clients", "/rapports", sess),
        ("securite", "/securite", sess),
        ("fiche agent", "/agent", sess),
        ("nouveau client", "/client/nouveau", sess),
    ]

    recus = {}
    for nom, chemin, cookies in pages:
        r = client.get(chemin, cookies=cookies or {})
        recus[chemin] = r
        verifie(f"{nom} : page servie", r.status_code == 200, f"{chemin} {r.status_code}")

    print("== aucun bouton mort, aucun lien mort ==")
    for nom, chemin, _ in pages:
        r = recus.get(chemin)
        if not r or r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            continue
        page = r.text
        verifie(f"{nom} : aucun href javascript:", 'href="javascript:' not in page, chemin)
        verifie(f"{nom} : aucun lien vide", 'href="#"' not in page and 'href=""' not in page, chemin)
        morts = boutons_morts(page)
        verifie(f"{nom} : aucun bouton sans action", not morts, f"{chemin} {morts[:2]}")

    print("== bouton Imprimer (Telegram, PDF en secours) ==")
    for nom, chemin in (("lien client", "/s/{}/".format(service["code"]).rstrip("/")),
                        ("page perso du vendeur", "/client/{}".format(fiche["code_acces"]))):
        page = recus[chemin].text
        verifie(f"{nom} : bouton Imprimer present", "🖨️ Imprimer" in page, chemin)
        verifie(f"{nom} : impression passee par imprimer_page()",
                "imprimer_page(this)" in page and "function imprimer_page(" in page, chemin)
        verifie(f"{nom} : PDF en secours", 'data-pdf="/' in page, chemin)
        verifie(f"{nom} : repli WebView declare",
                "TelegramWebviewProxy" in page and "data-pdf" in page, chemin)

    print("== liens internes : tout repond ==")
    vus, casses = set(), []
    for chemin in recus:
        for href in liens(recus[chemin].text):
            if not href.startswith("/") or href.startswith("//"):
                continue
            if href in ("/logout",) or "/pdf" in href or href.endswith(".md"):
                continue                      # sortie de session, fichier, pas une page
            cible = urlparse(href).path + ("?" + urlparse(href).query if urlparse(href).query else "")
            if cible in vus:
                continue
            vus.add(cible)
            rr = client.get(href, cookies=sess)
            if rr.status_code not in (200, 302):
                casses.append((href, rr.status_code))
    verifie(f"{len(vus)} liens internes testes, aucun casse", not casses, str(casses[:5]))

    print("== rapports clients : la page existait sans route ==")
    r = client.get("/rapports")
    verifie("sans session : renvoi vers la connexion", r.status_code == 302, str(r.status_code))
    r = client.get("/rapports", cookies=sess)
    verifie("avec session : page servie", r.status_code == 200, str(r.status_code))
    verifie("bouton « Rapports clients » sur le tableau de bord",
            'href="/rapports"' in recus["/dashboard"].text, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
