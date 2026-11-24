"""Annuaire : clients regroupes par pays et par ville, avec leurs vendeurs.

Ce que l'on verifie :
  - un client porte son nom, son prenom, son numero et la liste de SES vendeurs ;
  - le rattachement se fait par le Wi-Fi du vendeur, jamais par la zone ;
  - un vendeur actif sans client connu est signale a part, pas fondu dans une ville ;
  - le regroupement pays -> ville compte correctement clients et vendeurs actifs ;
  - le pays par defaut est la Cote d'Ivoire, et il n'ecrase pas une valeur saisie ;
  - la page de l'annuaire et le tableau de bord affichent bien les noms et numeros.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_annuaire.db"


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

    print("== fiches clients ==")
    ok, msg = core.definir_client_wifi(DB, "million wifi", "Abidjan", "Gabayoko", "Oscar",
                                       "Monsieur", "0701020304")
    verifie("client cree", ok, msg)
    ok, msg = core.definir_client_wifi(DB, "wifi alino", "Soubre", "Cisse", "Nouffou",
                                       "Monsieur", "0705060708")
    verifie("second client cree", ok, msg)

    print("== vendeurs rattaches ==")
    core.creer_vendeur(DB, "koffi", "0102030405", "abidjan", "alain", "k@ex.com", "million wifi")
    core.creer_vendeur(DB, "kouassi", "0152272334", "abidjan", "alian", "ko@ex.com", "million wifi")
    core.creer_vendeur(DB, "bada", "0749247296", "soubre", "bada", "b@ex.com", "wifi alino")
    # vendeur sans client : Wi-Fi inconnu, il doit etre signale, pas rattache au hasard
    core.creer_vendeur(DB, "orphelin", "0799999999", "abidjan", "paul", "o@ex.com", "wifi inconnu")

    clients = {c["nom_wifi"]: c for c in core.clients_detail(DB)}
    verifie("deux clients", len(clients) == 2, str(list(clients)))
    million = clients["MILLION_WIFI"]
    verifie("nom et prenom du client", million["nom_client"] == "GABAYOKO"
            and million["prenom_client"] == "OSCAR", str(million))
    verifie("numero du client", million["numero"] == "0701020304", str(million["numero"]))
    verifie("deux vendeurs rattaches a MILLION_WIFI",
            sorted(v["nom"] for v in million["vendeurs"]) == ["KOFFI", "KOUASSI"],
            str([v["nom"] for v in million["vendeurs"]]))
    verifie("le vendeur d'un autre Wi-Fi n'est pas dans ce client",
            all(v["wifi"] == "MILLION_WIFI" for v in million["vendeurs"]), str(million["vendeurs"]))
    verifie("telephone du vendeur remonte",
            any(v["telephone"] == "0102030405" for v in million["vendeurs"]),
            str(million["vendeurs"]))
    verifie("compte des vendeurs actifs", million["nb_vendeurs_actifs"] == 2,
            str(million["nb_vendeurs_actifs"]))

    print("== vendeur sans client ==")
    orphelins = core.vendeurs_sans_client(DB)
    verifie("l'orphelin est signale", [v["nom"] for v in orphelins] == ["ORPHELIN"], str(orphelins))

    print("== regroupement pays / ville ==")
    annuaire = core.annuaire_clients(DB)
    verifie("un seul pays", [p["pays"] for p in annuaire] == ["COTE D IVOIRE"],
            str([p["pays"] for p in annuaire]))
    pays = annuaire[0]
    verifie("deux villes", [v["ville"] for v in pays["villes"]] == ["ABIDJAN", "SOUBRE"],
            str([v["ville"] for v in pays["villes"]]))
    verifie("clients et vendeurs actifs du pays", pays["clients"] == 2 and pays["vendeurs"] == 3,
            str((pays["clients"], pays["vendeurs"])))
    abidjan = pays["villes"][0]
    verifie("ABIDJAN porte un client", len(abidjan["clients"]) == 1, str(len(abidjan["clients"])))

    print("== pays par defaut et pays saisi ==")
    ok, msg = core.definir_client_wifi(DB, "wifi dakar", "Dakar", "Ndiaye", "Awa",
                                       "Madame", "0777000000", "SENEGAL")
    verifie("client hors Cote d'Ivoire cree", ok, msg)
    verifie("le pays saisi est conserve",
            core.client_wifi(DB, "WIFI_DAKAR")["pays"] == "SENEGAL",
            str(core.client_wifi(DB, "WIFI_DAKAR")))
    verifie("deux pays dans l'annuaire",
            [p["pays"] for p in core.annuaire_clients(DB)] == ["COTE D IVOIRE", "SENEGAL"],
            str([p["pays"] for p in core.annuaire_clients(DB)]))
    ok, msg = core.definir_client_wifi(DB, "wifi dakar", "", "", "", "", "")
    verifie("une mise a jour vide n'efface pas le pays",
            core.client_wifi(DB, "WIFI_DAKAR")["pays"] == "SENEGAL",
            str(core.client_wifi(DB, "WIFI_DAKAR")))

    print("== affichage ==")
    page = portail.page_annuaire(core.annuaire_clients(DB), core.vendeurs_sans_client(DB))
    texte = page.decode("utf-8", "replace")
    verifie("la page cite le pays", "COTE D IVOIRE" in texte, texte[:200])
    verifie("la page cite les villes", "ABIDJAN" in texte and "SOUBRE" in texte, "villes")
    verifie("la page donne le nom du client", "GABAYOKO" in texte, "nom client")
    verifie("la page donne le numero du client", "0701020304" in texte, "numero client")
    verifie("la page donne le numero du vendeur", "0152272334" in texte, "numero vendeur")
    verifie("la section vendeurs sans client est affichee", "Vendeurs sans client" in texte,
            "orphelins")
    sans_orphelin = portail.page_annuaire(core.annuaire_clients(DB), []).decode("utf-8", "replace")
    verifie("aucune section orpheline quand il n'y en a pas",
            "Vendeurs sans client" not in sans_orphelin, "orphelins vides")

    print("== tableau de bord : vendeurs ==")
    portail.DB_CLIENT = DB
    ok, msg, lot = core.generer_lot(DB, "koffi", "MILLION_WIFI", 500, 2)
    verifie("lot de 500 F genere", ok, msg)
    core.vendre_code(DB, lot[0])
    fiches = core.fiches_tous(DB)
    page = portail.page_bord(fiches, [], [], etat_agents=[], les_zones=core.zones(DB),
                             attente=[], les_services=[])
    tableau = page.decode("utf-8", "replace")
    for entete in ("Tickets jour", "Montant jour", "Solde jour", "Solde semaine",
                   "Solde mois", "Total par coupure"):
        verifie(f"colonne « {entete} » presente", entete in tableau, entete)
    verifie("le detail par coupure cite les 500 F", "500 F</b> : 1 ticket(s)" in tableau,
            "detail coupure")
    verifie("le detail donne le reste a verser", "reste 500 F" in tableau, "reste")
    verifie("les zones ne montrent plus les montants",
            "<th>Zone</th><th>Vendeurs</th></tr>" in tableau, "en-tete zones")

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    DB.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
