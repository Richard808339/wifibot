"""Commandes d'agent du bot de surveillance : lecture par API et reset sous approbation.

Ce que le test prouve :
  - /rang et /zones lisent l'API avec le jeton d'agent (aucun acces direct a la base) ;
  - /reset ne cree qu'une DEMANDE : le mot de passe reste valable tant qu'un humain n'a
    pas validé, et aucune demande en double n'est empilée ;
  - la décision n'est permise qu'à un administrateur pour REINITIALISER_CLIENT ;
  - après validation, l'API rend un lien à usage unique ; le mot de passe ne change qu'à
    l'ouverture du lien (le bot ne le voit jamais) ;
  - un refus ne change rien, et une demande ne se décide qu'une fois.
"""
from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import asyncio  # noqa: E402

import httpx  # noqa: E402

import agent_api  # noqa: E402
import bot_surveillance  # noqa: E402
import config  # noqa: E402
import core  # noqa: E402
import monitor  # noqa: E402
import portail  # noqa: E402
import ui  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_bot_agents.db"
DB_MONITOR = RACINE / "test_bot_agents_monitor.db"
CHAT_ADMIN = 4242


class FauxBot:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, texte: str, **options) -> None:
        self.messages.append((chat_id, texte))


class FauxQuery:
    def __init__(self, data: str) -> None:
        self.data = data
        self.texte, self.clavier = "", None

    async def answer(self) -> None:
        pass

    async def edit_message_text(self, texte, reply_markup=None, parse_mode=None) -> None:
        self.texte, self.clavier = texte, reply_markup


class FauxMessage:
    def __init__(self, texte: str = "") -> None:
        self.text = texte
        self.texte, self.clavier = "", None

    async def reply_text(self, texte, reply_markup=None, parse_mode=None) -> None:
        self.texte, self.clavier = texte, reply_markup


class FauxUpdate:
    def __init__(self, data: str | None = None, texte: str | None = None) -> None:
        self.callback_query = FauxQuery(data) if data else None
        self.message = FauxMessage(texte or "")
        self.effective_chat = type("C", (), {"id": CHAT_ADMIN})()
        self.effective_user = type("U", (), {"id": 999})()


