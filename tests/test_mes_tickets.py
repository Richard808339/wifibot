"""« Mes tickets » : les numéros du client, derrière son mot de passe, et RIEN d'autre.

Le client voit ses tickets (numéros, coupure, durée, vendeur, dates, état) après validation
de son mot de passe. Aucun ticket d'un autre client, aucun tableau V/A/M, aucun agent interne.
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
DB = RACINE / "test_mes_tickets.db"
MOT_DE_PASSE_ADMIN = "Tickets@Test2026"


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
                       mot_de_passe="MotDePasseTestA")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur")
    core.creer_vendeur(DB, "yao", "0101", "Cocody", "paul", nom_wifi="WIFI_B",
                       mot_de_passe="MotDePasseTestB")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur")

    ok, msg, codes_a = core.generer_lot(DB, "KOUASSI", "WIFI_A", 500, 3)
    verifie("lot du client A cree", ok and len(codes_a) == 3, msg)
    core.vendre_code(DB, codes_a[0])                     # 1 utilise
    ok, msg, codes_b = core.generer_lot(DB, "YAO", "WIFI_B", 1000, 2)
    verifie("lot du client B cree", ok and len(codes_b) == 2, msg)
    # ligne ancienne : pas de client_wifi, rattachee par le vendeur du Wi-Fi A
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE tickets SET client_wifi = '' WHERE code = ?", (codes_a[2],))
    conn.close()

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE_ADMIN)
    portail.LIMITEUR = portail.Limiteur()
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    print("== donnees : uniquement les tickets du client ==")
    tickets_a = core.tickets_du_client(DB, "WIFI_A")
    tickets_b = core.tickets_du_client(DB, "WIFI_B")
    verifie("client A : 3 tickets", len(tickets_a) == 3, str(len(tickets_a)))
    verifie("client B : 2 tickets", len(tickets_b) == 2, str(len(tickets_b)))
    verifie("aucun code du client B chez A",
            not ({c["code"] for c in tickets_a} & set(codes_b)), "")
    verifie("ligne ancienne rattachee par le vendeur",
            codes_a[2] in {c["code"] for c in tickets_a}, "")
    comptes_a = core.compte_tickets_client(DB, "WIFI_A")
    verifie("compte A : 2 disponibles, 1 utilise",
            comptes_a["disponible"] == 2 and comptes_a["utilise"] == 1, str(comptes_a))
    verifie("compte A : total 3", comptes_a["total"] == 3, str(comptes_a))

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=10)
    jeton_a = portail.jeton_client("WIFI_A")
    jeton_b = portail.jeton_client("WIFI_B")

    print("== acces : mot de passe obligatoire ==")
    r = client.get("/mes-tickets")
    verifie("sans session : renvoi vers la connexion",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    r = client.get("/mes-tickets", cookies={"sesscli": portail.jeton()})
    verifie("un jeton admin n'ouvre pas les tickets du client", r.status_code == 302,
            str(r.status_code))
    r = client.get("/mes-tickets", cookies={"sesscli": jeton_a})
    verifie("avec la session du client : page servie", r.status_code == 200, str(r.status_code))

    print("== contenu : ses numeros, ses etats ==")
    vue = r.text
    for code in codes_a:
        verifie(f"ticket {code} affiche", code in vue, "")
    for code in codes_b:
        verifie(f"ticket d'un autre client absent ({code})", code not in vue, "")
    verifie("etat « disponible » affiche", "disponible" in vue, "")
    verifie("etat « utilisé » affiche", "utilisé" in vue, "")
    verifie("compteurs : 2 disponibles", ">2<" in vue, "")
    verifie("colonnes attendues",
            all(x in vue for x in ("Ticket", "Coupure", "Durée", "Vendeur", "Émis le",
                                   "Utilisé le", "État")), "")
    verifie("aucun tableau V/A/M", "Total manquant" not in vue and "V A M" not in vue
            and "Total vendu (" not in vue, "")
    verifie("aucun agent interne", "Orchestrateur" not in vue and "Agent Portail" not in vue
            and "agent_id" not in vue, "")
    verifie("aucun lien vers l'administration",
            'href="/dashboard"' not in vue and 'href="/comptes"' not in vue, "")
    verifie("retour vers la plateforme", 'href="/mon-espace"' in vue, "")

    print("== cloisonnement entre clients ==")
    r = client.get("/mes-tickets", cookies={"sesscli": jeton_b})
    vue_b = r.text
    verifie("client B : ses tickets", all(c in vue_b for c in codes_b), "")
    verifie("client B : aucun ticket du client A",
            not any(c in vue_b for c in codes_a), "")

    print("== acces depuis ses pages ==")
    r = client.get("/mon-espace", cookies={"sesscli": jeton_a})
    verifie("bouton sur la plateforme client", 'href="/mes-tickets"' in r.text, "")
    service_a = next(s for s in core.services(DB) if s["wifi"] == "WIFI_A")
    r = client.get(f"/s/{service_a['code']}", cookies={"sesscli": jeton_a})
    verifie("bouton sur la page du lien client", 'href="/mes-tickets"' in r.text, "")

    print("== client sans ticket ==")
    core.definir_client_wifi(DB, "WIFI_VIDE", "ABIDJAN", "konan", "jean", "Monsieur")
    page = portail.page_mes_tickets("WIFI_VIDE", [], core.compte_tickets_client(DB, "WIFI_VIDE"))
    verifie("message d'absence de ticket", "Aucun ticket pour le moment." in page.decode(), "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
