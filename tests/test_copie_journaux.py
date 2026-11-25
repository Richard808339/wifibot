"""Copie des journaux hors du poste + sceau : prouver qu'un journal a été retouché.

Le scellement local détecte une retouche ; il ne protège pas si l'attaquant peut réécrire
le journal ET la base de surveillance. Une copie horodatée avec son sceau HMAC, conservée
ailleurs (OneDrive, VPS, clé USB), permet de comparer plus tard.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import scellement  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    racine = Path(tempfile.mkdtemp(prefix="copie_journaux_"))
    source = racine / "logs"
    destination = racine / "ailleurs"
    source.mkdir()
    (source / "portail.log").write_text("2026-11-25 10:00 INFO portail demarre\n",
                                        encoding="utf-8")
    (source / "bot.log").write_text("2026-11-25 10:01 INFO bot demarre\n", encoding="utf-8")

    print("== copie + sceau ==")
    resultat = scellement.copier(source, destination)
    copie = Path(resultat["copie"])
    verifie("deux journaux copiés", resultat["fichiers"] == 2, str(resultat))
    verifie("dossier horodaté créé", copie.is_dir() and "journaux-" in copie.name, str(copie))
    verifie("les fichiers sont là", (copie / "portail.log").exists()
            and (copie / "bot.log").exists(), "")
    verifie("sceau.json présent", (copie / "sceau.json").exists(), "")
    verifie("sceau = HMAC des empreintes",
            (copie / "sceau.json").read_text(encoding="utf-8").find(resultat["hmac"]) > 0, "")

    print("== la copie est vérifiable plus tard ==")
    etat = scellement.verifier_copie(copie)
    verifie("copie intacte", bool(etat["intact"] and etat.get("signature_valide")), str(etat))

    print("== une retouche est détectée ==")
    (copie / "portail.log").write_text("2026-11-25 10:00 INFO portail demarre\n"
                                       "2026-11-25 10:05 INFO ligne ajoutee\n",
                                       encoding="utf-8")
    etat = scellement.verifier_copie(copie)
    verifie("fichier modifié signalé", not etat["intact"]
            and "portail.log" in etat["modifies"], str(etat))
    verifie("signature globale invalide", not etat.get("signature_valide"), str(etat))

    print("== un fichier retiré est détecté ==")
    (copie / "bot.log").unlink()
    etat = scellement.verifier_copie(copie)
    verifie("fichier disparu signalé", "bot.log" in etat["disparus"], str(etat))

    print("== pas de sceau : rien à vérifier ==")
    verifie("dossier sans sceau refusé", not scellement.verifier_copie(racine)["scelle"], "")

    print("== copie-quotidienne : une seule copie par 20 h ==")
    veille = racine / "veille"
    premiere = scellement.copie_si_ancienne(source, veille)
    verifie("première copie faite", premiere is not None and premiere["fichiers"] == 2,
            str(premiere))
    verifie("deuxième appel immédiat ignoré",
            scellement.copie_si_ancienne(source, veille) is None, "")
    derniere = sorted(veille.glob("journaux-*"))[-1]
    os.utime(derniere, (derniere.stat().st_atime - 25 * 3600,
                        derniere.stat().st_mtime - 25 * 3600))
    verifie("après 25 h, nouvelle copie",
            scellement.copie_si_ancienne(source, veille) is not None, "")
    verifie("deux copies au total", len(list(veille.glob("journaux-*"))) == 2, "")

    shutil.rmtree(racine, ignore_errors=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
