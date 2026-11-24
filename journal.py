"""Journalisation fichier + console (utile quand le bot tourne sans fenetre).

Les jetons Telegram passent dans les URL appelées : sans filtre, httpx les écrit
en clair dans les journaux. On les masque à l'écriture.

Un demarrage = un journal neuf : l'ancien est renomme avec sa date avant d'ouvrir le
nouveau. Sans cela, une erreur d'il y a cinq jours reste en tete du fichier et fait
croire que le bot est casse alors qu'il tourne.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import config

# un jeton Telegram : identifiant "1234567890:" suivi d'une longue suite de caracteres
# (pas de \b au debut : le jeton suit "bot" dans l'URL, deux caracteres de mot)
_JETON = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")

# une archive produite par archiver() : "<nom>.<AAAAMMJJ-HHMMSS>[-n].log"
_ARCHIVE = re.compile(r"^(?P<nom>[A-Za-z0-9_-]+)\.(?P<quand>\d{8}-\d{6})(?:-\d+)?\.log$")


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


def archiver(dossier: Path, nom: str) -> Path | None:
    """Renomme `nom.log` en `nom.<date>.log` avant d'ouvrir un journal neuf.

    Renvoie le chemin de l'archive, ou None si le journal etait absent ou vide.
    Le contenu n'est jamais supprime : il reste lisible sous son nom date.
    """
    fichier = dossier / f"{nom}.log"
    try:
        if not fichier.exists() or fichier.stat().st_size == 0:
            return None
        quand = datetime.fromtimestamp(fichier.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
    except OSError:                      # fichier tenu par un autre processus : on n'y touche pas
        return None
    cible = dossier / f"{nom}.{quand}.log"
    n = 1
    while cible.exists():
        cible = dossier / f"{nom}.{quand}-{n}.log"
        n += 1
    try:
        fichier.rename(cible)
    except OSError:                      # verrou Windows : on continue sur le journal du moment
        return None
    return cible


def purger(dossier: Path, jours: int = 7,
           maintenant: datetime | None = None) -> list[Path]:
    """Supprime les archives de plus de `jours` jours. Le journal actif n'est jamais touché.

    La date retenue est celle du NOM de l'archive (le moment où elle a été créée), pas sa
    date de modification : un journal du 19/11 archivé aujourd'hui est récent pour la purge.
    Seuls les noms produits par `archiver()` sont concernés — un fichier quelconque en .log
    reste en place. `jours <= 0` = ne purge rien (on garde tout).
    """
    if jours <= 0 or not dossier.is_dir():
        return []
    limite = (maintenant or datetime.now()) - timedelta(days=jours)
    supprimes = []
    for fichier in dossier.iterdir():
        trouve = _ARCHIVE.match(fichier.name)
        if not trouve or not fichier.is_file():
            continue
        try:
            quand = datetime.strptime(trouve.group("quand"), "%Y%m%d-%H%M%S")
        except ValueError:
            continue
        if quand >= limite:
            continue
        try:
            fichier.unlink()
            supprimes.append(fichier)
        except OSError:                      # fichier tenu par un autre processus : on laisse
            continue
    return supprimes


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

    supprimees = []
    if not os.environ.get("WIFIBOT_LOG_DIR"):
        archiver(dossier, nom)     # les tests gardent leur journal, la prod repart a zero
        supprimees = purger(dossier, config.JOURNAL_JOURS)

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

    if supprimees:                      # dit ce qui a disparu, jamais en silence
        logging.getLogger("journal").info(
            "purge des journaux : %s archive(s) de plus de %s jour(s) supprimee(s)",
            len(supprimees), config.JOURNAL_JOURS)
