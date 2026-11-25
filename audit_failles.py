"""Audit déterministe : secrets en dur, ACL des fichiers sensibles, ports en écoute.

Trois constats seulement, ceux que l'on peut prouver sans modèle ni commande arbitraire :

  1. un secret écrit en clair dans le code (motif de jeton, pas une affectation quelconque) ;
  2. un fichier sensible (.env, *.db) dont l'ACL Windows laisse écrire un groupe non administrateur ;
  3. une socket en écoute sur une adresse qui n'est pas la boucle locale.

Aucune correction automatique : le rapport nomme la ligne et le groupe fautif, **jamais la valeur
du secret** (un audit qui recopie le secret qu'il protège est une fuite de plus). Les corrections
restent humaines, comme le reste du projet.

    python audit_failles.py            # rapport texte, code 1 si au moins un constat
    python audit_failles.py --json     # même rapport en JSON (pour un ticket)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import config

# Motifs de secret : un jeton reconnaissable, pas « mot de passe = ... » qui crie au loup sur
# chaque exemple de documentation. Le nom du motif sert de catégorie dans le rapport.
MOTIFS = {
    "JETON_TELEGRAM": re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
    "CLE_API": re.compile(r"\b(?:sk|pk|ghp|gho|glpat|xox[baprs])-[A-Za-z0-9_-]{16,}\b"),
    "CLE_PRIVEE": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}

# Un fichier .env est fait pour contenir des secrets : on ne scanne pas son contenu, on vérifie
# son ACL. Les journaux et l'environnement virtuel ne sont pas du code du projet.
IGNORES = {".venv", "venv", "__pycache__", ".git", "node_modules", "logs", "_journaux_tests",
           "tests"}   # les fixtures de test contiennent des jetons factices, pas des fuites
SUFFIXES = {".py", ".bat", ".cmd", ".vbs", ".ps1"}
GROUPES_A_SURVEILLER = ("utilisateurs", "users", "tout le monde", "everyone",
                        "utilisateurs authentifiés", "authenticated users", "interactive")
DROITS_ECRITURE = ("(F)", "(M)", "(W)", "(RW)", "(MODIFY)")


def _fichiers_code(racine: Path):
    for chemin in sorted(racine.rglob("*")):
        if not chemin.is_file() or chemin.suffix.lower() not in SUFFIXES:
            continue
        if any(part in IGNORES for part in chemin.parts):
            continue
        if chemin.name.endswith(".bak") or ".bak." in chemin.name:
            continue
        yield chemin


def secrets_en_dur(racine: Path) -> list[dict]:
    """Ligne et catégorie du secret, jamais sa valeur ni un extrait."""
    constats = []
    for chemin in _fichiers_code(racine):
        try:
            lignes = chemin.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for numero, ligne in enumerate(lignes, 1):
            if ligne.lstrip().startswith("#"):
                continue
            for categorie, motif in MOTIFS.items():
                trouve = motif.search(ligne)
                if trouve:
                    constats.append({
                        "type": "secret_en_dur",
                        "gravite": "CRITIQUE",
                        "cible": f"{chemin.relative_to(racine)}:{numero}",
                        "detail": f"{categorie} en clair ({len(trouve.group(0))} caractères). "
                                  "Valeur non recopiée : déplacer dans .env et régénérer.",
                    })
                    break
    return constats


def _lire_acl(chemin: Path) -> str:
    """Sortie d'icacls pour ce fichier (lecture seule, chemin fixe, aucune entrée utilisateur)."""
    try:
        sortie = subprocess.run(["icacls", str(chemin)], capture_output=True, text=True,
                                encoding="cp850", errors="ignore", timeout=15)
        return sortie.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def analyser_acl(texte: str, chemin: Path | None = None) -> list[dict]:
    """ACE non administrateur avec droit d'écriture (fonction pure, testable).

    Le chemin rendu par icacls est retiré avant l'analyse : sans cela, un fichier situé sous
    `C:\\Users\\…` ferait croire que le groupe « Users » a un droit. Le groupe fautif se lit
    ensuite dans la ligne d'ACL, sans découpage risqué du principal.
    """
    prefixe = str(chemin).replace("\\", "/").lower() if chemin else ""
    trouves = []
    for ligne in texte.splitlines():
        contenu = ligne.strip()
        if prefixe and contenu.replace("\\", "/").lower().startswith(prefixe):
            contenu = contenu[len(str(chemin)):].strip().strip('"').strip()
        bas = contenu.lower()
        if not any(g in bas for g in GROUPES_A_SURVEILLER):
            continue
        if not any(d.lower() in bas for d in DROITS_ECRITURE):
            continue
        trouves.append({"ace": f"{chemin.name if chemin else ''} {contenu}".strip()})
    return trouves


