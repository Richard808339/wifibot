"""Civilité (Mr / Mme / Mlle) dans TOUS les bots et pages clients.

Le code stocké (MR, MME, MLLE) ne doit jamais s'afficher tel quel : les boutons et les
fiches montrent Mr / Mme / Mlle, les phrases gardent Monsieur / Madame / Mademoiselle.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import core  # noqa: E402
import portail  # noqa: E402
import ui  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_civilite_bots.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    print("== libellés : trois civilités, aucun code brut ==")
    for valeur, court in (("MR", "Mr"), ("MME", "Mme"), ("MLLE", "Mlle")):
        verifie(f"{valeur} -> {court}", core.civilite_courte(valeur) == court
                and ui.civilite_lisible(valeur) == court,
                f"{core.civilite_courte(valeur)} / {ui.civilite_lisible(valeur)}")
    verifie("formes longues en clair",
            core.civilite_longue("MR") == "Monsieur" and core.civilite_longue("MME") == "Madame"
            and core.civilite_longue("MLLE") == "Mademoiselle", "")
    verifie("ancienne valeur 'Monsieur' -> Mr",
            ui.civilite_lisible("Monsieur") == "Mr" and core.civilite_courte("Madame") == "Mme", "")
    verifie("alias anciens : M -> Mr, F -> Mme, Mademoiselle -> Mlle",
            ui.civilite_lisible("M") == "Mr" and ui.civilite_lisible("F") == "Mme"
            and ui.civilite_lisible("Mademoiselle") == "Mlle",
            f'{ui.civilite_lisible("M")}/{ui.civilite_lisible("F")}/{ui.civilite_lisible("Mademoiselle")}')
    verifie("valeur inconnue ou vide -> rien",
            ui.civilite_lisible("X") == "" and ui.civilite_lisible("") == "", "")
    verifie("les trois valeurs des boutons sont acceptees",
            [core.normaliser_civilite(v) for v in ("MR", "MME", "MLLE")] == ["MR", "MME", "MLLE"], "")

    print("== clavier du bot : trois boutons, pas une saisie ==")
    boutons = [b for rangee in ui.kb_civilite().inline_keyboard for b in rangee]
    data = [b.callback_data for b in boutons]
    verifie("trois boutons de civilité", "f:v:MR" in data and "f:v:MME" in data
            and "f:v:MLLE" in data, str(data))
    libelles = [b.text for b in boutons]
    verifie("libellés Mr / Mme / Mlle", libelles[:3] == ["Mr", "Mme", "Mlle"], str(libelles))

    print("== bloc de fiche du bot (messages) ==")
    for valeur, attendu in (("MR", "Mr"), ("MME", "Mme"), ("MLLE", "Mlle")):
        bloc = ui.bloc_cases({"civilite": valeur, "nom": "KOUASSI"})
        verifie(f"fiche {valeur} affiche « {attendu} »", f"✅ {attendu} " in bloc,
                bloc.splitlines()[0] if bloc else "")
        verifie(f"fiche {valeur} n'affiche pas le code", f"✅ {valeur} " not in bloc, "")
    bloc_ancien = ui.bloc_cases({"civilite": "Monsieur", "nom": "KOUASSI"})
    verifie("fiche ancienne 'Monsieur' affiche Mr", "✅ Mr " in bloc_ancien, "")

    print("== création et relecture des trois valeurs ==")
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    portail.DB_CLIENT = DB
    civiles = (("dupont", "MR", "Monsieur"), ("martin", "MME", "Madame"),
               ("keita", "MLLE", "Mademoiselle"))
    for nom, civilite, longue in civiles:
        ok, msg = core.creer_vendeur(DB, nom, "07070000", "Soubre", "jean", nom_wifi="WIFI_A",
                                     civilite=civilite, tablette="TAB-1")
        verifie(f"vendeur {civilite} cree", ok, msg)
        fiche = core.fiche_vendeur(DB, nom.upper())
        verifie(f"fiche {civilite} : valeur stockee", fiche["civilite"] == civilite, fiche["civilite"])
        verifie(f"fiche {civilite} : forme longue", fiche["civilite_longue"] == longue,
                fiche["civilite_longue"])
        texte = ui.texte_vendeur(fiche)
        court = ui.civilite_lisible(civilite)
        verifie(f"message vendeur {civilite} : « {court} »", f"✅ {court} " in texte, "")
        verifie(f"message vendeur {civilite} : pas de code brut", f"✅ {civilite} " not in texte, "")

    print("== page du vendeur (portail) ==")
    d = portail.donnees_client("MARTIN")
    page = portail.page_client(d).decode()
    verifie("carte Civilité affiche « Mme »", ">Mme<" in page, "")
    verifie("carte Civilité n'affiche pas « MME »", ">MME<" not in page, "")
    page_mr = portail.page_client(portail.donnees_client("DUPONT")).decode()
    verifie("carte Civilité affiche « Mr »", ">Mr<" in page_mr and ">MR<" not in page_mr, "")
    page_mlle = portail.page_client(portail.donnees_client("KEITA")).decode()
    verifie("carte Civilité affiche « Mlle »",
            ">Mlle<" in page_mlle and ">MLLE<" not in page_mlle, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
