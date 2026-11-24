"""Sessions hotspot : connexion, deconnexion, duree — et affichage dans le portail."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_sessions.db"
MOT_DE_PASSE = "Sessions@Test2026"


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
    core.creer_vendeur(DB, "kouame", "+225 07 00 00 00 00", "soubré", "jean", "k@exemple.com")
    core.attribuer_lot(DB, "KOUAME", 500, 10)
    ok, message, codes = core.creer_tickets(DB, "KOUAME", 500, 2)
    verifie("tickets crees", ok and len(codes) == 2, message)
    code1, code2 = codes

    print("== duree lisible ==")
    verifie("1h14m48s", core.duree_lisible(4488) == "1 h 14 m 48 s", core.duree_lisible(4488))
    verifie("90s", core.duree_lisible(90) == "1 m 30 s", core.duree_lisible(90))
    verifie("0s", core.duree_lisible(0) == "0 s", core.duree_lisible(0))

    print("== synchronisation avec le routeur ==")
    ouvertes, fermees = core.synchroniser_sessions(
        DB, [{"user": code1, "address": "10.5.50.12"}, {"user": code2, "address": "10.5.50.19"}])
    verifie("deux sessions ouvertes", (ouvertes, fermees) == (2, 0), f"{ouvertes}/{fermees}")
    sessions = core.sessions_vendeur(DB, "KOUAME")
    verifie("rattachees au vendeur par le code ticket",
            len(sessions) == 2 and all(s["vendeur"] == "KOUAME" for s in sessions), str(sessions))
    verifie("IP conservee", {s["ip"] for s in sessions} == {"10.5.50.12", "10.5.50.19"},
            str({s["ip"] for s in sessions}))
    verifie("session en cours", all(s["en_cours"] for s in sessions))

    print("== code inconnu ignore ==")
    ouvertes, fermees = core.synchroniser_sessions(DB, [{"user": "PAS-UN-TICKET", "address": "1.2.3.4"}])
    verifie("aucune session creee pour un intrus", ouvertes == 0, str(ouvertes))
    verifie("les notres sont fermees", fermees == 2, str(fermees))
    sessions = core.sessions_vendeur(DB, "KOUAME")
    verifie("duree calculee", all(s["fin_txt"] and s["duree_s"] >= 0 for s in sessions), str(sessions))

    print("== deconnexion ==")
    ident = core.ouvrir_session(DB, "KOUAME", code1, "10.5.50.12")
    time.sleep(1)
    verifie("fermeture enregistree", core.fermer_session(DB, ident))
    verifie("fermeture non rejouable", core.fermer_session(DB, ident) is False)
    derniere = core.sessions_vendeur(DB, "KOUAME")[0]
    verifie("une seule session ouverte", derniere["en_cours"] is False, str(derniere))

    print("== portail ==")
    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}", timeout=6)
    client.cookies.set("sess", portail.jeton())
    r = client.get("/vendeur/KOUAME")
    verifie("fiche servie", r.status_code == 200, str(r.status_code))
    verifie("bloc unifie present", "Bloc unifié" in r.text and "Port" in r.text)
    verifie("connexions listees", "Connexions / Déconnexions" in r.text)
    verifie("date et duree affichees", "Durée" in r.text and "Connexion" in r.text)
    verifie("code ticket visible", code1 in r.text)
    verifie("date en fin de fiche", r.text.rstrip().endswith("</body></html>")
            and r.text.index("Date") > r.text.index("Stock"))

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
