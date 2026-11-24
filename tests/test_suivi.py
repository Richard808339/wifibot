"""Suivi des ventes, codes par vendeur/client, comptes admin par client.

Ce que l'on verifie :
  - le suivi par vendeur (vendu sur la periode, avance et manquant en soldes) et les totaux ;
  - la generation d'un lot de codes uniques rattaches au vendeur ET au client Wi-Fi ;
  - le cycle d'un code : disponible -> utilise (vente, dette) ou expire, jamais l'inverse ;
  - le compte administrateur d'un client : hache en base, verifiable, effacable.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import core  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_suivi.db"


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

    print("== client Wi-Fi ==")
    ok, msg = core.definir_client_wifi(DB, "million wifi", "Abidjan", "Alino", "Konan")
    verifie("client enregistre", ok, msg)
    client = core.client_wifi(DB, "MILLION_WIFI")
    verifie("ville conservee", client["ville"] == "ABIDJAN", str(client))
    verifie("nom du client conserve", client["nom_client"] == "ALINO", str(client))
    core.definir_client_wifi(DB, "MILLION_WIFI", "", "", "")
    verifie("une mise a jour vide n'efface rien",
            core.ville_de(DB, "MILLION_WIFI") == "ABIDJAN", core.ville_de(DB, "MILLION_WIFI"))

    core.creer_vendeur(DB, "koffi", "0707", "cocody", "alain", "k@ex.com", "million wifi")
    core.creer_vendeur(DB, "yao", "0708", "cocody", "marie", "y@ex.com", "million wifi")
    villes = {c["wifi"]: c["ville"] for c in core.clients(DB)}
    verifie("la ville remonte dans clients()", villes.get("MILLION_WIFI") == "ABIDJAN", str(villes))

    print("== generation d'un lot de codes ==")
    avant = core.fiche_vendeur(DB, "KOFFI")
    ok, msg, codes = core.generer_lot(DB, "koffi", "MILLION_WIFI", 500, 20)
    verifie("lot genere", ok and len(codes) == 20, msg)
    verifie("codes uniques", len(set(codes)) == 20, str(len(set(codes))))
    verifie("codes au bon format", all(c.startswith("MW500-") for c in codes), codes[:2])
    verifie("generer ne cree pas de dette",
            core.fiche_vendeur(DB, "KOFFI")["dette"] == avant["dette"],
            str(core.fiche_vendeur(DB, "KOFFI")["dette"]))
    solde = core.solde_codes(DB, vendeur="KOFFI", client_wifi_nom="MILLION_WIFI")
    verifie("20 disponibles", solde["disponible"] == 20 and solde["utilise"] == 0, str(solde))

    autre = core.generer_lot(DB, "yao", "MILLION_WIFI", 500, 5)
    verifie("un second vendeur a son propre lot", autre[0] and len(autre[2]) == 5, autre[1])
    verifie("aucune collision entre vendeurs",
            not (set(codes) & set(autre[2])), "collision")

    print("== vente d'un code ==")
    ok, msg = core.vendre_code(DB, codes[0])
    verifie("vente acceptee", ok, msg)
    fiche = core.fiche_vendeur(DB, "KOFFI")
    verifie("la dette augmente du prix", abs(fiche["dette"] - 500.0) < 0.01, str(fiche["dette"]))
    verifie("le total pris augmente", abs(fiche["total_pris"] - 500.0) < 0.01, str(fiche["total_pris"]))
    solde = core.solde_codes(DB, vendeur="KOFFI")
    verifie("19 disponibles, 1 utilise", solde["disponible"] == 19 and solde["utilise"] == 1, str(solde))
    ok, msg = core.vendre_code(DB, codes[0])
    verifie("un code ne se vend pas deux fois", not ok, msg)
    ok, msg = core.marquer_code(DB, codes[0], "expire")
    verifie("un code vendu ne s'expire pas", not ok, msg)

    print("== expiration ==")
    ok, msg = core.marquer_code(DB, codes[1], "expire")
    verifie("code expire", ok, msg)
    solde = core.solde_codes(DB, vendeur="KOFFI")
    verifie("compte des statuts", solde["disponible"] == 18 and solde["expire"] == 1
            and solde["total"] == 20, str(solde))

    print("== suivi par vendeur et totaux ==")
    suivi = core.suivi_vendeur(DB, "KOFFI", "mois")
    verifie("vendu de la periode = prix du code vendu", abs(suivi["vendu"] - 500.0) < 0.01,
            str(suivi["vendu"]))
    verifie("avance = verse (0)", suivi["avance"] == 0.0, str(suivi["avance"]))
    verifie("manquant = dette", abs(suivi["manquant"] - 500.0) < 0.01, str(suivi["manquant"]))
    core.verser(DB, "KOFFI", 50)
    suivi = core.suivi_vendeur(DB, "KOFFI", "mois")
    verifie("apres versement, avance bouge", abs(suivi["avance"] - 50.0) < 0.01, str(suivi["avance"]))
    verifie("et le manquant diminue", abs(suivi["manquant"] - 450.0) < 0.01, str(suivi["manquant"]))

    global_ = core.suivi_global(DB, "semaine")
    verifie("une ligne par vendeur actif", len(global_["lignes"]) == 2, str(len(global_["lignes"])))
    totaux = global_["totaux"]
    for cle in ("vendu", "tickets", "avance", "manquant", "total_pris"):
        attendu = sum(l[cle] for l in global_["lignes"])
        verifie(f"total {cle} = somme des lignes", abs(totaux[cle] - attendu) < 0.01,
                f"{totaux[cle]} != {attendu}")
    verifie("total des codes = somme", totaux["codes"]["total"] == 25, str(totaux["codes"]))

    print("== compte administrateur par client ==")
    ok, msg = core.definir_compte_admin(DB, "MILLION_WIFI", "admin_alino", "MotDePasse2026", par=42)
    verifie("compte defini", ok, msg)
    ok, msg = core.definir_compte_admin(DB, "MILLION_WIFI", "admin_alino", "court")
    verifie("mot de passe trop court refuse", not ok, msg)
    verifie("bon couple accepte",
            core.verifier_compte_admin(DB, "MILLION_WIFI", "admin_alino", "MotDePasse2026"))
    verifie("mauvais mot de passe refuse",
            not core.verifier_compte_admin(DB, "MILLION_WIFI", "admin_alino", "MotDePasse2027"))
    verifie("mauvais identifiant refuse",
            not core.verifier_compte_admin(DB, "MILLION_WIFI", "admin", "MotDePasse2026"))
    verifie("autre client non concerne",
            not core.verifier_compte_admin(DB, "AUTRE_WIFI", "admin_alino", "MotDePasse2026"))
    fiche_compte = core.compte_admin(DB, "MILLION_WIFI")
    verifie("le compte ne rend pas l'empreinte", "empreinte" not in fiche_compte, str(fiche_compte))
    verifie("auteur conserve", fiche_compte["par"] == 42, str(fiche_compte))
    verifie("mot de passe absent du fichier",
            "MotDePasse2026".encode() not in DB.read_bytes())

    verifie("compte efface", core.effacer_compte_admin(DB, "MILLION_WIFI"))
    verifie("plus d'acces apres effacement",
            not core.verifier_compte_admin(DB, "MILLION_WIFI", "admin_alino", "MotDePasse2026"))
    verifie("effacer deux fois = faux", not core.effacer_compte_admin(DB, "MILLION_WIFI"))

    print("== compte du client : priorite sur le .env ==")
    core.definir_compte_admin(DB, "MILLION_WIFI", "admin", "AdminDuClient2026", par=7)
    verifie("mot de passe du client reconnu",
            core.verifier_mot_de_passe_admin(DB, "MILLION_WIFI", "AdminDuClient2026"))
    verifie("mot de passe du .env non reconnu quand un compte existe",
            not core.verifier_mot_de_passe_admin(DB, "MILLION_WIFI", "mot-de-passe-du-env"))
    verifie("cle trouvee par nom du bot",
            core.cle_compte_admin(DB, "MILLION_WIFI_0777643588") == "MILLION_WIFI",
            core.cle_compte_admin(DB, "MILLION_WIFI_0777643588"))
    core.effacer_compte_admin(DB, "MILLION_WIFI")
    verifie("apres retrait, repli .env",
            not core.verifier_mot_de_passe_admin(DB, "MILLION_WIFI", "AdminDuClient2026"))

    print("== totaux par fenetre (page service) ==")
    ok, msg = core.vendre_code(DB, codes[2])
    verifie("seconde vente", ok, msg)
    conn = core.connect(DB)                 # cette vente date de 10 jours
    with conn:
        conn.execute("UPDATE tickets SET ts = ? WHERE code = ?",
                     (int(time.time()) - 10 * 86400, codes[2]))
    conn.close()
    deux = core.totaux_fenetre(DB, 2)
    verifie("2 jours : une seule vente", abs(deux["vendu"] - 500) < 0.01, str(deux))
    trente = core.totaux_fenetre(DB, 30)
    verifie("30 jours : les deux ventes", abs(trente["vendu"] - 1000) < 0.01, str(trente))
    verifie("avance de la fenetre = versements recents", abs(trente["avance"] - 50) < 0.01,
            str(trente))
    verifie("manquant = vendu - avance", abs(trente["manquant"] - 950) < 0.01, str(trente))
    conn = core.connect(DB)                 # versement d'il y a 60 jours : hors fenetre
    with conn:
        conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure, ts) "
                     "VALUES ('KOFFI', 'VERSER', 500, '01/01/2020', ?)",
                     (int(time.time()) - 60 * 86400,))
    conn.close()
    verifie("versement hors fenetre ignore",
            abs(core.totaux_fenetre(DB, 30)["avance"] - 50) < 0.01,
            str(core.totaux_fenetre(DB, 30)))
    limites = core.totaux_service(DB, {"vendeurs": [{"nom": "KOFFI"}]}, (2, 30))
    verifie("totaux_service rend les fenetres demandees", set(limites) == {2, 30}, str(limites))
    verifie("totaux_service filtre sur le vendeur", abs(limites[2]["vendu"] - 500) < 0.01,
            str(limites[2]))

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
