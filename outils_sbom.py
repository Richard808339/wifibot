"""Régénère sbom.json : inventaire des paquets RÉELLEMENT installés.

Ce n'est pas un SBOM SPDX/CycloneDX signé (il faudrait un outil dédié et une clé) : c'est
la liste des distributions présentes dans l'environnement, limitée aux paquets du lock.
Le fichier le dit lui-même, pour qu'aucune page ne laisse croire à une signature.

    python outils_sbom.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from importlib import metadata
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOCK = BASE / "requirements.lock"
CIBLE = BASE / "sbom.json"


def noms_du_lock(chemin: Path = LOCK) -> set[str]:
    noms: set[str] = set()
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        ligne = ligne.split("#", 1)[0].strip().rstrip("\\").strip()
        if "==" in ligne:
            noms.add(ligne.split("==", 1)[0].strip().lower())
    return noms


def paquets_installes(noms: set[str] | None = None) -> list[dict]:
    resultat = []
    for dist in metadata.distributions():
        nom = (dist.metadata["Name"] or "").strip()
        version = (dist.version or "").strip()
        if not nom or not version:
            continue
        if noms is not None and nom.lower() not in noms:
            continue
        resultat.append({"name": nom, "version": version})
    return sorted(resultat, key=lambda p: p["name"].lower())


def construire() -> dict:
    return {
        "source": ("inventaire pip/uv de l'environnement installé — pas un SBOM "
                   "SPDX/CycloneDX signé"),
        "genere_le": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "python": ".".join(str(x) for x in sys.version_info[:3]),
        "paquets": paquets_installes(noms_du_lock()),
    }


def main() -> int:
    if not LOCK.exists():
        print("requirements.lock absent : impossible de délimiter l'inventaire.")
        return 2
    donnees = construire()
    CIBLE.write_text(json.dumps(donnees, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{CIBLE.name} : {len(donnees['paquets'])} paquet(s), python {donnees['python']}")
    for paquet in donnees["paquets"]:
        print(f"  {paquet['name']} {paquet['version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
