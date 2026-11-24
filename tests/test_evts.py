"""Bus d'evenements : un seul connecteur, des entrees/sorties reelles, aucune casse.

On verifie :
  - `evts.publier` envoie bien {bot_id, action, vendeur, montant, detail} au service ;
  - un service arrete ne fait pas echouer l'appelant ;
  - `synchroniser_sessions_detail` distingue une entree d'une sortie (et ignore un code inconnu) ;
  - une base ancienne gagne les tables/colonnes nouvelles sans perdre ses donnees.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import config  # noqa: E402
import core  # noqa: E402
import evts  # noqa: E402
import monitor  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
RECUS: list[dict] = []


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def serveur_factice():
    """Service minimal : il enregistre et rend un identifiant, comme monitor.py."""
    compteur = {"id": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            taille = int(self.headers.get("Content-Length") or 0)
            corps = self.rfile.read(taille)
            try:
                RECUS.append(json.loads(corps.decode("utf-8")))
            except ValueError:
                RECUS.append({})
            compteur["id"] += 1
            charge = json.dumps({"ok": True, "id": compteur["id"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(charge)))
            self.end_headers()
            self.wfile.write(charge)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> None:
    dossier = Path(tempfile.mkdtemp(prefix="evts_"))
    db = dossier / "client.db"
    core.init_db(db)

    print("== un evenement part au service ==")
    srv = serveur_factice()
    config.MONITOR_URL = f"http://127.0.0.1:{srv.server_address[1]}"
    verifie("publication acceptee", evts.publier("CODE_GENERE", "KOFFI", 200, "1x200F", "TEST"))
    verifie("un evenement recu", len(RECUS) == 1, str(len(RECUS)))
    if RECUS:
        recu = RECUS[-1]
        verifie("action transmise", recu.get("action") == "CODE_GENERE", str(recu))
        verifie("bot_id transmis", recu.get("bot_id") == "TEST", str(recu))
        verifie("vendeur et montant transmis",
                recu.get("vendeur") == "KOFFI" and recu.get("montant") == 200.0, str(recu))

    verifie("acces refuse publie", evts.acces_refuse("portail", "ip=1.2.3.4", "3 essais"))
    if len(RECUS) >= 2:
        recu = RECUS[-1]
        verifie("action ACCES_REFUSE", recu.get("action") == "ACCES_REFUSE", str(recu))
        verifie("origine et motif conserves",
                "origine=portail" in (recu.get("detail") or "")
                and "3 essais" in (recu.get("detail") or ""), str(recu))

    print("== accuse de traitement ==")
    premier = evts.publier_id("CODE_VENDU", "KOFFI", 500, "accuse 1", "TEST")
    second = evts.publier_id("CODE_VENDU", "KOFFI", 500, "accuse 2", "TEST")
    verifie("un identifiant est rendu", isinstance(premier, int) and premier > 0, str(premier))
    verifie("les identifiants avancent", isinstance(second, int) and second > premier,
            f"{premier} puis {second}")
    verifie("publier reste un booleen vrai",
            evts.publier("CODE_VENDU", "KOFFI", 500, "sans accuse", "TEST") is True)
    verifie("deux evenements distincts enregistres", len(RECUS) >= 5, str(len(RECUS)))

    print("== service arrete : silence, pas d'exception ==")
    srv.shutdown()
    srv.server_close()
    verifie("publication echouee sans lever", evts.publier("ACCES_REFUSE", "", 0, "test") is False)
    verifie("aucun accuse quand le service est arrete",
            evts.publier_id("ACCES_REFUSE", "", 0, "test") is None)

    print("== entrees et sorties ==")
    core.creer_vendeur(db, "koffi", "0707", "cocody", "alain", "k@ex.com", "million wifi")
    ok, _, codes = core.generer_lot(db, "KOFFI", "MILLION_WIFI", 500, 2)
    verifie("codes generes pour le test", ok and len(codes) == 2, str(codes))
    entrees, sorties = core.synchroniser_sessions_detail(
        db, [{"user": codes[0], "address": "10.0.0.5"}, {"user": "INCONNU", "address": "10.0.0.9"}])
    verifie("une entree detectee", len(entrees) == 1, str(entrees))
    verifie("entree nominative",
            entrees[0]["vendeur"] == "KOFFI" and entrees[0]["code"] == codes[0], str(entrees))
    verifie("code inconnu ignore", all(e["code"] != "INCONNU" for e in entrees), str(entrees))
    entrees2, sorties2 = core.synchroniser_sessions_detail(db, [])
    verifie("une sortie detectee", not entrees2 and len(sorties2) == 1, f"{entrees2} {sorties2}")
    verifie("la sortie garde l'heure d'entree", bool(sorties2[0]["debut_txt"]), str(sorties2))
    verifie("l'ancienne fonction compte pareil",
            core.synchroniser_sessions(db, [{"user": codes[0], "address": "10.0.0.5"}])[0] == 1)

    print("== migration d'une base ancienne ==")
    vieille = dossier / "vieille.db"
    conn = sqlite3.connect(vieille)
    conn.execute("CREATE TABLE vendeurs (nom TEXT PRIMARY KEY, actif INTEGER DEFAULT 1, "
                 "cree_le TEXT, telephone TEXT DEFAULT '', zone TEXT DEFAULT '', "
                 "prenom TEXT DEFAULT '', email TEXT DEFAULT '', code_acces TEXT, "
                 "numero INTEGER, wifi TEXT, civilite TEXT)")
    conn.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, "
                 "vendeur TEXT, coupure INTEGER, duree TEXT, cree_le TEXT)")
    conn.execute("INSERT INTO tickets (code, vendeur, coupure, duree, cree_le) "
                 "VALUES ('MW200-ANCIEN', 'KOFFI', 200, '1 Jour', '01/11/2026')")
    conn.commit()
    conn.close()
    core.init_db(vieille)
    conn = sqlite3.connect(vieille)
    conn.row_factory = sqlite3.Row
    colonnes = {r["name"] for r in conn.execute("PRAGMA table_info(tickets)")}
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    statut = conn.execute("SELECT statut FROM tickets WHERE code = 'MW200-ANCIEN'").fetchone()
    conn.close()
    verifie("colonnes ajoutees", {"lot", "client_wifi", "statut", "utilise_le"} <= colonnes,
            str(colonnes))
    verifie("tables ajoutees", {"clients_wifi", "comptes_admin"} <= tables, str(tables))
    verifie("ancien code considere comme vendu", statut["statut"] == "vendu", str(statut))

    # monitor doit rester utilisable hors du test : on remet l'URL d'origine
    config.MONITOR_URL = f"http://127.0.0.1:{config.PORT}"
    for f in dossier.glob("*"):
        f.unlink()
    dossier.rmdir()
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
