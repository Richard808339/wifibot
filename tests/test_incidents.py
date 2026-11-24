"""Incidents : corrélation, mémoire, budget d'actions, et anti-doublon de bout en bout."""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import config  # noqa: E402
import core  # noqa: E402
import incidents  # noqa: E402
import monitor  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
SABLE = RACINE / "test_incidents_sable"          # dossier isolé : aucun script relançable
DB_CLIENT = SABLE / "client.db"
DB_MONITOR = SABLE / "monitor.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


AGENT = lambda aid, sante, age=400, detail="": {  # noqa: E731
    "agent_id": aid, "nom": aid.capitalize(), "sante": sante, "age_s": age, "detail": detail}
BOT = lambda en_ligne, age=10: {"bot_id": "MILLION_WIFI", "name": "MD", "online": en_ligne,
                                "age_s": age}


def evt(action: str, vendeur: str = "", ts: float | None = None, montant: float = 0) -> dict:
    return {"ts": time.time() if ts is None else ts, "action": action, "vendeur": vendeur,
            "montant": montant, "detail": ""}


def main() -> None:
    SABLE.mkdir(exist_ok=True)
    for f in (DB_CLIENT, DB_MONITOR):
        f.unlink(missing_ok=True)
    config.DB_CLIENT = DB_CLIENT
    monitor.DB = DB_MONITOR
    core.init_db(DB_CLIENT)
    monitor.init_db()
    core.creer_vendeur(DB_CLIENT, "kouassi", "0707", "soubré", "aristide", "k@exemple.com",
                       "million wifi", "M", tablette="TAB-014")

    print("== corrélation ==")
    rien = incidents.correler([], [], [])
    verifie("système sain = aucun incident", rien == [], str(rien))

    deux = incidents.correler([], [AGENT("client", "inactif"), AGENT("portail", "inactif")], [])
    verifie("deux agents muets = panne commune", len(deux) == 1
            and deux[0]["cle"] == "panne_commune" and deux[0]["severite"] == "haute", str(deux))
    verifie("la preuve nomme les agents", "client" in deux[0]["preuve"].lower(), deux[0]["preuve"])

    un = incidents.correler([], [AGENT("client", "inactif")], [])
    verifie("un seul muet = incident local", len(un) == 1 and un[0]["cle"] == "agent_muet:client",
            str(un))

    recent = incidents.correler([], [AGENT("client", "inactif", age=200)], [])
    verifie("200 s : le réparateur a encore sa chance, pas d'alerte", recent == [], str(recent))

    mikrotik = incidents.correler([], [AGENT("mikrotik", "inactif", detail="MIKROTIK_HOST non configuré")], [])
    verifie("mikrotik non configuré ignoré", mikrotik == [], str(mikrotik))

    erreur = incidents.correler([], [AGENT("portail", "erreur", detail="traceback")], [])
    verifie("agent en erreur = incident", erreur[0]["cle"] == "agent_erreur:portail"
            and erreur[0]["severite"] == "haute", str(erreur))

    hors = incidents.correler([], [], [BOT(False, 900)])
    verifie("bot hors ligne", hors[0]["cle"] == "bot_hors_ligne:MILLION_WIFI", str(hors))

    froid = incidents.correler([], [{"agent_id": "client", "nom": "Client", "sante": "demarrage",
                                     "age_s": 72000, "demarrage": True}],
                               [{**BOT(False, 72000), "demarrage": True}])
    verifie("battements d'avant demarrage ignores", froid == [], str(froid))

    rafale = incidents.correler([evt("VERSEMENT", "KOUASSI") for _ in range(5)], [], [])
    verifie("5 actions = rafale", any(i["cle"].startswith("rafale:VERSEMENT:KOUASSI") for i in rafale),
            str([i["cle"] for i in rafale]))
    quatre = incidents.correler([evt("VERSEMENT", "KOUASSI") for _ in range(4)], [], [])
    verifie("4 actions = pas de rafale", quatre == [], str(quatre))
    vieux = incidents.correler([evt("VERSEMENT", "KOUASSI", ts=time.time() - 3600)
                                for _ in range(6)], [], [])
    verifie("rafale hors fenêtre ignorée", vieux == [], str(vieux))

    supp = incidents.correler([evt("SUPPRESSION_DEMANDEE", "YAO"),
                               evt("SUPPRESSION_DEMANDEE", "YAO")], [], [])
    verifie("suppressions répétées", any(i["cle"] == "suppressions:YAO" for i in supp), str(supp))

    dette = incidents.correler([], [], [], [{"nom": "KONAN", "dette": 8000}])
    verifie("dette sans versement", any(i["cle"] == "impaye:KONAN" for i in dette), str(dette))
    paye = incidents.correler([evt("VERSEMENT", "KONAN", ts=time.time() - 86400)], [], [],
                              [{"nom": "KONAN", "dette": 8000}])
    verifie("versement récent = pas d'impayé", paye == [], str(paye))
    petite = incidents.correler([], [], [], [{"nom": "KONAN", "dette": 100}])
    verifie("petite dette ignorée", petite == [], str(petite))

    melange = incidents.correler([evt("VERSEMENT", "KOUASSI") for _ in range(5)],
                                 [AGENT("client", "inactif"), AGENT("portail", "inactif")],
                                 [BOT(False)])
    verifie("tri par gravité", [i["severite"] for i in melange] == sorted(
        [i["severite"] for i in melange], key=lambda s: {"haute": 0, "moyenne": 1}.get(s, 9)),
        str([i["severite"] for i in melange]))

    print("== mémoire des incidents ==")
    item = {"cle": "impaye:KONAN", "cause": "Dette sans versement", "severite": "moyenne",
            "cible": "KONAN", "preuve": "8 000 F dus"}
    premier = monitor.incident_upsert(**item)
    verifie("premier passage = nouveau", premier["nouveau"] and premier["occurrences"] == 1,
            str(premier))
    second = monitor.incident_upsert(**item)
    verifie("deuxième passage = mémoire, pas d'alerte", not second["nouveau"]
            and second["occurrences"] == 2, str(second))
    verifie("date de première vue conservée",
            abs(second["premiere_ts"] - premier["premiere_ts"]) < 1e-6)

    aggrave = monitor.incident_upsert(**{**item, "severite": "haute"})
    verifie("aggravation signalée", aggrave["escalade"] and not aggrave["nouveau"], str(aggrave))

    verifie("clôture manuelle", monitor.incident_cloturer("impaye:KONAN"))
    ferme = monitor.incident_upsert(**item)
    verifie("clôturé = silence, pas de réouverture", not ferme["nouveau"]
            and ferme["statut"] == "clos", str(ferme))
    apres = monitor.incident_upsert(**item, maintenant=time.time() + monitor.DUREE_SILENCE + 10)
    verifie("réouverture après 24 h de silence", apres["nouveau"], str(apres))

    monitor.incident_upsert(cle="agent_muet:client", cause="Agent muet", severite="moyenne",
                            cible="Client", preuve="muet")
    verifie("incident ouvert listé", any(i["cle"] == "agent_muet:client"
                                         for i in monitor.incidents("ouvert")))
    time.sleep(0.05)
    fermes = monitor.incidents_fermer_absents([], delai=0)
    verifie("fermeture automatique faute de signal", fermes >= 1, str(fermes))
    verifie("l'historique garde la trace", any(i["cle"] == "agent_muet:client"
                                               for i in monitor.incidents_historique(10)))

    print("== budget d'actions ==")
    cle = "test:budget"
    accords = [monitor.budget_autoriser(cle, 3, 3600) for _ in range(4)]
    verifie("3 autorisations puis refus", accords == [True, True, True, False], str(accords))
    verifie("compteur visible", any(e["cle"] == cle and e["compte"] == 3
                                    for e in monitor.budget_etat()))
    verifie("autre clé indépendante", monitor.budget_autoriser("test:autre", 3, 3600))
    verifie("remise à zéro après la fenêtre",
            monitor.budget_autoriser(cle, 3, 3600, maintenant=time.time() + 3601))

    print("== anti-doublon de bout en bout (sans Telegram) ==")
    import bot_surveillance

    class FauxBot:
        def __init__(self):
            self.envoyes = []

        async def send_message(self, chat_id, texte, parse_mode=None):
            self.envoyes.append((chat_id, texte))

    class FauxApp:
        def __init__(self):
            self.bot = FauxBot()

    monitor.DB = DB_MONITOR
    monitor.DEMARRE_A = time.time() - 10 * 3600   # service deja en route : pas de grace
    monitor.abonner(4242)
    monitor.upsert_agent("client", "Agent Client", "inactif", "")
    monitor.upsert_agent("portail", "Agent Portail", "inactif", "")
    conn = monitor.connect()               # muets depuis 10 min : au-delà du réparateur
    with conn:
        conn.execute("UPDATE agents SET dernier_ts = ?", (time.time() - 600,))
    conn.close()
    for _ in range(6):
        monitor.ajouter_evenement("MILLION_WIFI", "VERSEMENT", "KOUASSI", 500)

    app = FauxApp()
    asyncio.run(bot_surveillance.veiller_incidents(app))
    premier_tour = len(app.bot.envoyes)
    verifie("premier tour : incidents signalés", premier_tour >= 1, str(premier_tour))
    verifie("panne commune prioritaire",
            any("Panne commune" in texte for _, texte in app.bot.envoyes),
            str([t[:40] for _, t in app.bot.envoyes]))
    verifie("un seul message par cause", len({texte for _, texte in app.bot.envoyes}) == premier_tour)

    for _ in range(6):
        asyncio.run(bot_surveillance.veiller_incidents(app))
    verifie("aucun doublon sur sept tours", len(app.bot.envoyes) <= premier_tour + 2,
            str(len(app.bot.envoyes)))

    ouverts = monitor.incidents("ouvert")
    verifie("incidents mémorisés", len(ouverts) >= 2, str([i["cle"] for i in ouverts]))
    verifie("occurrences accumulées", all(i["occurrences"] >= 2 for i in ouverts),
            str([(i["cle"], i["occurrences"]) for i in ouverts]))

    print("== action proposée depuis un incident ==")
    import bot_surveillance as bs

    muet = {"cle": "agent_muet:portail", "cause": "Agent muet", "cible": "Portail",
            "preuve": "muet depuis 6 min", "severite": "moyenne"}
    verifie("relance proposée pour un agent muet",
            bs.propositions(muet) == [("Relancer portail.py", "RELANCER_AGENT", "portail.py")],
            str(bs.propositions(muet)))
    panne = {"cle": "panne_commune", "cause": "Panne commune probable",
             "cible": "Client, Portail", "preuve": "2 muets", "severite": "haute"}
    props = bs.propositions(panne)
    verifie("panne commune = trois relances possibles",
            len(props) == 3 and all(p[1] == "RELANCER_AGENT" for p in props), str(props))
    impaye = {"cle": "impaye:KOUASSI", "cause": "Dette sans versement", "cible": "KOUASSI",
              "preuve": "8 000 F dus", "severite": "moyenne"}
    verifie("impayé = prévenir le vendeur",
            bs.propositions(impaye) == [("Prévenir le vendeur", "CONTACTER_VENDEUR", "KOUASSI")],
            str(bs.propositions(impaye)))
    verifie("aucune proposition inventée pour une cause inconnue",
            bs.propositions({"cle": "bizarre", "cause": "?", "cible": "", "preuve": "",
                             "severite": "basse"}) == [])
    clavier_detail = bs.clavier_incident_detail(muet)
    verifie("bouton « Proposer une action » présent",
            any(b.callback_data.startswith("inc:act:") for ligne_ in clavier_detail.inline_keyboard
                for b in ligne_))
    clavier_prop = bs.clavier_propositions(panne)
    verifie("callbacks de proposition sous 64 octets",
            all(len(b.callback_data.encode()) <= 64 for ligne_ in clavier_prop.inline_keyboard
                for b in ligne_), str([b.callback_data for l in clavier_prop.inline_keyboard for b in l]))
    verifie("la proposition annonce la validation humaine",
            "rien ne s'exécute" in bs.texte_propositions(impaye).lower())

    print("== approbation : relance et message ==")
    verifie("script hors liste refusé", core.relancer_script(DB_CLIENT, "evil.py")[0] is False)
    verifie("script absent du dossier refusé",
            core.relancer_script(DB_CLIENT, "bot_client.py")[0] is False,
            str(core.relancer_script(DB_CLIENT, "bot_client.py")))

    ident = core.creer_approbation(DB_CLIENT, "RELANCER_AGENT", "bot_client.py",
                                   "test incident", "bot_client.py")
    ok, _, ligne = core.decider_approbation(DB_CLIENT, ident, True, 1)
    verifie("demande de relance enregistrée", ok and ligne["action"] == "RELANCER_AGENT")
    applique, detail = core.appliquer_approbation(DB_CLIENT, ligne)
    verifie("relance refusée proprement hors production", applique is False and detail, detail)

    conn = core.connect(DB_CLIENT)
    with conn:
        conn.execute("INSERT OR REPLACE INTO acces_client (chat_id, vendeur, ajoute_le) "
                     "VALUES (?, ?, '')", (777, "KOUASSI"))
    conn.close()
    verifie("chat du vendeur retrouvé", core.chats_du_vendeur(DB_CLIENT, "KOUASSI") == [777])

    ident = core.creer_approbation(DB_CLIENT, "CONTACTER_VENDEUR", "KOUASSI", "test",
                                   bs.MESSAGE_VENDEUR)
    ok, _, ligne = core.decider_approbation(DB_CLIENT, ident, True, 1)
    applique, detail = core.appliquer_approbation(DB_CLIENT, ligne)
    verifie("message non exécuté en base (c'est le bot qui envoie)",
            applique is False and "bot" in detail.lower(), detail)

    print("== rendu Telegram ==")
    texte = bot_surveillance.texte_incidents(ouverts)
    verifie("liste des incidents", "Incidents ouverts" in texte and "occurrence" in texte, texte[:80])
    vide = bot_surveillance.texte_incidents([])
    verifie("état vide explicite", "Aucun incident ouvert" in vide)
    clavier = bot_surveillance.clavier_incidents(ouverts)
    callbacks = [b.callback_data for ligne in clavier.inline_keyboard for b in ligne]
    verifie("bouton de clôture présent", any(c.startswith("inc:clos:") for c in callbacks), str(callbacks))
    verifie("callbacks sous 64 octets", all(len(c.encode()) <= 64 for c in callbacks
                                            if c), str([c for c in callbacks if len(c.encode()) > 64]))
    budget = bot_surveillance.texte_budget()
    verifie("budget affiché", "Budget d'actions" in budget and "alerte:" in budget, budget[:80])
    verifie("alerte formatée", "Nouvel incident" in bot_surveillance.texte_incident(
        {"cle": "x", "cause": "Test", "cible": "K", "preuve": "p", "severite": "haute"},
        {"nouveau": True, "occurrences": 1}))

    import shutil
    shutil.rmtree(SABLE, ignore_errors=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
