"""Tests hors ligne : base metier + claviers. Aucun appel Telegram.

    .venv\\Scripts\\python.exe tests\\test_core.py
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import ui    # noqa: E402

DB = RACINE / "test_scratch.db"
echecs = 0


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    global echecs
    if condition:
        print(f"  OK   {nom}")
    else:
        echecs += 1
        print(f"  ECHEC {nom} {detail}")


def main() -> int:
    if DB.exists():
        DB.unlink()
    core.init_db(DB)

    print("== vendeurs ==")
    ok, msg = core.creer_vendeur(DB, "koffi")
    verifie("creation vendeur", ok and "KOFFI" in msg, msg)
    ok, msg = core.creer_vendeur(DB, "KOFFI")
    verifie("doublon refuse", not ok, msg)
    ok, _ = core.creer_vendeur(DB, "K")
    verifie("nom trop court refuse", not ok)
    verifie("liste = 1", [v["nom"] for v in core.lister_vendeurs(DB)] == ["KOFFI"])
    verifie("recherche 'kof'", [v["nom"] for v in core.rechercher(DB, "kof")] == ["KOFFI"])
    verifie("recherche 'zzz' vide", core.rechercher(DB, "zzz") == [])

    print("== stock et tickets ==")
    ok, msg = core.attribuer_lot(DB, "KOFFI", 500, 10)
    verifie("lot 10x500", ok, msg)
    ok, msg, _ = core.creer_tickets(DB, "KOFFI", 500, 999)
    verifie("stock insuffisant refuse", not ok, msg)
    ok, msg, codes = core.creer_tickets(DB, "KOFFI", 500, 3)
    verifie("3 tickets crees", ok and len(codes) == 3, msg)
    verifie("codes uniques", len(set(codes)) == 3, str(codes))
    f = core.fiche_vendeur(DB, "KOFFI")
    restant = f["stock"][0]["quantite_donnee"] - f["stock"][0]["quantite_coupee"]
    verifie("stock restant = 7", restant == 7, f"restant={restant}")
    verifie("dette = 1500 F", abs(f["dette"] - 1500) < 1e-6, str(f["dette"]))
    verifie("nb tickets = 3", f["nb_tickets"] == 3)

    print("== versements ==")
    ok, msg = core.verser(DB, "KOFFI", 1000)
    verifie("versement 1000", ok, msg)
    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("dette restante = 500", abs(f["dette"] - 500) < 1e-6, str(f["dette"]))
    ok, msg = core.verser(DB, "KOFFI", 1000)
    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("trop-percu signale", ok and abs(f["dette"] + 500) < 1e-6, f"dette={f['dette']}")
    ok, msg = core.verser(DB, "INCONNU", 100)
    verifie("versement vendeur inconnu refuse", not ok, msg)

    print("== tarifs ==")
    ok, msg = core.modifier_tarif(DB, 1000, 1200)
    verifie("tarif 1000 modifie", ok and core.prix_de(DB, 1000) == 1200.0, msg)
    ok, msg = core.attribuer_lot(DB, "KOFFI", 1000, 2)
    verifie("lot 2x1000", ok, msg)
    core.creer_tickets(DB, "KOFFI", 1000, 2)
    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("dette tient compte du nouveau prix", abs(f["dette"] - (1200 * 2 - 500)) < 1e-6, str(f["dette"]))

    print("== bilan et stats ==")
    rows = core.bilan_global(DB)
    verifie("bilan 1 ligne", len(rows) == 1)
    st = core.stats(DB)
    verifie("stats coherentes", st["vendeurs"] == 1 and st["tickets"] == 5, str(st))
    verifie("historique non vide", len(core.historique(DB)) >= 4)

    print("== contact et zone (base separee) ==")
    DB2 = RACINE / "test_contacts.db"
    DB2.unlink(missing_ok=True)
    core.init_db(DB2)
    ok, msg = core.creer_vendeur(DB2, "alino", "0707070707", "cocody")
    verifie("vendeur avec contact", ok, msg)
    f2 = core.fiche_vendeur(DB2, "ALINO")
    verifie("telephone enregistre", f2["telephone"] == "0707070707", f2["telephone"])
    verifie("zone enregistree", f2["zone"] == "COCODY", f2["zone"])
    verifie("recherche par telephone", [v["nom"] for v in core.rechercher(DB2, "0707")] == ["ALINO"])
    verifie("recherche par zone", [v["nom"] for v in core.rechercher(DB2, "cocody")] == ["ALINO"])
    verifie("recherche par nom", [v["nom"] for v in core.rechercher(DB2, "ali")] == ["ALINO"])
    texte = ui.texte_vendeur(f2)
    verifie("fiche affiche contact et zone", "0707070707" in texte and "COCODY" in texte)
    recap = ui.texte_recap({"nom": "ALINO", "telephone": "0707", "zone": "COCODY"})
    verifie("recapitulatif complet", "ALINO" in recap and "0707" in recap and "COCODY" in recap)
    verifie("clavier recap a Enregistrer", "v:save" in [b.callback_data for r in ui.kb_recap().inline_keyboard for b in r])
    DB2.unlink(missing_ok=True)

    print("== modification, suppression, migration ==")
    DB3 = RACINE / "test_maj.db"
    DB3.unlink(missing_ok=True)
    core.init_db(DB3)
    core.creer_vendeur(DB3, "koffi", "0707", "cocody", "Alain", "k@ex.com")
    ok, msg = core.maj_vendeur(DB3, "KOFFI", {"telephone": "0101", "email": "new@ex.com"})
    f3 = core.fiche_vendeur(DB3, "KOFFI")
    verifie("maj telephone + email", ok and f3["telephone"] == "0101" and f3["email"] == "new@ex.com", msg)
    core.attribuer_lot(DB3, "KOFFI", 500, 2)
    core.creer_tickets(DB3, "KOFFI", 500, 1)
    ok, msg = core.maj_vendeur(DB3, "KOFFI", {"nom": "koffi2"})
    f4 = core.fiche_vendeur(DB3, "KOFFI2")
    verifie("renommage propage tickets et dette",
            ok and f4["nb_tickets"] == 1 and abs(f4["dette"] - 500) < 1e-6, str(f4))
    ok, msg = core.maj_vendeur(DB3, "KOFFI2", {"email": "pasunemail"})
    verifie("email invalide refuse en maj", not ok, msg)
    ok, msg = core.supprimer_vendeur(DB3, "KOFFI2")
    verifie("suppression retire des listes", ok and core.lister_vendeurs(DB3) == [], msg)
    verifie("historique conserve apres suppression",
            any(h["type_action"] == "SUPPRESSION" for h in core.historique(DB3)))
    ok, msg = core.supprimer_vendeur(DB3, "KOFFI2")
    verifie("double suppression refusee", not ok, msg)

    DB4 = RACINE / "test_migration.db"
    DB4.unlink(missing_ok=True)
    import sqlite3 as _sq
    ancienne = _sq.connect(DB4)
    ancienne.execute("CREATE TABLE vendeurs (nom TEXT PRIMARY KEY, actif INTEGER DEFAULT 1, cree_le TEXT)")
    ancienne.commit()
    ancienne.close()
    core.init_db(DB4)                       # doit ajouter telephone/zone/prenom/email
    _verif = _sq.connect(DB4)
    colonnes = {r[1] for r in _verif.execute("PRAGMA table_info(vendeurs)")}
    _verif.close()
    verifie("migration base ancienne", {"telephone", "zone", "prenom", "email"} <= colonnes, str(colonnes))
    DB3.unlink(missing_ok=True)
    DB4.unlink(missing_ok=True)

    print("== convention de nommage (WiFi d'abord) ==")
    verifie("espaces -> underscore", core.normaliser("Kouame Jean") == "KOUAME_JEAN",
            core.normaliser("Kouame Jean"))
    verifie("accents retires", core.normaliser("Kouamé") == "KOUAME", core.normaliser("Kouamé"))
    verifie("wifi normalise", core.normaliser("Wifi Alino") == "WIFI_ALINO", core.normaliser("Wifi Alino"))
    verifie("symboles nettoyes", core.normaliser("Wi-fi /  Alino!!") == "WI_FI_ALINO",
            core.normaliser("Wi-fi /  Alino!!"))
    etiquette = core.libelle("million wifi", "soubré", "kouame", "jean")
    verifie("libelle : wifi puis zone puis vendeur",
            etiquette == "MILLION_WIFI - SOUBRE - KOUAME_JEAN", etiquette)
    verifie("libelle sans zone", core.libelle("MILLION_WIFI", "", "saliou") == "MILLION_WIFI - SALIOU",
            core.libelle("MILLION_WIFI", "", "saliou"))
    DB5 = RACINE / "test_noms.db"
    DB5.unlink(missing_ok=True)
    core.init_db(DB5)
    ok, msg = core.creer_vendeur(DB5, "kouame jean")
    verifie("nom normalise a la creation",
            ok and core.fiche_vendeur(DB5, "KOUAME_JEAN")["nom"] == "KOUAME_JEAN", msg)
    DB5.unlink(missing_ok=True)

    print("== compteurs jour / semaine / mois ==")
    DB6 = RACINE / "test_periodes.db"
    DB6.unlink(missing_ok=True)
    core.init_db(DB6)
    core.creer_vendeur(DB6, "period", "0707", "zone")
    core.attribuer_lot(DB6, "PERIOD", 500, 20)
    core.creer_tickets(DB6, "PERIOD", 500, 4)
    v = core.ventes_periodes(DB6, "PERIOD")
    verifie("tickets du jour = 4", v["jour"]["tickets"] == 4, str(v))
    verifie("montant du jour = 2000 F", abs(v["jour"]["montant"] - 2000) < 1e-6, str(v))
    p = core.pertes_periodes(DB6, "PERIOD")
    verifie("perte du jour = 2000 F (rien encaisse)", abs(p["jour"] - 2000) < 1e-6, str(p))
    core.verser(DB6, "PERIOD", 1500)
    p = core.pertes_periodes(DB6, "PERIOD")
    verifie("perte apres versement = 500 F", abs(p["jour"] - 500) < 1e-6, str(p))
    verifie("perte identique semaine/mois", abs(p["semaine"] - 500) < 1e-6 and abs(p["mois"] - 500) < 1e-6, str(p))
    DB6.unlink(missing_ok=True)

    print("== champ Wi-Fi ==")
    DB7 = RACINE / "test_wifi.db"
    DB7.unlink(missing_ok=True)
    core.init_db(DB7)
    ok, msg = core.creer_vendeur(DB7, "kouame", "0707", "soubré", "jean", "k@ex.com", "million wifi")
    verifie("vendeur cree avec Wi-Fi", ok, msg)
    f7 = core.fiche_vendeur(DB7, "KOUAME")
    verifie("Wi-Fi normalise", f7["wifi"] == "MILLION_WIFI", str(f7))
    verifie("identite construite sur son Wi-Fi",
            core.libelle(f7["wifi"], f7["zone"], f7["nom"], f7["prenom"])
            == "MILLION_WIFI - SOUBRE - KOUAME_JEAN",
            core.libelle(f7["wifi"], f7["zone"], f7["nom"], f7["prenom"]))
    core.maj_vendeur(DB7, "KOUAME", {"wifi": "wifi alino"})
    verifie("Wi-Fi modifiable", core.fiche_vendeur(DB7, "KOUAME")["wifi"] == "WIFI_ALINO",
            core.fiche_vendeur(DB7, "KOUAME")["wifi"])
    DB7.unlink(missing_ok=True)

    print("== claviers / textes ==")
    kb = ui.menu_principal("MILLION")
    boutons = [b.callback_data for row in kb.inline_keyboard for b in row]
    verifie("menu principal 10 entrees (Rapports et agents inclus)", len(boutons) == 10, str(boutons))
    verifie("Rapports present pour l'admin", "rep:demander" in boutons, str(boutons))
    verifie("agents presents pour l'admin",
            {"ag:rang", "ag:zones", "reset:demander"} <= set(boutons), str(boutons))
    kb = ui.menu_principal("MILLION", admin=False)
    verifie("Rapports absent pour un vendeur",
            "rep:demander" not in [b.callback_data for row in kb.inline_keyboard for b in row])
    kb = ui.liste_vendeurs(["A", "B", "C"])
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    verifie("liste vendeurs -> cartes + retour", "v:card:A" in datas and "v:menu" in datas, str(datas))
    kb = ui.fiche_vendeur("KOFFI")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    verifie("fiche vendeur a 4 actions", {"v:lot:KOFFI", "v:mk:KOFFI", "p:new:KOFFI", "v:stock:KOFFI"} <= set(datas), str(datas))
    kb = ui.choix_coupure(core.tarifs(DB), "t:newc")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    verifie("choix coupure 3 tarifs",
            {"t:newc:500", "t:newc:1000", "t:newc:3500"} <= set(datas), str(datas))
    texte = ui.texte_vendeur(core.fiche_vendeur(DB, "KOFFI"))
    verifie("texte fiche contient dette", "Dette" in texte and "KOFFI" in texte)

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if echecs == 0 else f"{echecs} echec(s)")
    return 0 if echecs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
