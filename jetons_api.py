"""Jetons d'API nommes : creer, lister, revoquer.

Un jeton = un nom + une echeance + un PERIMETRE + des DROITS. L'empreinte PBKDF2 est
stockee, jamais le jeton : il ne s'affiche donc qu'une seule fois, a la creation.

    python jetons_api.py lister
    python jetons_api.py creer <nom> [jours] [--portee WIFI:<NOM>|ZONE:<ZONE>] [--droits ...]
    python jetons_api.py revoquer <nom>

Droits : etat, vendeurs, agents, approbations, historique, rang, zones, reinitialiser.
Sans `--droits`, le jeton est en LECTURE seule ; sans `--portee`, il voit tous les clients.
"""
from __future__ import annotations

import sys

import config
import core


def _option(argv: list[str], nom: str) -> str:
    if nom in argv:
        position = argv.index(nom)
        return argv[position + 1].strip() if position + 1 < len(argv) else ""
    return ""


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
            portee = ligne.get("portee") or "tous"
            droits = ligne.get("droits") or "lecture"
            print(f"{ligne['nom']:20} {etat:7} echeance {ligne['expire_le']}"
                  f"  portee {portee:22} droits {droits}")
        return 0
    if action == "creer":
        if len(argv) < 3:
            print("usage : python jetons_api.py creer <nom> [jours] [--portee ...] [--droits ...]")
            return 2
        nom = argv[2]
        reste = [a for a in argv[3:] if not a.startswith("--")]
        jours = reste[0] if reste else 30
        portee = _option(argv, "--portee")
        droits = _option(argv, "--droits")
        ok, msg, jeton = core.creer_jeton_api(config.DB_CLIENT, nom, jours, par="cli",
                                              portee=portee, droits=droits)
        print(("OK  " if ok else "ERR ") + msg)
        if ok:
            print(f"perimetre : {portee or 'tous les clients'} | droits : "
                  f"{droits or 'lecture seule'}")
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
