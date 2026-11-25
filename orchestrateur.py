"""Agent Orchestrateur : surveille les autres agents et alerte en cas de panne.

Il ne pilote pas les bots (chacun est autonome) — il CONSTATE : qui ne repond plus,
quel agent est en erreur, quel bot est hors ligne. Une anomalie nouvelle = un message
dans le bot de surveillance. Aucune repetition : on ne previens qu'au changement.

    python orchestrateur.py
"""
from __future__ import annotations

import logging
import time

import httpx

import agents_sante
import config
import journal as journal_mod
import monitor
import verrou

journal_mod.configurer("orchestrateur")
log = logging.getLogger("wifi.orchestrateur")

AGENT = ("orchestrateur", "Agent Orchestrateur")
DEJA_VU: dict[str, bool] = {}
DERNIER_RELANCE: dict[str, float] = {}

# agent_id -> script a relancer si le battement est trop vieux
SURVEILLES = {
    "client": "bot_client.py",
    "surveillance": "bot_surveillance.py",
    "portail": "portail.py",
}
SEUIL_MORT = 300        # 5 min sans battement = considere mort
DELAI_RELANCE = 300     # pas plus d'une relance toutes les 5 min par agent
GRACE_DEMARRAGE = config.GRACE_DEMARRAGE   # 120 s : au demarrage a froid, un agent n'a pas encore battu
DEMARRE_A = time.time()


def relancer(agent_id: str) -> bool:
    """Redemarre un agent muet, sans fenetre, en arriere-plan."""
    import subprocess

    script = SURVEILLES.get(agent_id)
    if not script:
        return False
    maintenant = time.time()
    if maintenant - DERNIER_RELANCE.get(agent_id, 0) < DELAI_RELANCE:
        return False
    interpreteur = config.BASE / ".venv" / "Scripts" / "pythonw.exe"
    if not interpreteur.exists():
        interpreteur = config.BASE / ".venv" / "Scripts" / "python.exe"
    try:
        creation = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(interpreteur), str(config.BASE / script)],
                         cwd=str(config.BASE), creationflags=creation,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except Exception as exc:
        log.error("relance de %s impossible : %s", agent_id, exc)
        return False
    DERNIER_RELANCE[agent_id] = maintenant
    log.warning("agent %s relance (%s)", agent_id, script)
    return True


def prevenir(texte: str) -> None:
    """Message Telegram aux abonnes, via le jeton du bot de surveillance."""
    abonnes = monitor.subscribers()
    if not abonnes:
        return
    url = f"https://api.telegram.org/bot{config.TOKEN_SURVEILLANCE}/sendMessage"
    for chat_id in abonnes:
        if not monitor.budget_autoriser(f"chat:{chat_id}", 20, 3600):
            log.info("budget de messages atteint pour %s (orchestrateur)", chat_id)
            continue
        try:
            httpx.post(url, json={"chat_id": chat_id, "text": texte, "parse_mode": "HTML"},
                       timeout=8)
        except Exception as exc:
            log.debug("alerte non envoyee a %s : %s", chat_id, exc)


def analyser() -> list[tuple[str, str]]:
    """Renvoie les anomalies (cle stable, message) — sans doublon d'un tour a l'autre."""
    anomalies: list[tuple[str, str]] = []

    for agent in agents_sante.etats():
        cle = f"agent:{agent['agent_id']}"
        if agent.get("demarrage"):
            continue                    # pas encore de battement depuis ce demarrage
        non_configure = "non configur" in (agent.get("detail") or "")
        if agent.get("sante") == "inactif" and agent["agent_id"] != AGENT[0] and not non_configure:
            anomalies.append((cle, f"🔴 <b>{agent.get('nom') or agent['agent_id']}</b> ne répond plus "
                                   f"(dernier battement : {agent.get('age_s')} s)"))
        elif agent.get("sante") == "erreur":
            anomalies.append((cle, f"🟠 <b>{agent.get('nom') or agent['agent_id']}</b> signale une "
                                   f"erreur : {agent.get('detail') or 'sans détail'}"))

    for bot in monitor.bots():
        cle = f"bot:{bot['bot_id']}"
        if bot.get("demarrage"):
            continue                    # contact d'avant demarrage : rien a conclure
        if not bot["online"]:
            anomalies.append((cle, f"🔴 bot <b>{bot['name']}</b> hors ligne "
                                   f"(dernier contact : {bot['age_s']} s)"))

    return anomalies


def tour() -> None:
    anomalies = analyser()
    cles = {cle for cle, _ in anomalies}
    # Au demarrage, les battements lus viennent de la session precedente : relancer
    # ici dupliquerait un agent qui vient de demarrer et n'a pas encore battu.
    en_grace = time.time() - DEMARRE_A < GRACE_DEMARRAGE

    for cle, message in anomalies:
        if not DEJA_VU.get(cle):          # on ne previent qu'une fois par incident
            log.warning("anomalie %s : %s", cle, message)
            relance = False
            if cle.startswith("agent:") and not en_grace:
                relance = relancer(cle.split(":", 1)[1])
            # Une seule voie d'alerte : le moteur d'incidents du bot de surveillance.
            # L'orchestrateur ne previent lui-meme que si c'est la surveillance qui est
            # muette -- sinon le meme incident arriverait deux fois.
            if cle != "agent:surveillance":
                log.info("anomalie %s deleguee au moteur d'incidents", cle)
                continue
            prevenir(f"🧩 <b>Anomalie détectée</b>\n\n{message}"
                     + ("\n\n♻️ Relance automatique tentée." if relance
                        else "\n\n⏳ Démarrage en cours : pas de relance automatique."
                        if en_grace else ""))
        DEJA_VU[cle] = True

    for cle in list(DEJA_VU):             # incident resolu : on remet le compteur a zero
        if DEJA_VU[cle] and cle not in cles:
            DEJA_VU.pop(cle, None)
            log.info("incident resolu : %s", cle)

    battu = agents_sante.battre(AGENT[0], AGENT[1], "actif",
                                f"{len(anomalies)} anomalie(s) en cours")
    if not battu:
        log.warning("battement non transmis (service de surveillance injoignable)")


def main() -> None:
    # Un seul orchestrateur : deux copies relanceraient les memes briques et enverraient
    # les memes alertes en double.
    cadenas = verrou.prendre_verrou(config.BASE / "orchestrateur.lock")
    try:
        log.info("agent orchestrateur demarre (service %s)", config.MONITOR_URL)
        while True:
            try:
                tour()
            except Exception as exc:
                log.exception("tour d'orchestration en echec : %s", exc)
                agents_sante.battre(AGENT[0], AGENT[1], "erreur", str(exc)[:120])
            time.sleep(60)
    finally:
        verrou.liberer(cadenas)


if __name__ == "__main__":
    main()
