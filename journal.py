"""Journalisation fichier + console (utile quand le bot tourne sans fenetre).

Les jetons Telegram passent dans les URL appelées : sans filtre, httpx les écrit
en clair dans les journaux. On les masque à l'écriture.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

import config

# un jeton Telegram : identifiant "1234567890:" suivi d'une longue suite de caracteres
# (pas de \b au debut : le jeton suit "bot" dans l'URL, deux caracteres de mot)
_JETON = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")


class MasqueJetons(logging.Filter):
    """Remplace tout jeton Telegram par <jeton> avant écriture."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            texte = record.getMessage()
        except Exception:               # message% cassé : on ne bloque pas la ligne
            return True
        propre = _JETON.sub("<jeton>", texte)
        if propre != texte:
            record.msg, record.args = propre, None
        return True


def configurer(nom: str) -> None:
    # WIFIBOT_LOG_DIR : les tests ecrivent leurs journaux a part, sans polluer logs/
    dossier = Path(os.environ["WIFIBOT_LOG_DIR"]) if os.environ.get("WIFIBOT_LOG_DIR") \
        else config.BASE / "logs"
    dossier.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    if racine.handlers:            # deja configure (module importe par un autre bot)
        return
    for h in list(racine.handlers):
        racine.removeHandler(h)

    masque = MasqueJetons()
    fichier = logging.FileHandler(dossier / f"{nom}.log", encoding="utf-8")
    fichier.setFormatter(fmt)
    fichier.addFilter(masque)
    racine.addHandler(fichier)

    if sys.stdout is not None:          # pythonw: stdout absent, on ne plante pas
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        console.addFilter(masque)
        racine.addHandler(console)
