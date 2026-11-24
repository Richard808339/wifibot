"""Authentification : un mot de passe admin, des sessions par chat.

Le mot de passe n'est jamais stocke en clair (PBKDF2 sale dans .env). Un chat qui s'est
authentifie une fois est memorise dans la base (table `admins`) : il n'a pas a retaper le
mot de passe, et le role survit au redemarrage du bot.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time

ITERATIONS = 240_000
MAX_ESSAIS = 3
FENETRE = 300          # secondes


def hacher(mot_de_passe: str, sel: str | None = None) -> str:
    sel = sel or secrets.token_hex(16)
    empreinte = hashlib.pbkdf2_hmac("sha256", mot_de_passe.encode("utf-8"),
                                    bytes.fromhex(sel), ITERATIONS).hex()
    return f"pbkdf2${ITERATIONS}${sel}${empreinte}"


def verifier(mot_de_passe: str, empreinte: str) -> bool:
    if not empreinte or "pbkdf2$" not in empreinte:
        return False
    try:
        _, iterations, sel, attendu = empreinte.split("$", 3)
        calcule = hashlib.pbkdf2_hmac("sha256", mot_de_passe.encode("utf-8"),
                                      bytes.fromhex(sel), int(iterations)).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calcule, attendu)


class AntiBruteforce:
    """Trois essais par fenetre de 5 minutes et par chat."""

    def __init__(self) -> None:
        self._essais: dict[int, list[float]] = {}

    def autorise(self, chat_id: int) -> bool:
        maintenant = time.time()
        recents = [t for t in self._essais.get(chat_id, []) if maintenant - t < FENETRE]
        self._essais[chat_id] = recents
        return len(recents) < MAX_ESSAIS

    def echec(self, chat_id: int) -> int:
        self._essais.setdefault(chat_id, []).append(time.time())
        return MAX_ESSAIS - len(self._essais[chat_id])

    def reussite(self, chat_id: int) -> None:
        self._essais.pop(chat_id, None)


def init_table(db_path) -> None:
    conn = sqlite3.connect(str(db_path), timeout=10)
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS admins (chat_id INTEGER PRIMARY KEY, ajoute_le TEXT)")
    conn.close()


def est_admin(db_path, chat_id: int) -> bool:
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return conn.execute("SELECT 1 FROM admins WHERE chat_id = ?", (chat_id,)).fetchone() is not None
    finally:
        conn.close()


def promouvoir(db_path, chat_id: int) -> None:
    conn = sqlite3.connect(str(db_path), timeout=10)
    with conn:
        conn.execute("INSERT OR IGNORE INTO admins (chat_id, ajoute_le) VALUES (?, datetime('now'))", (chat_id,))
    conn.close()


def retrograder(db_path, chat_id: int) -> None:
    conn = sqlite3.connect(str(db_path), timeout=10)
    with conn:
        conn.execute("DELETE FROM admins WHERE chat_id = ?", (chat_id,))
    conn.close()
