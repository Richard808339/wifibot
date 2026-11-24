#!/usr/bin/env python3
"""Genere le hachage d'un mot de passe admin pour .env / wifibot.env.

    python deploy/mot_de_passe.py "MonMotDePasse"
    -> ADMIN_PASSWORD_HASH=pbkdf2$240000$<sel>$<empreinte>

Le mot de passe en clair n'est ecrit nulle part : seule l'empreinte PBKDF2 salee est stockee.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import auth  # noqa: E402


def principal() -> int:
    if len(sys.argv) > 1:
        mdp = sys.argv[1]
    else:
        mdp = getpass.getpass("Mot de passe admin : ")
        if mdp != getpass.getpass("Confirme : "):
            print("Les deux saisies diffèrent.")
            return 1
    if len(mdp) < 10:
        print("Refusé : 10 caractères minimum.")
        return 1
    print(f"ADMIN_PASSWORD_HASH={auth.hacher(mdp)}")
    print("\nColle cette ligne dans .env (Windows) ou /etc/wifibot/wifibot.env (VPS).")
    return 0


if __name__ == "__main__":
    raise SystemExit(principal())
