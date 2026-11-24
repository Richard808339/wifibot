"""Solde par coupure : vendu, verse et solde d'un vendeur, par tarif et par periode.

Ce que l'on verifie :
  - chaque coupure du bareme apparait, meme celle qui n'a rien vendu (zero) ;
  - le vendu par coupure est le vrai total des tickets de la periode ;
  - la somme des soldes par coupure egale le solde du vendeur sur la meme fenetre
    (versements globaux repartis au prorata, arrondi au franc) ;
  - les cas limites : aucune vente, versement superieur aux ventes ;
  - le bloc de suivi du bot et la fiche vendeur du portail affichent le detail.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import ui  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_solde_coupure.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def vendre(DB, vendeur: str, coupure: int, nombre: int) -> None:
    """Genere un lot puis vend `nombre` codes de cette coupure."""
    ok, msg, codes = core.generer_lot(DB, vendeur, "MILLION_WIFI", coupure, nombre + 1)
    assert ok, msg
    for code in codes[:nombre]:
        ok, msg = core.vendre_code(DB, code)
        assert ok, msg


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.definir_client_wifi(DB, "million wifi", "Abidjan", "Alino", "Konan")
    core.creer_vendeur(DB, "koffi", "0707", "cocody", "alain", "k@ex.com", "million wifi")

    print("== bareme lu en base ==")
    bareme = [t["coupure"] for t in core.coupures_tarifs(DB)]
    verifie("le bareme remonte les coupures reelles", bareme == [500, 1000, 3500], str(bareme))
    verifie("500 F = 1 jour", core.coupures_tarifs(DB)[0]["duree"] == "1 Jour",
            str(core.coupures_tarifs(DB)[0]))
    verifie("3500 F = 30 jours", core.coupures_tarifs(DB)[2]["duree"] == "30 Jours",
            str(core.coupures_tarifs(DB)[2]))

    print("== soldes par coupure ==")
    vendre(DB, "KOFFI", 500, 3)      # 1500 F
    vendre(DB, "KOFFI", 1000, 1)     # 1000 F
    vendre(DB, "KOFFI", 3500, 1)     # 3500 F
    # ticket a l'ancienne grille : coupure 200 F, plus au bareme mais bien vendue.
    # On reproduit ce que fait une vente : ligne dans tickets ET mise a jour du solde.
    conn = core.connect(DB)
    with conn:
        conn.execute("INSERT INTO tickets (code, vendeur, coupure, duree, ts, statut) "
                     "VALUES ('ANCIEN-200', 'KOFFI', 200, '1 Jour', ?, 'vendu')",
                     (int(time.time()),))
        conn.execute("UPDATE soldes SET total_pris = total_pris + 200, "
                     "dette_actuelle = COALESCE(total_pris, 0) + 200 - COALESCE(total_verse, 0) "
                     "WHERE vendeur = 'KOFFI'")
    conn.close()
    core.verser(DB, "KOFFI", 300)

    lignes = core.solde_par_coupure(DB, "KOFFI", "mois")
    verifie("bareme complet + coupure historique (200 F)",
            [l["coupure"] for l in lignes] == [200, 500, 1000, 3500],
            str([l["coupure"] for l in lignes]))
    par_coupure = {l["coupure"]: l for l in lignes}
    verifie("vendu 200 F = 200", abs(par_coupure[200]["vendu"] - 200) < 0.01,
            str(par_coupure[200]["vendu"]))
    verifie("vendu 500 F = 1500", abs(par_coupure[500]["vendu"] - 1500) < 0.01,
            str(par_coupure[500]["vendu"]))
    verifie("vendu 1000 F = 1000", abs(par_coupure[1000]["vendu"] - 1000) < 0.01,
            str(par_coupure[1000]["vendu"]))
    verifie("vendu 3500 F = 3500", abs(par_coupure[3500]["vendu"] - 3500) < 0.01,
            str(par_coupure[3500]["vendu"]))
    verifie("tickets 500 F = 3", par_coupure[500]["tickets"] == 3, str(par_coupure[500]["tickets"]))
    verifie("duree reprise du bareme", par_coupure[1000]["duree"] == "7 Jours",
            str(par_coupure[1000]["duree"]))
    verifie("une coupure hors bareme n'invente pas de duree", par_coupure[200]["duree"] == "",
            str(par_coupure[200]["duree"]))

    print("== la somme des soldes egale le solde du vendeur ==")
    fiche = core.fiche_vendeur(DB, "KOFFI")
    vendu_total = sum(l["vendu"] for l in lignes)
    solde_total = sum(l["solde"] for l in lignes)
    verifie("vendu total = total_pris du vendeur", abs(vendu_total - fiche["total_pris"]) < 0.01,
            f"{vendu_total} != {fiche['total_pris']}")
    attendu = max(0.0, vendu_total - 300)
    verifie("somme des soldes = vendu - verse", abs(solde_total - attendu) < 0.01,
            f"{solde_total} != {attendu}")
    verifie("aucun solde negatif", all(l["solde"] >= 0 for l in lignes), str(lignes))
    verifie("le solde suit le prorata des ventes",
            par_coupure[3500]["solde"] > par_coupure[500]["solde"]
            > par_coupure[1000]["solde"] > par_coupure[200]["solde"],
            str({k: v["solde"] for k, v in par_coupure.items()}))
    totaux = core.total_solde_coupures(lignes)
    verifie("ligne de totaux coherente",
            abs(totaux["solde"] - solde_total) < 0.01 and totaux["tickets"] == 6, str(totaux))

    print("== coupure historique hors bareme ==")
    verifie("la coupure 200 n'est plus au bareme",
            all(t["coupure"] != 200 for t in core.coupures_tarifs(DB)),
            str(core.coupures_tarifs(DB)))
    verifie("mais elle reste dans le solde du vendeur (elle a ete vendue)",
            any(l["coupure"] == 200 and l["vendu"] == 200 for l in lignes),
            str([(l["coupure"], l["vendu"]) for l in lignes]))

    print("== cas limites ==")
    core.creer_vendeur(DB, "yao", "0708", "cocody", "marie", "y@ex.com", "million wifi")
    sans_vente = core.solde_par_coupure(DB, "YAO", "mois")
    verifie("vendeur sans vente : le bareme seul, aucune division par zero",
            len(sans_vente) == 3 and all(l["solde"] == 0 for l in sans_vente), str(sans_vente))
    vendre(DB, "YAO", 500, 1)
    core.verser(DB, "YAO", 500)          # verse autant que vendu
    verifie("versement egal aux ventes : solde nul",
            all(l["solde"] == 0 for l in core.solde_par_coupure(DB, "YAO", "mois")),
            str(core.solde_par_coupure(DB, "YAO", "mois")))
    core.verser(DB, "YAO", 500)          # verse plus que vendu
    trop = core.solde_par_coupure(DB, "YAO", "mois")
    verifie("versement superieur aux ventes : solde nul, jamais negatif",
            all(l["solde"] == 0 for l in trop), str([(l["coupure"], l["solde"]) for l in trop]))

    print("== periode : jour / semaine / mois ==")
    jour = core.solde_par_coupure(DB, "KOFFI", "jour")
    verifie("la periode jour ne depasse pas le mois",
            sum(l["vendu"] for l in jour) <= vendu_total,
            f"{sum(l['vendu'] for l in jour)} > {vendu_total}")
    verifie("periode inconnue retombe sur le mois",
            core.solde_par_coupure(DB, "KOFFI", "trimestre")[0]["coupure"] == 200, "periode")

    print("== soldes par zone ==")
    creer = core.creer_vendeur(DB, "ade", "0709", "bouake", "paul", "a@ex.com", "million wifi")
    assert creer[0], creer[1]
    vendre(DB, "ADE", 500, 1)                     # 500 F, rien de verse
    zones = {z["zone"]: z for z in core.zones(DB)}
    verifie("les deux zones remontent", {"COCODY", "BOUAKE"} <= set(zones), str(list(zones)))
    for periode in ("jour", "semaine", "mois"):
        somme = sum(c[periode] for c in zones["COCODY"]["coupures"])
        verifie(f"zone {periode} : somme des coupures = solde de la zone",
                abs(somme - zones["COCODY"]["solde"][periode]) < 0.01,
                f"{somme} != {zones['COCODY']['solde'][periode]}")
    verifie("zone COCODY : solde mois = 6200 vendus - 300 verses",
            abs(zones["COCODY"]["solde"]["mois"] - 5900) < 0.01,
            str(zones["COCODY"]["solde"]))
    verifie("zone BOUAKE isolee : son solde ne prend pas celui de COCODY",
            abs(zones["BOUAKE"]["solde"]["mois"] - 500) < 0.01,
            str(zones["BOUAKE"]["solde"]))
    verifie("chaque zone porte le bareme complet",
            [c["coupure"] for c in zones["BOUAKE"]["coupures"]] == [500, 1000, 3500],
            str([c["coupure"] for c in zones["BOUAKE"]["coupures"]]))
    vide = core.soldes_groupe_par_coupure(DB, [])
    verifie("groupe sans vendeur : des zeros, jamais les totaux de la base",
            vide["total"]["mois"] == 0 and vide["coupures"] == [], str(vide))

    print("== affichage ==")
    suivi = core.suivi_vendeur(DB, "KOFFI", "mois")
    verifie("le suivi porte le detail par coupure", len(suivi["coupures"]) == 4, str(len(suivi["coupures"])))
    texte = ui.bloc_suivi(suivi)
    verifie("le bot affiche le bloc par coupure", "Par coupure" in texte, texte[:200])
    verifie("le bot donne le solde de la coupure 500", "500 F" in texte, texte)
    verifie("la mention du prorata est visible", "prorata" in texte, texte)

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
