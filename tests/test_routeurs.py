"""Routeurs par zone : un MikroTik par zone, état par zone, et verrou respecté.

Ce que l'on verifie :
  - declaration/validation (zone et hote obligatoires, port plausible) et remplacement ;
  - un battement ecrit l'etat de SA zone seulement (aucun effet sur les autres) ;
  - un battement ne cree pas de zone fantome apres suppression du routeur ;
  - etat_routeurs : VERROUILLE si le verrou est ferme, INCONNU si le battement est trop vieux ;
  - la page /routeurs affiche les zones, les hotes et l'etat.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_routeurs.db"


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
    verrou_ouvert = {"verrouille": False, "ouvert": True}

    print("== declaration ==")
    verifie("zone vide refusee", not core.definir_routeur(DB, "", "10.10.10.1")[0], "zone")
    verifie("hote vide refuse", not core.definir_routeur(DB, "SOUBRE", "  ")[0], "hote")
    verifie("port nul refuse", not core.definir_routeur(DB, "SOUBRE", "10.10.10.1", 0)[0], "port")
    verifie("port texte refuse", not core.definir_routeur(DB, "SOUBRE", "10.10.10.1", "api")[0],
            "port texte")
    ok, msg = core.definir_routeur(DB, "soubre", "10.10.10.1", 8728, "wifibot")
    verifie("routeur de SOUBRE enregistre", ok, msg)
    ok, msg = core.definir_routeur(DB, "cocody", "10.20.30.1", 8729, "wifibot")
    verifie("routeur de COCODY enregistre", ok, msg)
    liste = core.routeurs(DB)
    verifie("deux routeurs, un par zone", [r["zone"] for r in liste] == ["COCODY", "SOUBRE"],
            str([r["zone"] for r in liste]))
    soubre = next(r for r in liste if r["zone"] == "SOUBRE")
    verifie("hote/port/utilisateur conserves",
            soubre["hote"] == "10.10.10.1" and soubre["port"] == 8728
            and soubre["utilisateur"] == "wifibot", str(soubre))

    print("== remplacement (pas de doublon) ==")
    core.definir_routeur(DB, "SOUBRE", "10.10.10.2", 8729, "wifibot2")
    liste = core.routeurs(DB)
    verifie("toujours deux lignes", len(liste) == 2, str(len(liste)))
    soubre = next(r for r in liste if r["zone"] == "SOUBRE")
    verifie("le nouvel hote remplace l'ancien",
            soubre["hote"] == "10.10.10.2" and soubre["port"] == 8729, str(soubre))

    print("== battements par zone ==")
    verifie("battement accepte pour une zone connue",
            core.battement_routeur(DB, "SOUBRE", True, "4 connecté(s)", 4) is True, "battement")
    etats = {e["zone"]: e for e in core.etat_routeurs(DB, verrou_ouvert)}
    verifie("SOUBRE actif", etats["SOUBRE"]["etat"] == "ACTIF", str(etats["SOUBRE"]))
    verifie("COCODY reste inconnu (aucun battement)", etats["COCODY"]["etat"] == "INCONNU",
            str(etats["COCODY"]))
    verifie("les actifs sont remontes", etats["SOUBRE"]["actifs"] == 4, str(etats["SOUBRE"]))
    verifie("age du battement calcule", etats["SOUBRE"]["age_s"] is not None
            and etats["SOUBRE"]["age_s"] < 60, str(etats["SOUBRE"]["age_s"]))
    core.battement_routeur(DB, "SOUBRE", False, "ErreurMikroTik: timeout")
    etats = {e["zone"]: e for e in core.etat_routeurs(DB, verrou_ouvert)}
    verifie("SOUBRE hors-ligne", etats["SOUBRE"]["etat"] == "HORS-LIGNE", str(etats["SOUBRE"]))
    verifie("le detail d'erreur est conserve", "timeout" in etats["SOUBRE"]["detail"],
            etats["SOUBRE"]["detail"])

    print("== verrou et fraicheur ==")
    verrou_ferme = {"verrouille": True, "ouvert": False}
    etats = {e["zone"]: e for e in core.etat_routeurs(DB, verrou_ferme)}
    verifie("verrou ferme : toutes les zones VERROUILLE",
            all(e["etat"] == "VERROUILLE" for e in etats.values()), str(etats))
    verifie("verrouille n'est pas joignable",
            all(e["joignable"] is False for e in etats.values()), str(etats))
    vieux = int(time.time()) - 3600
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE routeurs SET dernier_battement = ?, etat = 'ACTIF' WHERE zone = 'COCODY'",
                     (vieux,))
    conn.close()
    etats = {e["zone"]: e for e in core.etat_routeurs(DB, verrou_ouvert)}
    verifie("battement vieux de 1 h : INCONNU, jamais ACTIF", etats["COCODY"]["etat"] == "INCONNU",
            str(etats["COCODY"]))

    print("== suppression ==")
    verifie("suppression reussie", core.supprimer_routeur(DB, "SOUBRE") is True, "suppression")
    verifie("suppression d'une zone absente : False",
            core.supprimer_routeur(DB, "SOUBRE") is False, "double suppression")
    verifie("battement d'une zone supprimee refuse",
            core.battement_routeur(DB, "SOUBRE", True) is False, "battement fantome")
    verifie("aucune zone fantome recreee", [r["zone"] for r in core.routeurs(DB)] == ["COCODY"],
            str([r["zone"] for r in core.routeurs(DB)]))

    print("== affichage ==")
    portail.DB_CLIENT = DB
    page = portail.page_routeurs(core.etat_routeurs(DB, verrou_ouvert),
                                 core.zones_connues(DB)).decode("utf-8", "replace")
    verifie("la page cite COCODY", "COCODY" in page, "zone")
    verifie("la page cite l'hote", "10.20.30.1" in page, "hote")
    verifie("la page explique le verrou", "VERROUILLE" in page, "verrou")
    verifie("le formulaire est present", 'name="hote"' in page, "formulaire")

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
