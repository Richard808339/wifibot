"""Civilité : Mr / Mme / Mlle partout, choisie et non tapée.

Ce que l'on verifie :
  - une seule source (core.CIVILITES_CHOIX) : MR, MME, MLLE sont les valeurs stockees ;
  - les saisies libres et les anciennes fiches sont reconnues, jamais cassees ;
  - la plateforme propose un choix (select) pour le client ET pour le vendeur ;
  - le bot propose trois boutons, et rien d'autre, pour la civilité ;
  - l'affichage est court (Mr / Mme / Mlle) dans les tableaux.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import portail  # noqa: E402
import ui  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_civilite.db"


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
    portail.DB_CLIENT = DB

    print("== une seule liste de choix ==")
    verifie("trois valeurs : MR, MME, MLLE",
            [v for v, _ in core.CIVILITES_CHOIX] == ["MR", "MME", "MLLE"],
            str(core.CIVILITES_CHOIX))
    verifie("CIVILITES_CLIENT suit les choix", core.CIVILITES_CLIENT == ("MR", "MME", "MLLE"),
            str(core.CIVILITES_CLIENT))
    verifie("les libelles sont Mr / Mme / Mlle",
            [l for _, l in core.CIVILITES_CHOIX] == ["Mr", "Mme", "Mlle"],
            str(core.CIVILITES_CHOIX))

    print("== reconnaissance des saisies ==")
    cas = {"Mr": "MR", "MR": "MR", "M.": "MR", "Monsieur": "MR", "monsieur": "MR",
           "M": "MR", "Mme": "MME", "MME": "MME", "Madame": "MME", "madame.": "MME",
           "Mlle": "MLLE", "MLLE": "MLLE", "Mademoiselle": "MLLE", "Melle": "MLLE",
           "Docteur": "", "": "", "  ": ""}
    for saisie, attendu in cas.items():
        obtenu = core.normaliser_civilite(saisie)
        verifie(f"{saisie!r} -> {attendu!r}", obtenu == attendu, obtenu)

    print("== affichage ==")
    for valeur, courte, longue in (("MR", "Mr", "Monsieur"), ("MME", "Mme", "Madame"),
                                   ("MLLE", "Mlle", "Mademoiselle")):
        verifie(f"{valeur} court = {courte}", core.civilite_courte(valeur) == courte,
                core.civilite_courte(valeur))
        verifie(f"{valeur} long = {longue}", core.civilite_longue(valeur) == longue,
                core.civilite_longue(valeur))
    verifie("ancienne fiche « Monsieur » reste lisible",
            core.civilite_courte("Monsieur") == "Mr"
            and core.civilite_longue("Monsieur") == "Monsieur", "ancienne valeur")

    print("== fiches client ==")
    ok, msg = core.definir_client_wifi(DB, "wifi a", "Soubre", "Kone", "Awa", "Madame")
    verifie("client enregistre avec « Madame »", ok, msg)
    verifie("stocke en MME", core.client_wifi(DB, "WIFI_A")["civilite"] == "MME",
            str(core.client_wifi(DB, "WIFI_A")))
    ok, msg = core.definir_client_wifi(DB, "wifi b", "Daloa", "Yao", "Paul", "Docteur")
    verifie("civilité inconnue refusée", not ok, msg)
    ok, msg = core.definir_client_wifi(DB, "wifi c", "Bouake", "Tra", "Marie", "Mlle")
    verifie("Mlle acceptee", ok and core.client_wifi(DB, "WIFI_C")["civilite"] == "MLLE", msg)

    print("== fiches vendeur ==")
    core.creer_vendeur(DB, "koffi", "0707", "soubre", "alain", "k@ex.com", "wifi a")
    ok, msg = core.maj_vendeur(DB, "KOFFI", {"civilite": "Mademoiselle"})
    verifie("maj_vendeur accepte une saisie libre", ok, msg)
    verifie("et stocke MLLE", core.fiche_vendeur(DB, "KOFFI")["civilite"] == "MLLE",
            str(core.fiche_vendeur(DB, "KOFFI")["civilite"]))
    ok, msg = core.maj_vendeur(DB, "KOFFI", {"civilite": "M."})
    verifie("« M. » devient MR", ok and core.fiche_vendeur(DB, "KOFFI")["civilite"] == "MR", msg)

    print("== plateforme : on choisit, on ne tape pas ==")
    options = portail.options_civilite("MME")
    verifie("trois options", options.count("<option") == 3, options)
    verifie("les trois libelles sont la",
            all(x in options for x in (">Mr<", ">Mme<", ">Mlle<")), options)
    verifie("valeur courante preselectionnee", 'value="MME" selected' in options, options)
    verifie("une ancienne valeur preselectionne le bon code",
            'value="MME" selected' in portail.options_civilite("Madame"),
            portail.options_civilite("Madame"))

    service = core.services(DB)[0] if core.services(DB) else None
    page_service = portail.page_service_web(service, True).decode("utf-8", "replace")
    verifie("la page service ne propose plus un champ libre pour la civilité",
            '<input name="civilite"' not in page_service, "input civilite")
    fiche = core.fiche_vendeur(DB, "KOFFI")
    fiche["ventes"] = core.ventes_periodes(DB, "KOFFI")
    fiche["pertes"] = core.pertes_periodes(DB, "KOFFI")
    page_vendeur = portail.page_vendeur(fiche, core.code_acces(DB, "KOFFI")).decode("utf-8", "replace")
    debut = page_vendeur.find('name="civilite"')
    verifie("la fiche vendeur propose un select de civilité", debut > 0, "pas de civilite")
    extrait = page_vendeur[max(0, debut - 80):debut + 200]
    verifie("avec les trois choix", all(x in extrait for x in ('value="MR"', 'value="MME"',
                                                              'value="MLLE"')), extrait)

    print("== bot : trois boutons ==")
    clavier = ui.kb_civilite()
    callbacks = [b.callback_data for ligne in clavier.inline_keyboard for b in ligne]
    verifie("trois boutons de civilité",
            {"f:v:MR", "f:v:MME", "f:v:MLLE"} <= set(callbacks), str(callbacks))
    verifie("et un retour", "f:back" in callbacks, str(callbacks))
    libelles = [b.text for ligne in clavier.inline_keyboard for b in ligne]
    verifie("libellés Mr / Mme / Mlle", libelles[:3] == ["Mr", "Mme", "Mlle"], str(libelles))

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
