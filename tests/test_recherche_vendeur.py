"""Recherche d'un vendeur dans un service : « nom prenom » doit trouver la fiche.

Ce que l'on verifie :
  - la forme affichee dans la liste (« BADA BADA ») trouve le vendeur, comme « BADA » ;
  - plusieurs mots = tous doivent correspondre (nom + prenom, nom + telephone) ;
  - la recherche reste limitee au service (un vendeur d'une autre zone ne sort pas) ;
  - surtout : SANS session, la page service ne divulgue aucun nom et ne redirige pas.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_recherche_vendeur.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def noms(resultats: list[dict]) -> list[str]:
    return [v["nom"] for v in resultats]


def main() -> None:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    core.definir_client_wifi(DB, "million wifi", "Cocody", "Gabayoko", "Oscar", "Monsieur")
    core.creer_vendeur(DB, "bada", "0749247296", "cocody", "bada", "b@ex.com", "million wifi")
    core.creer_vendeur(DB, "kouassi", "0152272334", "cocody", "alian", "k@ex.com", "million wifi")
    core.creer_vendeur(DB, "alassam", "0799697466", "soubre", "x", "a@ex.com", "wifi alino")
    service = next(s for s in core.services(DB) if s["zone"] == "COCODY")

    print("== recherche tolerante ==")
    verifie("BADA trouve BADA", noms(core.chercher_dans_service(DB, service, "BADA")) == ["BADA"],
            str(noms(core.chercher_dans_service(DB, service, "BADA"))))
    verifie("« BADA BADA » (nom affiche colle tel quel) le trouve aussi",
            noms(core.chercher_dans_service(DB, service, "BADA BADA")) == ["BADA"],
            str(noms(core.chercher_dans_service(DB, service, "BADA BADA"))))
    verifie("minuscules acceptees",
            noms(core.chercher_dans_service(DB, service, "bada bada")) == ["BADA"],
            str(noms(core.chercher_dans_service(DB, service, "bada bada"))))
    verifie("nom + prenom",
            noms(core.chercher_dans_service(DB, service, "KOUASSI ALIAN")) == ["KOUASSI"],
            str(noms(core.chercher_dans_service(DB, service, "KOUASSI ALIAN"))))
    verifie("nom + fragment de telephone",
            noms(core.chercher_dans_service(DB, service, "BADA 0749")) == ["BADA"],
            str(noms(core.chercher_dans_service(DB, service, "BADA 0749"))))
    verifie("sous-chaine de nom",
            noms(core.chercher_dans_service(DB, service, "KOUAS")) == ["KOUASSI"],
            str(noms(core.chercher_dans_service(DB, service, "KOUAS"))))
    verifie("aucun mot ne correspond : liste vide",
            core.chercher_dans_service(DB, service, "ZZZ") == [], "ZZZ")
    verifie("un mot juste et un mot faux : rien",
            core.chercher_dans_service(DB, service, "BADA ZZZ") == [], "BADA ZZZ")
    verifie("motif vide : rien", core.chercher_dans_service(DB, service, "   ") == [], "vide")
    verifie("un vendeur d'une autre zone ne sort pas",
            core.chercher_dans_service(DB, service, "ALASSAM") == [], "hors service")

    print("== pas de fuite sans session ==")
    portail.DB_CLIENT = DB
    page_anonyme = portail.page_service_web(service, False, "", False, "BADA BADA",
                                            core.chercher_dans_service(DB, service, "BADA BADA"))
    texte = page_anonyme.decode("utf-8", "replace")
    verifie("aucun nom de vendeur dans la page anonyme",
            "BADA" not in texte.replace("BADA BADA", ""), "fuite de nom")
    verifie("aucun lien vers une fiche vendeur",
            "/vendeur/" not in texte, "fuite de numero")
    verifie("le message d'administration reste affiche", "réservée" in texte, "message")

    page_connectee = portail.page_service_web(service, True, "", False, "BADA BADA",
                                              core.chercher_dans_service(DB, service, "BADA BADA"))
    texte_connecte = page_connectee.decode("utf-8", "replace")
    verifie("connecte : le vendeur est propose",
            "/vendeur/" in texte_connecte and "BADA" in texte_connecte, "liste")

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
