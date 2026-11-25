"""Audit déterministe : trois constats prouvables, et aucune fuite du secret trouvé."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import audit_failles as audit  # noqa: E402

OK = {"ok": 0, "ko": 0}


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        OK["ok"] += 1
        print(f"  OK   {nom}")
    else:
        OK["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


JETON_FACTICE = "1234567890:" + "AAFakeTokenForAuditOnly_" + "abcdefghijklmnop"


def main() -> int:
    dossier = Path(tempfile.mkdtemp(prefix="audit_"))
    (dossier / "fuite.py").write_text(
        f"BOT = '{JETON_FACTICE}'\n", encoding="utf-8")
    (dossier / "propre.py").write_text("import os\nTOKEN = os.environ.get('BOT_TOKEN')\n",
                                       encoding="utf-8")
    (dossier / ".venv").mkdir()
    (dossier / ".venv" / "copie.py").write_text(f"X = '{JETON_FACTICE}'\n", encoding="utf-8")
    (dossier / "tests").mkdir()
    (dossier / "tests" / "fixture.py").write_text(f"X = '{JETON_FACTICE}'", encoding="utf-8")

    print("== secrets en dur ==")
    constats = audit.secrets_en_dur(dossier)
    verifie("un seul constat (l'environnement virtuel est ignoré)", len(constats) == 1, str(constats))
    verifie("fichier et ligne nommés", bool(constats) and constats[0]["cible"] == "fuite.py:1", str(constats))
    verifie("gravite CRITIQUE", bool(constats) and constats[0]["gravite"] == "CRITIQUE", str(constats))
    verifie("le secret n'est pas recopie", JETON_FACTICE not in json.dumps(constats), "fuite !")

    print("== ACL (sortie icacls) ==")
    fr = ("C:/x/.env AUTORITE NT/Système:(OI)(CI)(F)\n"
          "         BUILTIN/Administrateurs:(OI)(CI)(F)\n"
          "         BUILTIN/Utilisateurs:(OI)(CI)(F)\n")
    verifie("groupe avec écriture signalé",
            any("Utilisateurs" in e["ace"] for e in audit.analyser_acl(fr)), str(audit.analyser_acl(fr)))
    lecture = "C:/x/.env BUILTIN/Utilisateurs:(OI)(CI)(RX)\n"
    verifie("lecture seule non signalée", audit.analyser_acl(lecture) == [], str(audit.analyser_acl(lecture)))
    verifie("Système/Administrateurs jamais signalés",
            audit.analyser_acl("C:/x BUILTIN/Administrateurs:(F)\n") == [], "")
    verifie("lecture anglaise",
            any("Users" in e["ace"] for e in audit.analyser_acl("C:/x BUILTIN/Users:(M)\n")), "")
    chemin = Path("C:/Users/HP/.env")
    verifie("chemin contenant « Users » non confondu avec le groupe",
            audit.analyser_acl("C:/Users/HP/.env AUTORITE NT/Système:(I)(F)\n", chemin) == [], "")
    verifie("groupe réel sous un chemin « Users » signalé",
            any("Utilisateurs" in e["ace"] for e in audit.analyser_acl(
                "C:/Users/HP/.env BUILTIN/Utilisateurs:(I)(F)\n", chemin)), "")

    print("== ports en écoute ==")
    netstat = ("  TCP    127.0.0.1:8100       0.0.0.0:0       LISTENING       1\n"
               "  TCP    0.0.0.0:8100         0.0.0.0:0       LISTENING       2\n"
               "  TCP    [::]:8099            [::]:0          LISTENING       3\n"
               "  TCP    [::1]:9000           [::]:0          LISTENING       4\n"
               "  TCP    0.0.0.0:135          0.0.0.0:0       LISTENING       5\n")
    exposees = audit.analyser_ecoutes(netstat, {8100, 8099})
    cibles = " ".join(e["cible"] for e in exposees)
    verifie("0.0.0.0 et [::] signalés", "0.0.0.0:8100" in cibles and "[::]:8099" in cibles, cibles)
    verifie("boucle locale ignorée", "127.0.0.1" not in cibles and "[::1]" not in cibles, cibles)
    verifie("port hors projet ignoré (135)", ":135" not in cibles, cibles)
    verifie("un seul constat par port", sum(1 for e in exposees if "8100" in e["cible"]) == 1, cibles)

    print("== rapport et journal ==")
    donnees = audit.rapport(dossier)
    verifie("rapport structuré", donnees["total"] >= 1 and donnees["failles"], str(donnees)[:120])
    verifie("tri par gravité", donnees["failles"][0]["gravite"] == "CRITIQUE", str(donnees["failles"][:2]))
    verifie("pas de secret dans le rapport JSON", JETON_FACTICE not in json.dumps(donnees), "fuite !")
    texte = audit.en_texte(donnees)
    verifie("texte lisible", "constat" in texte and "fuite.py:1" in texte, texte[:120])

    for reste in dossier.rglob("*"):
        if reste.is_file():
            reste.unlink()
    for sous in sorted(dossier.rglob("*"), reverse=True):
        if sous.is_dir():
            sous.rmdir()
    dossier.rmdir()

    print()
    print(f"verifications : {OK['ok']} OK, {OK['ko']} echec(s)")
    return 0 if OK["ko"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
