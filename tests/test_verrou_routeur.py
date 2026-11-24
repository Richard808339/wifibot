"""Verrou du routeur : la plateforme ne se connecte pas au MikroTik sans la cle.

Ce que l'on verifie :
  - la cle n'est jamais stockee en clair : seule une empreinte PBKDF2 est lue (.env) ;
  - une cle fausse ou vide est refusee, la bonne ouvre le verrou pour 30 minutes ;
  - l'etat expose restant_s / par / configure, et se referme a la demande ;
  - un routeur configure mais verrouille s'affiche VERROUILLE, pas "en panne" ;
  - sans empreinte configuree, tout est refuse (fail closed).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import auth  # noqa: E402
import core  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_verrou_routeur.db"
CLE = "Abrico@852?="


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    os.environ.pop("MIKROTIK_CLE_HASH", None)

    print("== sans empreinte configuree : tout est ferme ==")
    verifie("aucune cle configuree", not core.cle_routeur_hash(), core.cle_routeur_hash())
    ok, msg = core.ouvrir_routeur(DB, CLE)
    verifie("ouverture refusee", not ok and "configurée" in msg, msg)
    verifie("le verrou est ferme par defaut", core.verrou_routeur(DB)["verrouille"],
            str(core.verrou_routeur(DB)))

    print("== avec empreinte ==")
    os.environ["MIKROTIK_CLE_HASH"] = auth.hacher(CLE)
    etat = core.verrou_routeur(DB)
    verifie("cle signalee comme configuree", etat["configure"], str(etat))
    verifie("toujours verrouille avant la cle", etat["verrouille"], str(etat))
    verifie("aucune empreinte en clair dans la base",
            CLE not in open(DB, "rb").read().decode("latin-1", "ignore"), "cle en clair !")

    print("== cle fausse ==")
    for fausse in ("", "Abrico@852", "abricO@852?=", "Abrico@852?= "):
        ok, msg = core.ouvrir_routeur(DB, fausse)
        verifie(f"refusee : {fausse!r}", not ok and msg == "Clé refusée.", msg)
    verifie("toujours verrouille apres les refus", core.verrou_routeur(DB)["verrouille"], "etat")

    print("== bonne cle ==")
    ok, msg = core.ouvrir_routeur(DB, CLE, par="admin:42")
    verifie("ouverture acceptee", ok, msg)
    verifie("message avec la duree", "30 minutes" in msg, msg)
    etat = core.verrou_routeur(DB)
    verifie("verrou ouvert", etat["ouvert"] and not etat["verrouille"], str(etat))
    verifie("restant proche de 30 min", 29 * 60 <= etat["restant_s"] <= 30 * 60,
            str(etat["restant_s"]))
    verifie("auteur enregistre", etat["par"] == "admin:42", str(etat["par"]))

    print("== routeur configure mais verrouille ==")
    os.environ.pop("MIKROTIK_CLE_HASH", None)
    core.fermer_routeur(DB, "admin:42")
    etat = core.verrou_routeur(DB)
    verifie("referme a la demande", etat["verrouille"] and etat["restant_s"] == 0, str(etat))
    reseau = core.etat_reseau([], "10.10.10.1", etat)
    verifie("etat VERROUILLE, pas NON CONFIGURE", reseau["etat"] == "VERROUILLE", str(reseau))
    verifie("detail qui explique la cle", "/cle" in reseau["detail"], reseau["detail"])
    verifie("non joignable pendant le verrou", reseau["joignable"] is False, str(reseau))
    os.environ["MIKROTIK_CLE_HASH"] = auth.hacher(CLE)
    core.ouvrir_routeur(DB, CLE)
    ouvert = core.verrou_routeur(DB)
    reseau = core.etat_reseau([], "10.10.10.1", ouvert)
    verifie("verrou ouvert : plus de VERROUILLE", reseau["etat"] != "VERROUILLE", str(reseau))
    sans_hote = core.etat_reseau([], "", etat)
    verifie("hote vide reste NON CONFIGURE", sans_hote["etat"] == "NON CONFIGURE", str(sans_hote))

    print("== duree imposee ==")
    ok, msg = core.ouvrir_routeur(DB, CLE, duree_s=1)
    verifie("duree minimale d'une minute", ok and "1 minutes" in msg, msg)
    etat = core.verrou_routeur(DB)
    verifie("restant au moins une minute", etat["restant_s"] >= 55, str(etat["restant_s"]))

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    os.environ.pop("MIKROTIK_CLE_HASH", None)
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
