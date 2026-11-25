"""Application installable : manifeste, service worker, icones et liens dans les pages.

Les trois routes sont publiques (le navigateur les demande hors session) mais ne
portent aucune donnee : le test verifie aussi qu'elles ne servent pas de porte
d'entree (rien d'autre que ces noms de fichiers ne passe).
"""
from __future__ import annotations

import json
import os
import struct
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
DB = RACINE / "test_pwa.db"
MOT_DE_PASSE = "Pwa@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def dimensions(octets: bytes) -> tuple[int, int] | None:
    if octets[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    largeur, hauteur = struct.unpack(">II", octets[16:24])
    return largeur, hauteur


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", "0707070707", "cocody", "aristide", "k@exemple.com")
    core.definir_client_wifi(DB, "MILLION_WIFI", "COCODY", "gabayoko", "odmp", "Monsieur",
                             "0704963142")
    service = next(s for s in core.services(DB) if s["wifi"] == "MILLION_WIFI")

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=5)

    print("== manifeste ==")
    r = client.get("/manifest.webmanifest")
    verifie("manifeste servi sans session", r.status_code == 200, str(r.status_code))
    verifie("type MIME du manifeste",
            "application/manifest+json" in r.headers.get("content-type", ""),
            r.headers.get("content-type", ""))
    m = r.json()
    verifie("nom et nom court", m.get("name") == portail.APP_CLIENT
            and m.get("short_name") == portail.APP_CLIENT, str(m.get("name")))
    verifie("lancement en application (standalone)", m.get("display") == "standalone", "")
    verifie("accueil par defaut", m.get("start_url") == "/", str(m.get("start_url")))
    tailles = {i.get("sizes") for i in m.get("icons", [])}
    verifie("icones 192 et 512 declarees", {"192x192", "512x512"} <= tailles, str(tailles))
    verifie("icone maskable declaree",
            any(i.get("purpose") == "maskable" for i in m.get("icons", [])), "")
    verifie("couleur de theme assortie", m.get("theme_color") == "#0b1020", "")

    print("== point de depart d'un client ==")
    r = client.get(f"/manifest.webmanifest?demarrer=/s/{service['code']}")
    verifie("lien de service accepte comme point de depart",
            r.json().get("start_url") == f"/s/{service['code']}", r.text[:120])
    r = client.get("/manifest.webmanifest?demarrer=/dashboard")
    verifie("page protegee refusee comme point de depart",
            r.json().get("start_url") == "/", r.text[:120])
    r = client.get("/manifest.webmanifest?demarrer=/s/../config")
    verifie("traversee de chemin refusee", r.json().get("start_url") == "/", r.text[:120])

    print("== service worker et icones ==")
    r = client.get("/sw.js")
    verifie("service worker servi", r.status_code == 200, str(r.status_code))
    verifie("type MIME du service worker",
            "javascript" in r.headers.get("content-type", ""), r.headers.get("content-type", ""))
    verifie("le service worker intercepte les requetes", "addEventListener('fetch'" in r.text, "")
    verifie("aucun cache de page dans le service worker", "caches.open" not in r.text, "")
    for taille in (192, 512):
        r = client.get(f"/icone-{taille}.png")
        verifie(f"icone {taille} servie", r.status_code == 200 and
                r.headers.get("content-type") == "image/png", str(r.status_code))
        verifie(f"icone {taille} aux bonnes dimensions", dimensions(r.content) == (taille, taille),
                str(dimensions(r.content)))
    r = client.get("/icone-999.png")
    verifie("icone inexistante jamais servie", r.status_code in (302, 404), str(r.status_code))

    print("== liens dans les pages ==")
    r = client.get("/")
    verifie("page de connexion : manifeste lie",
            'rel="manifest"' in r.text and "theme-color" in r.text, "")
    verifie("page de connexion : icone Apple liee", 'rel="apple-touch-icon"' in r.text, "")
    r = client.get(f"/s/{service['code']}",
                   cookies={"sesscli": portail.jeton_client(service["wifi"])})
    verifie("lien de service : application rattachee a sa page",
            f"/manifest.webmanifest?demarrer=%2Fs%2F{service['code']}" in r.text,
            str(r.status_code))
    verifie("lien de service : enregistrement du service worker",
            "serviceWorker" in r.text, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
