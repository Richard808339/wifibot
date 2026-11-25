"""Audit de non-fuite côté client : détecte, ne corrige rien, n'écrit rien.

Le rapport rejoue sur les vraies pages client les contrôles des tests : marqueurs internes
(V/A/M, agents, liens d'administration) et données d'un autre client. Le test prouve les deux
sens : un rapport propre sur des pages propres, et la détection sur une fuite plantée.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import audit_client  # noqa: E402
import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_audit_client.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.creer_vendeur(DB, "kouassi", "0707", "Soubre", "alain", nom_wifi="WIFI_A",
                       tablette="TAB-A", mot_de_passe="MotDePasseTestA")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "MR", "0707")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "PlateformeA2026")
    core.creer_vendeur(DB, "yao", "0101", "Cocody", "paul", nom_wifi="WIFI_B",
                       tablette="TAB-B", mot_de_passe="MotDePasseTestB")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "MR", "0101")
    core.definir_mot_de_passe_client(DB, "WIFI_B", "PlateformeB2026")
    ok, msg, codes_a = core.generer_lot(DB, "KOUASSI", "WIFI_A", 500, 2)
    verifie("jeu de données", ok and len(codes_a) == 2, msg)

    print("== détection (preuve du contrôle) ==")
    fuite = audit_client.analyser_page(
        "page piège",
        "<p>Total manquant 0 F</p><p>Orchestrateur</p><p>agent_id</p>"
        "<a href=\"/dashboard\">x</a>",
        fuites=["WIFI_B"])
    types = sorted({a["type"] for a in fuite})
    verifie("marqueurs internes détectés", "marqueur_interne" in types, str(types))
    verifie("au moins quatre marqueurs", len(fuite) >= 4, str(len(fuite)))
    fuite2 = audit_client.analyser_page("page piège", "<code>WIFI_B</code>", fuites=["WIFI_B"])
    verifie("donnée d'un autre client détectée",
            any(a["type"] == "donnee_autre_client" for a in fuite2), str(fuite2))
    fuite3 = audit_client.analyser_page("page piège", "<p>V/A/M</p>")
    verifie("marqueur insensible aux accents/casse",
            any(a["detail"] == "v/a/m" for a in fuite3), str(fuite3))
    ok_page = audit_client.analyser_page("page saine", "<p>Mes tickets</p>", fuites=["WIFI_B"])
    verifie("page propre : aucune anomalie", ok_page == [], str(ok_page))
    casse = audit_client.analyser_page("page cassée", "__ERREUR__ Boom")
    verifie("page en erreur signalée", casse and casse[0]["type"] == "page_en_erreur", str(casse))

    print("== audit des pages réelles (lecture seule) ==")
    portail.DB_CLIENT = DB
    portail.LOGIN = ""
    avant_db = empreinte(DB)
    avant_tables = {}
    conn = core.connect(DB)
    for table in ("clients_wifi", "vendeurs", "tickets", "comptes_client"):
        avant_tables[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # nosec B608
    conn.close()

    rapport = audit_client.auditer_pages(portail, DB)
    verifie("deux clients audités", rapport["clients_verifies"] == 2, str(rapport["clients_verifies"]))
    verifie("quatre pages par client", rapport["pages_verifiees"] == 8, str(rapport["pages_verifiees"]))
    verifie("aucune anomalie sur les vraies pages", rapport["anomalies"] == [],
            str(rapport["anomalies"][:3]))
    verifie("chaque client marqué ok",
            all(c["statut"] == "ok" for c in rapport["clients"]), str(rapport["clients"]))

    print("== lecture seule : rien n'a bougé ==")
    verifie("fichier de base inchangé", empreinte(DB) == avant_db, "")
    conn = core.connect(DB)
    apres_tables = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in avant_tables}  # nosec B608
    conn.close()
    verifie("aucune ligne ajoutée ni supprimée", apres_tables == avant_tables,
            f"{avant_tables} → {apres_tables}")

    print("== isolation des données ==")
    verifie("base propre : aucune anomalie", audit_client.auditer_isolation(DB) == [], "")
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE tickets SET client_wifi = 'WIFI_FANTOME' WHERE code = ?", (codes_a[0],))
    conn.close()
    anomalies = audit_client.auditer_isolation(DB)
    verifie("ticket rattaché à un client inconnu détecté",
            any(a["type"] == "ticket_client_inconnu" for a in anomalies), str(anomalies))
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE vendeurs SET wifi = 'WIFI_ABSENT' WHERE nom = 'YAO'")
    conn.close()
    verifie("vendeur sur un Wi-Fi inconnu détecté",
            any(a["type"] == "vendeur_wifi_inconnu" for a in audit_client.auditer_isolation(DB)), "")
    chiffres = audit_client.resume(rapport, anomalies)
    verifie("résumé : anomalies comptées", chiffres["anomalies"] >= 1 and chiffres["statut"] == "anomalie",
            str(chiffres["statut"]))

    print("== page portail /audit ==")
    portail.ADMIN_PASSWORD_HASH = auth.hacher("Audit@Test2026")
    portail.LIMITEUR = portail.Limiteur()
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=20)
    r = client.get("/audit")
    verifie("sans session : refusé", r.status_code == 302, str(r.status_code))
    services = core.services(DB)
    verifie("sans session client : pages client protégées",
            audit_client.auditer_acces(services, serveur.server_address[1]) == [],
            str(serveur.server_address[1]))
    detecte = audit_client.auditer_acces(services, serveur.server_address[1], chemins=["/"])
    verifie("une page ouverte est détectée",
            any(a["type"] == "acces_non_protege" for a in detecte), str(detecte))
    verifie("portail injoignable : non vérifié, pas « propre »",
            audit_client.auditer_acces(services, 9) is None, "")
    sans_sonde = portail.page_audit(rapport, [], acces=None).decode()
    verifie("page : accès non vérifié affiché",
            "accès non vérifié" in sans_sonde and "tout est propre" not in sans_sonde, "")
    verifie("résumé : statut partiel", audit_client.resume(rapport, [], None)["statut"] == "partiel",
            str(audit_client.resume(rapport, [], None)["statut"]))
    r = client.get("/audit", cookies={"sess": portail.jeton()})
    vue = r.text
    verifie("page servie", r.status_code == 200 and "Non-fuite côté client" in vue, str(r.status_code))
    verifie("compteurs affichés", "client(s)" in vue and "page(s) rendues" in vue, "")
    verifie("mention lecture seule", "rien n'est corrigé automatiquement" in vue, "")
    verifie("anomalie plantée remontée", "ticket_client_inconnu" in vue
            and "vendeur_wifi_inconnu" in vue, "")
    verifie("état global : à vérifier", "à vérifier" in vue, "")
    dash = client.get("/dashboard", cookies={"sess": portail.jeton()})
    verifie("bouton sur le tableau de bord", 'href="/audit"' in dash.text, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