class FauxContext:
    def __init__(self, args: list[str] | None = None) -> None:
        self.args = args or []
        self.bot = FauxBot()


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
    core.creer_vendeur(DB, "kouassi", telephone="0707070707", zone="Soubre", prenom="alain",
                       nom_wifi="WIFI_A", tablette="TAB-A", mot_de_passe="HotspotA2026")
    core.definir_client_wifi(DB, "WIFI_A", "SOUBRE", "cisse", "nouffou", "Monsieur",
                             telephone="0700000001")
    core.creer_vendeur(DB, "yao", telephone="0101010101", zone="Cocody", prenom="paul",
                       nom_wifi="WIFI_B", tablette="TAB-B")
    core.definir_client_wifi(DB, "WIFI_B", "COCODY", "gabayoko", "odmp", "Monsieur",
                             telephone="0100000002")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "SecretA2026", par="test")
    core.definir_mot_de_passe_client(DB, "WIFI_B", "SecretB2026", par="test")
    core.attribuer_lot(DB, "KOUASSI", 500, 5)
    core.creer_tickets(DB, "KOUASSI", 500, 2)
    core.MAX_DEMANDES_HEURE = 50
    core.MAX_DEMANDES_IP_HEURE = 50

    ok, msg, jeton = core.creer_jeton_api(DB, "bot_surveillance", 5, par="test",
                                          droits="rang,zones,reinitialiser")
    assert ok, msg

    portail.DB_CLIENT = DB
    portail.API_TOKEN = ""
    portail.LIMITEUR = portail.Limiteur()
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()
    config.DB_CLIENT = DB
    config.AGENT_TOKEN = jeton

    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    config.PORTAL_URL = base
    config.PORTAL_API_URL = base      # agent_api appelle l'API, pas les liens clients
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=10)

    print("== lecture par l'API (rang, zones) ==")
    donnees = agent_api.rang()
    verifie("rang : deux clients", len(donnees["classement_clients"]) == 2, str(donnees)[:120])
    verifie("rang : vendeur KOUASSI classe", any(v["vendeur"] == "KOUASSI"
            for v in donnees["classement_vendeurs"]), str(donnees["classement_vendeurs"])[:120])
    zones = agent_api.zones()["zones"]
    verifie("zones : SOUBRE et COCODY", set(zones) == {"SOUBRE", "COCODY"}, str(zones))
    texte = bot_surveillance.texte_rang(donnees)
    verifie("message rang lisible", "Classement" in texte and "KOUASSI" in texte, texte[:120])
    verifie("message zones lisible", "SOUBRE" in bot_surveillance.texte_zones({"zones": zones}), "")

    print("== jeton absent ou faux : refus explicite ==")
    config.AGENT_TOKEN = ""
    try:
        agent_api.rang()
        verifie("sans jeton : erreur", False, "aucune erreur")
    except agent_api.ErreurAgent as exc:
        verifie("sans jeton : erreur", "jeton" in str(exc), str(exc))
    config.AGENT_TOKEN = "faux-jeton"
    try:
        agent_api.rang()
        verifie("jeton faux : erreur", False, "aucune erreur")
    except agent_api.ErreurAgent as exc:
        verifie("jeton faux : erreur", "refuse" in str(exc), str(exc))
    config.AGENT_TOKEN = jeton

    print("== /reset ne cree qu'une demande ==")
    ok, message, _ = bot_surveillance.preparer_reset("WIFI_INCONNU", CHAT_ADMIN)
    verifie("client inconnu refuse", not ok and "inconnu" in message, message)
    ok, message, ident = bot_surveillance.preparer_reset("WIFI_A", CHAT_ADMIN)
    verifie("demande creee", ok and bool(ident), message)
    assert ident is not None, message
    ligne = core.approbation(DB, ident)
    verifie("ligne en attente", ligne and ligne["statut"] == "en_attente"
            and ligne["action"] == "REINITIALISER_CLIENT", str(ligne)[:150])
    verifie("mot de passe inchange avant validation",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")
    ok2, message2, ident2 = bot_surveillance.preparer_reset("WIFI_A", CHAT_ADMIN)
    verifie("pas de doublon", ok2 and ident2 == ident
            and len([a for a in core.approbations(DB)
                     if a["action"] == "REINITIALISER_CLIENT"]) == 1, message2)

    print("== qui peut decider ==")
    verifie("non-admin refuse sur un reset",
            not bot_surveillance.decision_autorisee(ligne, False), "")
    verifie("admin autorise", bot_surveillance.decision_autorisee(ligne, True), "")
    verifie("non-admin autorise sur une autre action",
            bot_surveillance.decision_autorisee({"action": "RELANCER_AGENT"}, False), "")

    print("== refus : rien ne change ==")
    ok, message, _ = core.decider_approbation(DB, ident, False, CHAT_ADMIN)
    verifie("refus enregistre", ok and core.approbation(DB, ident)["statut"] == "refuse", message)
    verifie("mot de passe toujours valable",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")
    verifie("aucun lien cree", not core.demandes_reinit(DB), "")

    print("== validation : le lien nait apres le ✅, pas avant ==")
    ok, message, ident = bot_surveillance.preparer_reset("WIFI_A", CHAT_ADMIN)
    assert ok and ident is not None, message
    verifie("aucun lien avant la decision", not core.demandes_reinit(DB), "")
    ok, message, ligne = core.decider_approbation(DB, ident, True, CHAT_ADMIN)
    assert ok and ligne is not None, message
    verifie("validation enregistree", ok and core.approbation(DB, ident)["statut"] == "valide", message)
    verifie("decider deux fois refuse",
            core.decider_approbation(DB, ident, True, CHAT_ADMIN)[0] is False, "")
    applique, detail = agent_api.appliquer_reinitialisation(ligne)
    verifie("application acceptee", applique, detail)
    trouve = re.search(r"/client/reinit/([A-Za-z0-9_-]{20,})", detail)
    verifie("lien rendu", bool(trouve), detail[:120])
    verifie("detail sans mot de passe", "SecretA2026" not in detail and "mot_de_passe" not in detail, "")
    verifie("mot de passe encore valable avant usage du lien",
            core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")

    if trouve:
        chemin = "/client/reinit/" + trouve.group(1)
        r = client.get(chemin)
        verifie("lien ouvrable", r.status_code == 200, str(r.status_code))
        r = client.post(chemin, data={"mdp": "NouveauA2026", "mdp2": "NouveauA2026"})
        verifie("nouveau mot de passe enregistre", r.status_code == 302, str(r.status_code))
        verifie("ancien mot de passe refuse",
                not core.verifier_mot_de_passe_client(DB, "WIFI_A", "SecretA2026"), "")
        verifie("nouveau mot de passe valable",
                core.verifier_mot_de_passe_client(DB, "WIFI_A", "NouveauA2026"), "")
        verifie("lien a usage unique", client.get(chemin).status_code == 410, "")

    print("== menu et routes ==")
    clavier = ui.menu_principal("MILLION_WIFI", True)
    callbacks = [b.callback_data for ligne_kb in clavier.inline_keyboard for b in ligne_kb]
    verifie("menu : rang et zones", "ag:rang" in callbacks and "ag:zones" in callbacks, str(callbacks))
    verifie("menu : reinitialiser", "reset:demander" in callbacks, str(callbacks))

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
