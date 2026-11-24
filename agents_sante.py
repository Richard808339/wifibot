"""Battement d'agent : trois lignes pour dire \"je tourne encore\".

Chaque brique (bot client, bot surveillance, portail, mikrotik, orchestrateur) appelle
battre() au moins une fois par minute. Le service de surveillance en deduit Actif /
Inactif / Erreur, sans que personne ait a interroger les processus.
"""
from __future__ import annotations

import logging

import httpx

import config

log = logging.getLogger("wifi.agents")


def battre(agent_id: str, nom: str, etat: str = "actif", detail: str = "") -> bool:
    try:
        reponse = httpx.post(f"{config.MONITOR_URL}/agent",
                             json={"agent_id": agent_id, "nom": nom, "etat": etat, "detail": detail},
                             timeout=3)
        return reponse.status_code == 200
    except Exception as exc:            # le service peut redemarrer : on ne casse jamais le bot
        log.debug("battement %s impossible : %s", agent_id, exc)
        return False


def etats() -> list[dict]:
    try:
        reponse = httpx.get(f"{config.MONITOR_URL}/agents", timeout=3)
        if reponse.status_code == 200:
            return reponse.json().get("agents", [])
    except Exception as exc:
        log.debug("etats agents indisponibles : %s", exc)
    return []