def acls_faibles(racine: Path) -> list[dict]:
    constats = []
    sensibles = [racine / ".env"] + sorted(racine.glob("*.db")) + sorted(racine.glob("*.sqlite*"))
    for chemin in sensibles:
        if not chemin.exists():
            continue
        if os.name != "nt":
            mode = chemin.stat().st_mode
            if mode & 0o077:
                constats.append({
                    "type": "permissions_fichier", "gravite": "ELEVEE",
                    "cible": chemin.name,
                    "detail": f"mode {oct(mode & 0o777)} : lisible/inscriptible hors du propriétaire.",
                })
            continue
        for entree in analyser_acl(_lire_acl(chemin), chemin):
            constats.append({
                "type": "permissions_fichier", "gravite": "ELEVEE",
                "cible": chemin.name,
                "detail": f"ACL trop large : {entree['ace']}. "
                          "Retirer ce droit (icacls) plutôt que changer le mode.",
            })
    return constats


def analyser_ecoutes(texte: str, ports: set[int] | None = None) -> list[dict]:
    """Sockets LISTENING hors boucle locale, limitées aux ports du projet.

    `netstat -ano` liste tout Windows : sans filtre, l'audit rend une centaine de lignes qui
    n'appartiennent pas au projet et noie le seul port qui compte.
    """
    constats, vus = [], set()
    for ligne in texte.splitlines():
        morceaux = ligne.split()
        if len(morceaux) < 4 or "LISTENING" not in ligne.upper():
            continue
        adresse = morceaux[1]
        hote = adresse.rsplit(":", 1)[0].strip("[]")
        if hote in ("127.0.0.1", "::1", "localhost"):
            continue
        try:
            port = int(adresse.rsplit(":", 1)[-1])
        except ValueError:
            continue
        if ports and port not in ports:
            continue
        if port in vus:
            continue
        vus.add(port)
        constats.append({
            "type": "exposition_reseau", "gravite": "MOYENNE",
            "cible": f"{adresse} (pid {morceaux[-1]})",
            "detail": f"port {port} en écoute hors boucle locale : vérifier que c'est voulu "
                      "et que le pare-feu ne l'ouvre pas plus loin.",
        })
    return constats


def ports_du_projet() -> set[int]:
    ports = {config.PORT}
    try:
        ports.add(int(os.environ.get("PORTAL_PORT", "8100")))
    except ValueError:
        pass
    return ports


def ecoutes_exposees() -> list[dict]:
    try:
        sortie = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                                encoding="cp850", errors="ignore", timeout=20)
        return analyser_ecoutes(sortie.stdout or "", ports_du_projet())
    except (OSError, subprocess.SubprocessError):
        return []


def rapport(racine: Path | str | None = None) -> dict:
    base = Path(racine or config.BASE)
    failles = secrets_en_dur(base) + acls_faibles(base) + ecoutes_exposees()
    ordre = {"CRITIQUE": 0, "ELEVEE": 1, "MOYENNE": 2, "FAIBLE": 3}
    failles.sort(key=lambda f: (ordre.get(f["gravite"], 9), f["cible"]))
    return {"genere_le": time.strftime("%d/%m/%Y %H:%M"), "racine": str(base),
            "total": len(failles), "failles": failles}


def en_texte(donnees: dict) -> str:
    if not donnees["failles"]:
        return f"Audit du {donnees['genere_le']} : aucun constat."
    lignes = [f"Audit du {donnees['genere_le']} — {donnees['total']} constat(s) :"]
    for f in donnees["failles"]:
        lignes.append(f"- [{f['gravite']}] {f['type']} · {f['cible']} — {f['detail']}")
    return "\n".join(lignes)


def journaliser(donnees: dict) -> None:
    """Trace locale (toujours) et bus de surveillance (si le service répond)."""
    try:
        dossier = Path(config.BASE) / "logs"
        dossier.mkdir(parents=True, exist_ok=True)
        with open(dossier / "audit-securite.log", "a", encoding="utf-8") as flux:
            flux.write(json.dumps({**donnees, "ts": int(time.time())}, ensure_ascii=False) + "\n")
    except OSError:
        pass
    try:
        import evts
        evts.publier("AUDIT_SECURITE", "", 0, f"{donnees['total']} constat(s)", bot_id="audit")
    except Exception:
        pass


def main(argv: list[str]) -> int:
    donnees = rapport(argv[1] if len(argv) > 1 and not argv[1].startswith("-") else None)
    journaliser(donnees)
    if "--json" in argv:
        print(json.dumps(donnees, ensure_ascii=False, indent=2))
    else:
        print(en_texte(donnees))
    return 1 if donnees["total"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
