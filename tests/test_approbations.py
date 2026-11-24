"""Approbation humaine : rien ne s'applique sans un ✅ explicite."""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_approbations.db"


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
    core.creer_vendeur(DB, "kouassi", "0707070707", "cocody", "aristide", "k@exemple.com")
    core.creer_vendeur(DB, "marie", "0708", "soubré", "jeanne")

    print("== demande en attente ==")
    ident = core.creer_approbation(DB, "SUPPRIMER_VENDEUR", "KOUASSI", "test de suppression")
    verifie("identifiant attribue", ident >= 1, str(ident))
    liste = core.approbations(DB)
    verifie("une demande en attente", len(liste) == 1 and liste[0]["statut"] == "en_attente", str(liste))
    verifie("rien n'est encore supprime", core.vendeur_existe(DB, "KOUASSI"))
    verifie("cible conservee", liste[0]["cible"] == "KOUASSI")

    print("== refus ==")
    ok, message, ligne = core.decider_approbation(DB, ident, valider=False, par=42)
    verifie("refus enregistre", ok and "refuse" in message, message)
    verifie("vendeur toujours present", core.vendeur_existe(DB, "KOUASSI"))
    verifie("plus de demande en attente", core.approbations(DB) == [])

    print("== on ne rejoue pas une decision ==")
    ok, message, _ = core.decider_approbation(DB, ident, valider=True, par=42)
    verifie("seconde decision refusee", ok is False and "deja traitée" in message.replace("déjà", "deja"),
            message)

    print("== validation ==")
    ident2 = core.creer_approbation(DB, "SUPPRIMER_VENDEUR", "KOUASSI", "suppression validee")
    ok, message, ligne = core.decider_approbation(DB, ident2, valider=True, par=7)
    verifie("validation enregistree", ok and ligne and ligne["action"] == "SUPPRIMER_VENDEUR", message)
    applique, detail = core.appliquer_approbation(DB, ligne)
    verifie("action appliquee", applique, detail)
    verifie("vendeur desactive", not core.vendeur_existe(DB, "KOUASSI"))
    verifie("l'autre vendeur intact", core.vendeur_existe(DB, "MARIE"))
    verifie("decision tracee", core.approbations(DB, "valide")[0]["decide_par"] == 7)

    print("== action inconnue ==")
    applique, detail = core.appliquer_approbation(DB, {"action": "DONNER_TOUT", "cible": "MARIE"})
    verifie("refusee proprement", applique is False and "inconnue" in detail, detail)

    print("== tarif valide par approbation ==")
    ident3 = core.creer_approbation(DB, "MODIFIER_TARIF", "500", "prix 500 -> 600", "500|600")
    ok, _, ligne = core.decider_approbation(DB, ident3, valider=True, par=7)
    applique, detail = core.appliquer_approbation(DB, ligne)
    verifie("tarif applique", applique, detail)
    tarif = next(t for t in core.tarifs(DB) if t["coupure"] == 500)
    verifie("nouveau prix en base", abs(tarif["prix"] - 600) < 1e-6, str(tarif))

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
