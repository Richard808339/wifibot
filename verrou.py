"""Verrou d'instance : empeche deux copies du meme bot de tourner en meme temps.

Deux process qui font getUpdates avec le meme jeton se renvoient des 409 Conflict
et les messages se perdent. Chaque bot pose donc un fichier .lock avec son pid.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

SYNCHRONIZE = 0x00100000


def _vivant(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        poignee = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    except Exception:
        return False
    if not poignee:
        return False
    ctypes.windll.kernel32.CloseHandle(poignee)
    return True


def prendre_verrou(chemin: Path) -> Path:
    """Prend le verrou ou arrete le programme si une autre instance tourne."""
    if chemin.exists():
        try:
            pid = int(chemin.read_text(encoding="utf-8").strip() or 0)
        except (ValueError, OSError):
            pid = 0
        if _vivant(pid):
            print(f"Une autre instance tourne deja (pid {pid}) — verrou {chemin}", flush=True)
            sys.exit(2)
        print(f"Verrou orphelin (pid {pid}) supprime.", flush=True)
    chemin.write_text(str(os.getpid()), encoding="utf-8")
    return chemin


def liberer(chemin: Path) -> None:
    try:
        if chemin.exists() and chemin.read_text(encoding="utf-8").strip() == str(os.getpid()):
            chemin.unlink()
    except OSError:
        pass
