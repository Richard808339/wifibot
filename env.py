"""Chargement minimal d'un fichier .env (KEY=VALUE), sans dependance externe.

Partage par config.py (jetons) et core.py (cle de chiffrement des identifiants) :
la cle doit etre la meme quel que soit le module importe en premier.
Les variables deja presentes dans l'environnement gardent la priorite.
"""
from __future__ import annotations

import os
from pathlib import Path


def charger(fichier: Path) -> None:
    if not fichier.exists():
        return
    for ligne in fichier.read_text(encoding="utf-8", errors="ignore").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, valeur = ligne.split("=", 1)
        cle = cle.strip()
        valeur = valeur.strip().strip('"').strip("'")
        if cle and cle not in os.environ:
            os.environ[cle] = valeur
