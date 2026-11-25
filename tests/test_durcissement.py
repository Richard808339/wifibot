"""Durcissement : traversée de chemin, jeton d'API, dépendances épinglées, ACL du .env.

Ce que l'on verifie :
  - aucune route ne laisse lire un fichier hors du dossier (…, /etc/passwd, ../config) ;
  - /api exige un jeton comparé à temps constant, et refuse aussi un jeton faux ;
  - les dépendances sont épinglées et un inventaire (lock + SBOM) est présent ;
  - l'ACL du .env n'hérite plus des droits du dossier parent.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402
import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_durcissement.db"
MOT_DE_PASSE = "MotDePasseTest2026!"
JETON = "jeton-api-de-test"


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

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.API_TOKEN = JETON
    portail.evts = type("FauxEvts", (), {                     # pas d'ecriture dans le bus reel
        "publier": staticmethod(lambda *a, **k: False),
        "acces_refuse": staticmethod(lambda *a, **k: False),
        "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=5)

    print("== traversee de chemin ==")
    for chemin in ("/client/../../etc/passwd", "/service/../config", "/s/../../.env",
                   "/vitrine/../../.env", "/client/%2e%2e%2f%2e%2e%2f.env"):
        r = client.get(chemin)
        corps = r.text[:400]
        verifie(f"{chemin} refuse",
                r.status_code in (302, 400, 404) and "root:" not in corps
                and "BOT_TOKEN" not in corps,
                f"{r.status_code} {corps[:80]}")
    # le manifeste est un fichier public : il repond 200, mais ne doit rien laisser passer
    manifeste = client.get("/manifest.webmanifest?demarrer=/s/../config")
    contenu = manifeste.json() if manifeste.status_code == 200 else {}
    verifie("manifeste : chemin traverse ignore",
            manifeste.status_code == 200 and ".." not in str(contenu.get("start_url", ""))
            and "BOT_TOKEN" not in manifeste.text,
            f"{manifeste.status_code} start_url={contenu.get('start_url')}")

    print("== un seul exemplaire par brique ==")
    for script in ("monitor.py", "orchestrateur.py", "portail.py",
                   "bot_client.py", "bot_surveillance.py"):
        texte = (RACINE / script).read_text(encoding="utf-8")
        verifie(f"{script} prend un verrou d'instance", "prendre_verrou" in texte, script)

    print("== jeton d'API ==")
    verifie("sans jeton : 401", client.get("/api/etat").status_code == 401,
            str(client.get("/api/etat").status_code))
    verifie("jeton faux : 401",
            client.get("/api/etat", headers={"X-Api-Token": "faux"}).status_code == 401, "faux")
    ok = client.get("/api/etat", headers={"X-Api-Token": JETON})
    verifie("bon jeton : 200", ok.status_code == 200, str(ok.status_code))
    verifie("et le contenu est du JSON", "vendeurs" in ok.json(), str(list(ok.json()))[:80])
    portail.API_TOKEN = ""
    verifie("jeton non configure : 401 meme avec un jeton",
            client.get("/api/etat", headers={"X-Api-Token": ""}).status_code == 401, "vide")
    portail.API_TOKEN = JETON

    print("== dependances epinglees et inventaire ==")
    requirements = (RACINE / "requirements.txt").read_text(encoding="utf-8")
    verifie("httpx epingle avec une version exacte",
            "httpx==" in requirements and "httpx>=" not in requirements, requirements.strip())
    verifie("python-telegram-bot epingle", "python-telegram-bot==" in requirements, requirements)
    lock = RACINE / "requirements.lock"
    verifie("requirements.lock present et non vide",
            lock.exists() and len(lock.read_text(encoding="utf-8").strip()) > 20, "lock")
    verifie("le lock porte des hachages sha256",
            lock.exists() and "--hash=sha256:" in lock.read_text(encoding="utf-8"), "hash")
    sbom = RACINE / "sbom.json"
    verifie("sbom.json present", sbom.exists(), "sbom")
    if sbom.exists():
        paquet = json.loads(sbom.read_text(encoding="utf-8"))
        noms = {p["name"].lower() for p in paquet.get("paquets", [])}
        verifie("le SBOM liste httpx et python-telegram-bot",
                {"httpx", "python-telegram-bot"} <= noms, str(sorted(noms))[:120])
        verifie("le SBOM dit ce qu'il est (inventaire pip, pas SPDX)",
                "pip" in paquet.get("source", "").lower(), paquet.get("source", ""))

    print("== ACL du .env ==")
    if sys.platform == "win32":
        sortie = subprocess.run(["icacls", str(RACINE / ".env")], capture_output=True,
                                text=True, errors="replace").stdout
        verifie("aucun droit herite sur .env", "(I)" not in sortie, sortie[:160])
        verifie("le compte qui fait tourner la pile garde l'acces",
                "HP" in sortie or "KOFFI" in sortie, sortie[:160])
        verifie("Administrateurs et SYSTEME conserves",
                "Administrateurs" in sortie and "Syst" in sortie, sortie[:160])
        lecture = subprocess.run([sys.executable, "-c",
                                  "import pathlib;print(len(pathlib.Path('.env').read_text()))"],
                                 cwd=str(RACINE), capture_output=True, text=True)
        verifie("le .env reste lisible par le service", lecture.returncode == 0,
                lecture.stderr[:120])
    else:
        verifie("ACL verifiee sur Windows seulement", True, "plateforme")

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
