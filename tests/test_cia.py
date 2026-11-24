"""Contrôle CIA : les trois piliers mesurés sur des données réelles, pas sur des cases.

Ce que l'on verifie :
  - confidentialite : refus sur 24 h seulement (un refus de 2 jours ne compte pas),
    connexions admin/client, comptes clients, etat du verrou ;
  - integrite : validations en attente, empreinte du code en service ;
  - disponibilite : briques actives, incidents ouverts, routeurs joignables ;
  - aucune donnee lue = INCONNU, jamais OK par defaut ;
  - la page se rend et dit ce qu'elle ne peut pas mesurer.
"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_cia.db"
MON = RACINE / "test_cia_monitor.db"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def journal(db: Path, lignes: list[tuple]) -> None:
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "ts INTEGER, bot_id TEXT, action TEXT, vendeur TEXT, montant REAL, detail TEXT)")
        conn.executemany("INSERT INTO events (ts, bot_id, action, vendeur, montant, detail) "
                         "VALUES (?, 'portail', ?, '', 0, '')", lignes)
    conn.close()


def agent(nom: str, sante: str = "actif", age: int = 30) -> dict:
    return {"agent_id": nom, "sante": sante, "age_s": age}


def main() -> None:
    for fichier in (DB, MON):
        fichier.unlink(missing_ok=True)
    core.init_db(DB)
    maintenant = int(time.time())

    print("== confidentialite ==")
    journal(MON, [(maintenant - 60, "ACCES_REFUSE"), (maintenant - 120, "ACCES_REFUSE"),
                  (maintenant - 180, "ACCES_REFUSE"), (maintenant - 3600, "ACCES_AUTORISE"),
                  (maintenant - 7200, "ACCES_AUTORISE"), (maintenant - 900, "CONNEXION_CLIENT"),
                  (maintenant - 3 * 86400, "ACCES_REFUSE")])     # trop vieux : ne compte pas
    core.definir_client_wifi(DB, "wifi a", "Soubre", "Kone", "Awa", "Madame")
    core.definir_mot_de_passe_client(DB, "WIFI_A", "Alino2026!")
    etat = core.etat_cia(DB, MON, [agent(a) for a in ("client", "portail", "surveillance",
                                                      "orchestrateur", "mikrotik")],
                         [], {"ouvert": False}, [], "abc123def456")
    piliers = {p["titre"]: p for p in etat["piliers"]}
    lignes = dict(piliers["Confidentialité"]["lignes"])
    verifie("3 refus sur 24 h (le vieux refus exclu)", lignes["Accès refusés (24 h)"] == "3",
            str(lignes))
    verifie("2 connexions admin acceptees",
            lignes["Connexions admin acceptées (24 h)"] == "2", str(lignes))
    verifie("1 connexion client", lignes["Connexions clients (24 h)"] == "1", str(lignes))
    verifie("1 compte client avec mot de passe",
            lignes["Comptes clients avec mot de passe"] == "1", str(lignes))
    verifie("verrou ferme affiche", lignes["Verrou du routeur"] == "FERMÉ", str(lignes))
    verifie("des refus mettent la confidentialite en ATTENTION",
            piliers["Confidentialité"]["etat"] == "ATTENTION",
            piliers["Confidentialité"]["etat"])

    print("== integrite ==")
    core.creer_approbation(DB, "SUPPRIMER_VENDEUR", "KOFFI", "demande de test")
    etat = core.etat_cia(DB, MON, [agent(a) for a in ("client", "portail")], [], {"ouvert": True},
                         [], "abc123def456")
    piliers = {p["titre"]: p for p in etat["piliers"]}
    lignes = dict(piliers["Intégrité"]["lignes"])
    verifie("empreinte reprise", lignes["Empreinte du code en service"] == "abc123def456", str(lignes))
    verifie("validation en attente comptee", lignes["Validations en attente"] == "1", str(lignes))
    verifie("une validation en attente met l'integrite en ATTENTION",
            piliers["Intégrité"]["etat"] == "ATTENTION", piliers["Intégrité"]["etat"])

    print("== disponibilite ==")
    etat = core.etat_cia(DB, MON, [agent(a) for a in ("client", "portail")], [], {"ouvert": True},
                         [{"zone": "SOUBRE", "etat": "ACTIF"}], "abc")
    dispo = next(p for p in etat["piliers"] if p["titre"] == "Disponibilité")
    verifie("deux briques actives", dict(dispo["lignes"])["Briques actives"] == "2/2", str(dispo))
    verifie("disponibilite OK sans incident ni routeur muet", dispo["etat"] == "OK", str(dispo))

    etat = core.etat_cia(DB, MON, [], [], {"ouvert": True}, [], "abc")
    dispo = next(p for p in etat["piliers"] if p["titre"] == "Disponibilité")
    verifie("surveillance muette : INCONNU, jamais OK", dispo["etat"] == "INCONNU", str(dispo))
    verifie("le motif est ecrit", "muet" in dispo["note"], dispo["note"])

    etat = core.etat_cia(DB, MON, [agent("client", "actif"), agent("portail", "erreur")],
                         [{"id": 1, "cause": "portail muet"}], {"ouvert": True},
                         [{"zone": "SOUBRE", "etat": "HORS-LIGNE"}], "abc")
    dispo = next(p for p in etat["piliers"] if p["titre"] == "Disponibilité")
    verifie("incident ouvert : ATTENTION", dispo["etat"] == "ATTENTION", str(dispo))
    verifie("l'incident est nomme", "incident" in dispo["note"], dispo["note"])
    verifie("verdict global coherent", etat["global"] in ("OK", "ATTENTION"), etat["global"])
    etat = core.etat_cia(DB, MON, [agent("client"), agent("portail")], [], {"ouvert": True},
                         [{"zone": "SOUBRE", "etat": "HORS-LIGNE"}], "abc")
    dispo = next(p for p in etat["piliers"] if p["titre"] == "Disponibilité")
    verifie("routeur muet sans incident : ATTENTION nomme le routeur",
            dispo["etat"] == "ATTENTION" and "routeur" in dispo["note"], dispo["note"])

    print("== brique inactive par choix (routeur verrouille) ==")
    verrouillee = {"agent_id": "mikrotik", "sante": "inactif", "age_s": 20,
                   "detail": "verrouillé : clé du routeur requise (/cle)"}
    etat = core.etat_cia(DB, MON, [agent("client"), agent("portail"), verrouillee], [],
                         {"ouvert": False}, [{"zone": "SOUBRE", "etat": "VERROUILLE"}], "abc")
    dispo = next(p for p in etat["piliers"] if p["titre"] == "Disponibilité")
    lignes = dict(dispo["lignes"])
    verifie("une brique verrouillee n'est pas une panne", dispo["etat"] == "OK", str(dispo))
    verifie("elle est comptee a part", lignes["Inactives par choix (verrou)"] == "1", str(lignes))
    verifie("le motif explique la cle", "/cle" in dispo["note"], dispo["note"])

    print("== base de surveillance absente ==")
    etat_sans = core.etat_cia(DB, RACINE / "nexiste_pas.db", [agent("client")], [], {"ouvert": True},
                              [], "abc")
    verifie("aucune erreur si monitor.db manque",
            dict(etat_sans["piliers"][0]["lignes"])["Accès refusés (24 h)"] == "0", str(etat_sans))

    print("== affichage ==")
    portail.DB_CLIENT = DB
    code = portail.empreinte_code()
    verifie("empreinte du code calculee (12 caracteres)", len(code) == 12 and code.isalnum(), code)
    page = portail.page_cia(etat).decode("utf-8", "replace")
    for attendu in ("Confidentialité", "Intégrité", "Disponibilité", "Relevé du",
                    "lecture seule"):
        verifie(f"la page cite « {attendu} »", attendu in page, attendu)

    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    for fichier in (DB, MON):
        fichier.unlink(missing_ok=True)
    sys.exit(1 if ATTENDU["ko"] else 0)


if __name__ == "__main__":
    main()
