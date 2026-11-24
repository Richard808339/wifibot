"""Agents : battements, sante Actif/Inactif/Erreur, detection par l'orchestrateur."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

import agents_sante  # noqa: E402
import config  # noqa: E402
import incidents  # noqa: E402
import monitor  # noqa: E402
import orchestrateur  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_agents_monitor.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    DB.unlink(missing_ok=True)
    monitor.DB = DB
    monitor.init_db()

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), monitor.Handler)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    config.MONITOR_URL = f"http://127.0.0.1:{serveur.server_address[1]}"

    print("== battement d'agent ==")
    verifie("battement accepte", agents_sante.battre("client", "Agent Client", "actif", "3 vendeurs"))
    verifie("battement sans id refuse", httpx.post(config.MONITOR_URL + "/agent", json={}, timeout=5
                                                   ).status_code == 400)
    etats = agents_sante.etats()
    verifie("agent liste", len(etats) == 1 and etats[0]["nom"] == "Agent Client", str(etats))
    verifie("sante actif", etats[0]["sante"] == "actif", str(etats[0]))
    verifie("detail conserve", etats[0]["detail"] == "3 vendeurs", str(etats[0]))

    print("== demarrage a froid : un ancien battement n'est pas une panne ==")
    monitor.DEMARRE_A = time.time()
    conn = monitor.connect()
    with conn:
        conn.execute("UPDATE agents SET dernier_ts = ? WHERE agent_id = 'client'",
                     (time.time() - 20 * 3600,))
    conn.close()
    froid = agents_sante.etats()[0]
    verifie("battement d'hier = demarrage, pas inactif", froid["sante"] == "demarrage", str(froid))
    verifie("le drapeau demarrage est expose", froid.get("demarrage") is True, str(froid))
    verifie("aucune alerte au demarrage", orchestrateur.analyser() == [], str(orchestrateur.analyser()))
    verifie("aucun incident au demarrage",
            incidents.correler([], agents_sante.etats(), monitor.bots()) == [], "")

    print("== agent muet = inactif ==")
    monitor.DEMARRE_A = time.time() - 10 * 3600
    conn = monitor.connect()
    with conn:
        conn.execute("UPDATE agents SET dernier_ts = ? WHERE agent_id = 'client'", (time.time() - 600,))
    conn.close()
    etats = agents_sante.etats()
    verifie("sante inactif", etats[0]["sante"] == "inactif", str(etats[0]))

    print("== agent en erreur ==")
    agents_sante.battre("mikrotik", "Agent MikroTik", "erreur", "routeur injoignable")
    etats = {a["agent_id"]: a for a in agents_sante.etats()}
    verifie("erreur signalee", etats["mikrotik"]["sante"] == "erreur", str(etats["mikrotik"]))
    verifie("detail d'erreur", "injoignable" in etats["mikrotik"]["detail"])

    print("== orchestrateur : detection ==")
    anomalies = dict(orchestrateur.analyser())
    verifie("agent muet detecte", "agent:client" in anomalies, str(list(anomalies)))
    verifie("agent en erreur detecte", "agent:mikrotik" in anomalies, str(list(anomalies)))
    verifie("agent sain ignore", not any(k.startswith("agent:portail") for k in anomalies))
    verifie("message lisible", "ne répond plus" in anomalies["agent:client"], anomalies["agent:client"])

    print("== orchestrateur : une seule voie d'alerte ==")
    orchestrateur.DEJA_VU.clear()
    envoyes: list[str] = []
    orchestrateur.prevenir = lambda texte: envoyes.append(texte)
    orchestrateur.tour()
    orchestrateur.tour()
    verifie("les anomalies ordinaires sont déléguées au moteur d'incidents",
            envoyes == [], str(envoyes))

    # si la surveillance elle-même se tait, personne d'autre ne peut alerter
    agents_sante.battre("surveillance", "Agent Surveillance", "actif", "")
    conn = monitor.connect()
    with conn:
        conn.execute("UPDATE agents SET dernier_ts = ? WHERE agent_id = 'surveillance'",
                     (time.time() - 600,))
    conn.close()
    orchestrateur.DEJA_VU.clear()
    orchestrateur.tour()
    premier = len(envoyes)
    orchestrateur.tour()
    verifie("surveillance muette = une alerte, pas deux",
            premier == 1 and len(envoyes) == 1, f"{premier} puis {len(envoyes)}")
    agents_sante.battre("surveillance", "Agent Surveillance", "actif", "")
    orchestrateur.DEJA_VU.clear()

    print("== relance automatique ==")
    orchestrateur.DEJA_VU.clear()
    orchestrateur.DERNIER_RELANCE.clear()
    relances: list[str] = []
    relancer_original = orchestrateur.relancer
    orchestrateur.prevenir = lambda texte: None
    orchestrateur.relancer = lambda agent_id: (relances.append(agent_id), True)[1]

    # au demarrage, la fenetre de grace interdit toute relance : les battements lus
    # viennent de la session precedente et l'agent vient peut-etre de demarrer
    orchestrateur.tour()
    verifie("aucune relance pendant la fenetre de grace", relances == [], str(relances))
    orchestrateur.DEJA_VU.clear()

    orchestrateur.DEMARRE_A = time.time() - orchestrateur.GRACE_DEMARRAGE - 1
    orchestrateur.tour()
    verifie("agents muets relances apres la grace", set(relances) == {"client", "mikrotik"},
            str(relances))
    verifie("aucune relance des agents sains", "portail" not in relances, str(relances))
    orchestrateur.DEJA_VU.clear()
    orchestrateur.relancer = relancer_original
    verifie("agent inconnu non relance", orchestrateur.relancer("inconnu") is False)

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
