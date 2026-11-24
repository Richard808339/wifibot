"""Jetons d'API nommes : creer, lister, revoquer.

Un jeton = un nom + une echeance. L'empreinte PBKDF2 est stockee, jamais le jeton :
il ne s'affiche donc qu'une seule fois, a la creation. Un jeton expire ou revoque
n'ouvre plus /api/*, sans redemarrage du portail.

    python jetons_api.py lister
    python jetons_api.py creer <nom> [jours]      (30 jours par defaut)
    python jetons_api.py revoquer <nom>
"""
from __future__ import annotations

import sys

import config
import core


def main(argv: list[str]) -> int:
    action = (argv[1] if len(argv) > 1 else "").strip().lower()
    if action in ("", "aide", "help", "-h", "--help"):
        print(__doc__.strip())
        return 0
    if action == "lister":
        lignes = core.jetons_api(config.DB_CLIENT)
        if not lignes:
            print("aucun jeton nomme (seul PORTAL_API_TOKEN du .env est actif)")
            return 0
        for ligne in lignes:
            etat = "actif" if ligne["actif"] else "EXPIRE"
            print(f"{ligne['nom']:20} {etat:7} echeance {ligne['expire_le']}"
                  f"  cree le {ligne['cree_le'] or '—'}")
        return 0
    if action == "creer":
        if len(argv) < 3:
            print("usage : python jetons_api.py creer <nom> [jours]")
            return 2
        jours = argv[3] if len(argv) > 3 else 30
        ok, msg, jeton = core.creer_jeton_api(config.DB_CLIENT, argv[2], jours, par="cli")
        print(("OK  " if ok else "ERR ") + msg)
        if ok:
            print("\nJeton (a copier maintenant, il ne sera plus affiche) :\n")
            print("    " + jeton)
            print("\nEn-tete attendu : X-Api-Token: <jeton>")
        return 0 if ok else 1
    if action == "revoquer":
        if len(argv) < 3:
            print("usage : python jetons_api.py revoquer <nom>")
            return 2
        fait = core.revoquer_jeton_api(config.DB_CLIENT, argv[2])
        print("revoque" if fait else "aucun jeton de ce nom")
        return 0 if fait else 1
    print(f"action inconnue : {action}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
