"""IP reelle derriere un tunnel : journal, limiteur et evenements voient le client.

Sans cela, cloudflared livre toutes les requetes depuis 127.0.0.1 : le journal ne dit
plus qui vient, et cinq erreurs de mot de passe bloqueraient tout le monde a la fois.
L'en-tete n'est cru QUE si la requete arrive de la boucle locale.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
JOURNAUX = Path(__file__).resolve().parent / "_journaux_tests"
os.environ["WIFIBOT_LOG_DIR"] = str(JOURNAUX)

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_ip_tunnel.db"
MOT_DE_PASSE = "IpTunnel@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    print("== lecture de l'en-tete (hors ligne) ==")
    cf = {"CF-Connecting-IP": "41.66.12.7"}
    verifie("tunnel local : l'en-tete donne l'IP du client",
            portail.ip_du_client("127.0.0.1", cf) == "41.66.12.7",
            portail.ip_du_client("127.0.0.1", cf))
    verifie("IPv6 local : meme regle",
            portail.ip_du_client("::1", cf) == "41.66.12.7")
    verifie("X-Forwarded-For : premiere IP de la liste",
            portail.ip_du_client("127.0.0.1",
                                 {"X-Forwarded-For": "41.66.12.7, 172.71.0.1"}) == "41.66.12.7",
            portail.ip_du_client("127.0.0.1", {"X-Forwarded-For": "41.66.12.7, 172.71.0.1"}))
    verifie("X-Real-IP accepte",
            portail.ip_du_client("127.0.0.1", {"X-Real-IP": "41.66.12.7"}) == "41.66.12.7")
    verifie("CF-Connecting-IP prioritaire sur X-Forwarded-For",
            portail.ip_du_client("127.0.0.1", {"CF-Connecting-IP": "41.66.12.7",
                                               "X-Forwarded-For": "8.8.8.8"}) == "41.66.12.7")
    verifie("casse de l'en-tete ignoree",
            portail.ip_du_client("127.0.0.1", {"cf-connecting-ip": "41.66.12.7"}) == "41.66.12.7",
            portail.ip_du_client("127.0.0.1", {"cf-connecting-ip": "41.66.12.7"}))
    verifie("pair distant : l'en-tete est ignore",
            portail.ip_du_client("10.10.0.55", cf) == "10.10.0.55",
            portail.ip_du_client("10.10.0.55", cf))
    verifie("pair distant en IPv6 : en-tete ignore aussi",
            portail.ip_du_client("2a01:cb00::1", cf) == "2a01:cb00::1")
    verifie("aucun en-tete : le pair reste la reponse",
            portail.ip_du_client("127.0.0.1", {}) == "127.0.0.1")
    for mauvais in ("abc", "", "1.2.3.4<script>", "1.2.3.4 ; drop", "1.2.3", "999.1.1.1"):
        verifie(f"valeur refusee : {mauvais!r}",
                portail.ip_du_client("127.0.0.1", {"CF-Connecting-IP": mauvais}) == "127.0.0.1",
                portail.ip_du_client("127.0.0.1", {"CF-Connecting-IP": mauvais}))

    print("== limiteur par client, pas par tunnel (HTTP reel) ==")
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", "0707070707", "cocody", "aristide", "k@exemple.com")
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
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=5)

    def essai(ip_client: str) -> int:
        return client.post("/login", data={"mot_de_passe": "mauvais-mot-de-passe"},
                           headers={"CF-Connecting-IP": ip_client}).status_code

    for rang in range(1, 5):
        code = essai("41.66.12.7")
    verifie("4 echecs : mot de passe refuse, pas encore bloque", code == 401, str(code))
    verifie("5e echec : l'adresse est bloquee dans la foulee", essai("41.66.12.7") == 429)
    autre = essai("88.12.4.9")
    verifie("un AUTRE client n'est pas bloque par elle (401 = mauvais mot de passe)", autre == 401,
            str(autre))
    verifie("le limiteur connait l'IP reelle, pas 127.0.0.1",
            portail.LIMITEUR.bloque("41.66.12.7") and not portail.LIMITEUR.bloque("127.0.0.1"),
            str(portail.LIMITEUR._bloques))
    journal = (JOURNAUX / "portail.log").read_text(encoding="utf-8", errors="replace")
    verifie("le journal porte l'IP reelle du client", "41.66.12.7" in journal, "")
    r = client.get("/", headers={"CF-Connecting-IP": "41.66.12.7"})
    verifie("l'IP bloquee ne peut plus ouvrir la page de connexion", r.status_code == 429,
            str(r.status_code))
    r = client.get("/", headers={"CF-Connecting-IP": "88.12.4.9"})
    verifie("une autre IP ouvre la page de connexion", r.status_code == 200, str(r.status_code))

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
