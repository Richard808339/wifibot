"""Scellement des journaux : détecter une modification ultérieure de logs/.

Les journaux sont des fichiers locaux : un compte Windows ayant accès au dossier peut les
réécrire. On ne peut pas l'empêcher sans destination externe, mais on peut le **détecter** :
on calcule l'empreinte de chaque journal, on en fait une signature HMAC, et on la garde dans
la base de surveillance (autre fichier, autre accès). Toute retouche d'un journal postérieur
au scellement apparaît à la vérification.

    python scellement.py sceller      # a lancer une fois par jour (tache planifiee)
    python scellement.py verifier     # 0 = intact, 1 = modification detectee
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import config

ACTION = "SCELLEMENT_JOURNAUX"


def _cle() -> bytes:
    secret = os.environ.get("PORTAL_SECRET") or os.environ.get("ADMIN_PASSWORD_HASH") \
        or "wifibot-dev"
    return hashlib.sha256(("wifibot|scellement|" + secret).encode()).digest()


def empreinte_journaux(dossier: Path) -> dict[str, str]:
    """Empreinte sha256 de chaque fichier .log du dossier, triee par nom."""
    empreintes = {}
    for fichier in sorted(dossier.glob("*.log")):
        try:
            empreintes[fichier.name] = hashlib.sha256(fichier.read_bytes()).hexdigest()
        except OSError:
            continue
    return empreintes


def signature(empreintes: dict[str, str]) -> str:
    """HMAC de la liste « nom:empreinte » : scelle l'ensemble, pas seulement chaque fichier."""
    charge = "|".join(f"{nom}:{empreintes[nom]}" for nom in sorted(empreintes))
    return hmac.new(_cle(), charge.encode(), hashlib.sha256).hexdigest()


def sceller(dossier: Path, db_monitor: Path) -> dict:
    """Enregistre un scellement (empreintes + HMAC) dans la base de surveillance."""
    empreintes = empreinte_journaux(Path(dossier))
    detail = json.dumps({"hmac": signature(empreintes), "fichiers": empreintes,
                         "nombre": len(empreintes)}, ensure_ascii=False)
    conn = sqlite3.connect(str(db_monitor))
    try:
        with conn:
            conn.execute("INSERT INTO events (ts, bot_id, action, vendeur, montant, detail) "
                         "VALUES (?, 'scellement', ?, '', 0, ?)",
                         (int(time.time()), ACTION, detail))
    finally:
        conn.close()
    return {"nombre": len(empreintes), "hmac": signature(empreintes)}


def dernier_scellement(db_monitor: Path) -> dict | None:
    if not Path(db_monitor).exists():
        return None
    conn = sqlite3.connect(str(db_monitor))
    try:
        ligne = conn.execute("SELECT ts, detail FROM events WHERE action = ? "
                             "ORDER BY id DESC LIMIT 1", (ACTION,)).fetchone()
    finally:
        conn.close()
    if not ligne:
        return None
    try:
        detail = json.loads(ligne[1])
    except (TypeError, ValueError):
        return None
    return {"ts": int(ligne[0]), **detail}


def verifier(dossier: Path, db_monitor: Path) -> dict:
    """Compare l'état courant des journaux au dernier scellement.

    Rend {"scelle": bool, "intact": bool, "modifies": [...], "ajoutes": [...],
          "disparus": [...], "signature_changee": bool}.
    """
    scelle = dernier_scellement(db_monitor)
    if not scelle:
        return {"scelle": False, "intact": False, "modifies": [], "ajoutes": [],
                "disparus": [], "signature_changee": False}
    avant = scelle.get("fichiers") or {}
    maintenant = empreinte_journaux(Path(dossier))
    modifies = [nom for nom in avant if nom in maintenant and maintenant[nom] != avant[nom]]
    ajoutes = [nom for nom in maintenant if nom not in avant]
    disparus = [nom for nom in avant if nom not in maintenant]
    signature_changee = signature(maintenant) != scelle.get("hmac")
    return {"scelle": True, "intact": not (modifies or disparus or signature_changee),
            "modifies": modifies, "ajoutes": ajoutes, "disparus": disparus,
            "signature_changee": signature_changee, "scelle_le": scelle.get("ts")}


def main(argv: list[str]) -> int:
    action = (argv[1] if len(argv) > 1 else "verifier").lower()
    dossier = config.BASE / "logs"
    if action == "sceller":
        resultat = sceller(dossier, config.DB_MONITOR)
        print(f"scellement : {resultat['nombre']} journal(aux), signature {resultat['hmac'][:16]}…")
        return 0
    if action == "verifier":
        etat = verifier(dossier, config.DB_MONITOR)
        if not etat["scelle"]:
            print("aucun scellement enregistre : rien a comparer")
            return 2
        if etat["intact"]:
            print("journaux intacts depuis le dernier scellement")
            return 0
        print("MODIFICATION DETECTEE")
        for nom in etat["modifies"]:
            print(f"  modifie : {nom}")
        for nom in etat["disparus"]:
            print(f"  disparu : {nom}")
        if etat["signature_changee"] and not etat["modifies"]:
            print("  signature globale differente (fichier ajoute ou retire)")
        return 1
    print("usage : python scellement.py [sceller|verifier]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
