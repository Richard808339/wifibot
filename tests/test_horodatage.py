"""Horodatage OpenTimestamps : les garanties hors ligne du module.

Ce que ces verifications couvrent sans reseau : le calcul d'empreinte, l'instantane
immuable (on horodate une copie, jamais le livrable reecrit), l'etat « absente » quand
aucune preuve n'existe, le refus d'un fichier introuvable, et l'usage d'une preuve
reelle deja presente dans sceaux/ (modification detectee) quand elle existe.

L'envoi aux calendriers et la verification Bitcoin demandent le reseau : ils sont
verifies par `python horodatage.py auto-test` et par la tache quotidienne.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import horodatage  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    racine = Path(tempfile.mkdtemp(prefix="horodatage_"))
    livrable = racine / "rapport.json"
    livrable.write_bytes(b'{"score": 1.0}\n')

    print("== empreinte ==")
    verifie("sha256 du contenu",
            horodatage.empreinte(livrable) == hashlib.sha256(livrable.read_bytes()).hexdigest())
    verifie("la preuve vise <fichier>.ots",
            horodatage.preuve(livrable) == livrable.with_name("rapport.json.ots"))

    print("== instantane immuable ==")
    dossier = racine / "horodatages"
    premier = horodatage.instantane(livrable, dossier)
    second = horodatage.instantane(livrable, dossier)
    verifie("un instantane est ecrit", premier.is_file())
    verifie("le contenu est identique au livrable", premier.read_bytes() == livrable.read_bytes())
    verifie("deux instantanes ne s'ecrasent pas", premier != second and second.is_file())
    verifie("le livrable n'est pas modifie", livrable.read_bytes() == b'{"score": 1.0}\n')
    verifie("le nom porte l'horodatage", premier.name.startswith("rapport-"))
    verifie("dossier cree au besoin", (racine / "autre" / "sous").exists() is False
            and horodatage.instantane(livrable, racine / "autre" / "sous").is_file())

    print("== etat sans preuve ==")
    etat = horodatage.etat(livrable)
    verifie("statut absente", etat["statut"] == "absente", str(etat))
    verifie("aucun calendrier", etat["calendriers"] == [])
    verification = horodatage.verifier(livrable)
    verifie("verifier dit absente", verification["statut"] == "absente", str(verification))
    verifie("aucune empreinte annoncee", verification["empreinte"] is None)

    print("== fichier introuvable ==")
    resultat = horodatage.horodater(racine / "nexiste-pas.json")
    verifie("pas d'exception, ok=False", resultat.get("ok") is False, str(resultat))
    verifie("l'erreur nomme le fichier", "introuvable" in resultat.get("erreur", ""))
    verifie("aucune preuve ecrite", not horodatage.preuve(racine / "nexiste-pas.json").exists())

    print("== preuve illisible ==")
    faux = racine / "faux.json"
    faux.write_bytes(b"contenu\n")
    Path(str(faux) + ".ots").write_bytes(b"pas une preuve opentimestamps")
    verifie("statut invalide", horodatage.etat(faux)["statut"] == "invalide")
    verifie("verifier le dit aussi", horodatage.verifier(faux)["statut"] == "invalide")

    print("== cibles en ligne de commande ==")
    cibles = horodatage._cibles([str(dossier / "*.json")])
    verifie("glob developpe", len(cibles) >= 2, str(cibles))
    verifie("une preuve .ots designe son fichier",
            horodatage._cibles([str(premier) + ".ots"]) == [premier])

    print("== preuve reelle, si sceaux/ en contient ==")
    reels = sorted((RACINE / "sceaux").glob("journaux-*.json"))
    if not reels:
        print("  (aucun sceau horodate sur ce poste : partie ignoree)")
    else:
        vrai = reels[-1]
        etat = horodatage.etat(vrai)
        verifie("preuve presente et exploitable",
                etat["statut"] in ("en_attente", "confirmee"), str(etat))
        verifie("le sceau correspond a sa preuve", etat["correspond"] is True, str(etat))
        copie = racine / "copie-sceau.json"
        shutil.copy2(vrai, copie)
        shutil.copy2(horodatage.preuve(vrai), horodatage.preuve(copie))
        verifie("copie intacte reconnue", horodatage.etat(copie)["correspond"] is True)
        with open(copie, "ab") as flux:      # retouche d'un octet
            flux.write(b" ")
        retouche = horodatage.verifier(copie)
        verifie("retouche detectee", retouche["statut"] == "modifiee", str(retouche["statut"]))
        verifie("message explicite",
                "ne correspond plus" in retouche.get("message", ""), retouche.get("message", ""))

    print(f"\nverifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    shutil.rmtree(racine, ignore_errors=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
