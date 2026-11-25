"""Verrou d'instance : deux lancements simultanes ne peuvent pas reussir tous les deux.

Le demarrage automatique lance cinq briques ; le relancer ne doit rien dupliquer. Le verrou
doit donc etre atomique (pas de fenetre entre « le fichier existe ? » et « j'ecris »), retirer
un verrou orphelin (pid mort), et refuser une instance dont le pid vit encore.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import verrou  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
CODE = ("import sys, time\nfrom pathlib import Path\nimport verrou\n"
        "verrou.prendre_verrou(Path(sys.argv[1]))\n"
        "time.sleep(4)\n")      # le gagnant GARDE le verrou : sinon son pid meurt et le suivant le reprend


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def lancer(chemin: Path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", CODE, str(chemin)], cwd=str(RACINE),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def main() -> None:
    dossier = Path(tempfile.mkdtemp(prefix="verrou_"))
    p = dossier / "brique.lock"

    print("== acquisition et liberation ==")
    verrou.prendre_verrou(p)
    verifie("fichier cree", p.exists(), str(p))
    verifie("pid du processus ecrit", p.read_text(encoding="utf-8").strip() == str(os.getpid()),
            p.read_text(encoding="utf-8"))
    verrou.liberer(p)
    verifie("liberation supprime le verrou", not p.exists(), "")

    print("== verrou orphelin (pid mort) ==")
    p.write_text("999999", encoding="utf-8")
    verrou.prendre_verrou(p)
    verifie("orphelin repris", p.read_text(encoding="utf-8").strip() == str(os.getpid()), "")

    print("== une instance vivante refuse la seconde ==")
    proc = lancer(p)
    sortie, _ = proc.communicate(timeout=20)
    verifie("seconde instance code 2", proc.returncode == 2, f"{proc.returncode} {sortie[:80]}")
    verifie("message explicite", "Une autre instance tourne deja" in sortie, sortie[:120])
    verifie("verrou inchange", p.read_text(encoding="utf-8").strip() == str(os.getpid()), "")
    verrou.liberer(p)

    print("== lancements simultanes : un seul gagnant ==")
    p.unlink(missing_ok=True)
    procs = [lancer(p) for _ in range(6)]
    codes = []
    for proc in procs:
        proc.communicate(timeout=30)
        codes.append(proc.returncode)
    verifie("exactement une reussite", codes.count(0) == 1, str(codes))
    verifie("les autres refusent (code 2)", codes.count(2) == 5, str(codes))
    verifie("le verrou porte un pid", p.exists()
            and p.read_text(encoding="utf-8").strip().isdigit(), "")

    print("== liberer ne touche pas au verrou d'un autre ==")
    p.write_text(str(os.getpid() + 100000), encoding="utf-8")
    verrou.liberer(p)
    verifie("verrou d'un autre pid conserve", p.exists(), "")
    p.write_text(str(os.getpid()), encoding="utf-8")
    verrou.liberer(p)
    verifie("notre verrou supprime", not p.exists(), "")

    for reste in dossier.glob("*"):
        reste.unlink(missing_ok=True)
    dossier.rmdir()
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
