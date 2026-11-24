"""Contrat client (« Etos ») : conformité, corrections sûres, validation obligatoire.

Le contrat est défini une seule fois dans le code (`core.CONTRAT_CLIENT`) : rien à
resynchroniser à la main. La synchro ne devine jamais une civilité, ne réécrit jamais un
nom et ne crée jamais de mot de passe — elle corrige ce qui est mécaniquement sûr.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_conformite.db"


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

    print("== empreinte du contrat ==")
    empreinte = core.empreinte_contrat()
    verifie("empreinte stable", empreinte == core.empreinte_contrat() and len(empreinte) == 12,
            empreinte)
    autre = dict(core.CONTRAT_CLIENT, version="v2")
    verifie("changer une règle change l'empreinte",
            core.empreinte_contrat(autre) != empreinte, core.empreinte_contrat(autre))

    print("== écart par client ==")
    core.definir_client_wifi(DB, "WIFI_COMPLET", "SOUBRE", "cisse", "nouffou", "MR", "0707")
    core.definir_mot_de_passe_client(DB, "WIFI_COMPLET", "MotDePasse2026")
    core.definir_client_wifi(DB, "WIFI_INCOMPLET", "COCODY", "", "", "", "")
    complet = core.ecart_client(DB, "WIFI_COMPLET")
    verifie("client complet : au niveau", complet["statut"] == "au_niveau", str(complet))
    verifie("client complet : aucun motif", complet["motifs"] == [], str(complet["motifs"]))
    incomplet = core.ecart_client(DB, "WIFI_INCOMPLET")
    verifie("client incomplet : en retard", incomplet["statut"] == "en_retard", str(incomplet))
    for motif in ("civilité absente", "nom du client absent", "pas d'accès à sa plateforme"):
        verifie(f"motif « {motif} »", motif in incomplet["motifs"], str(incomplet["motifs"]))
    verifie("la ville renseignée n'est pas un motif", "ville/zone absente" not in incomplet["motifs"],
            str(incomplet["motifs"]))
    tableau = core.tableau_conformite(DB)
    verifie("tableau : compteurs", tableau["total"] == 2 and tableau["au_niveau"] == 1
            and tableau["en_retard"] == 1, str(tableau["au_niveau"]))
    verifie("tableau : empreinte reprise", tableau["empreinte"] == empreinte, "")

    print("== corrections sûres ==")
    core.definir_client_wifi(DB, "WIFI_ALIAS", "BOUAKE", "yao", "paul", "Mr", "0707070707")
    core.definir_mot_de_passe_client(DB, "WIFI_ALIAS", "MotDePasse2026")
    # fiche ANCIENNE : valeurs brutes ecrites avant la normalisation (comme en base reelle)
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE clients_wifi SET civilite = 'Monsieur', "
                     "telephone = '07-07-07-07-07' WHERE nom_wifi = 'WIFI_ALIAS'")
    conn.close()
    corriges = core.corriger_client(DB, "WIFI_ALIAS")
    fiche = core.client_wifi(DB, "WIFI_ALIAS")
    verifie("civilité libre ramenée à MR", fiche["civilite"] == "MR", fiche["civilite"])
    verifie("téléphone normalisé", fiche["telephone"] == "0707070707", fiche["telephone"])
    verifie("corrections listées", any("civilité" in c for c in corriges)
            and any("téléphone" in c for c in corriges), str(corriges))
    verifie("le nom n'est jamais réécrit", fiche["nom_client"] == "YAO", fiche["nom_client"])
    verifie("aucun mot de passe créé par la synchro",
            core.mot_de_passe_client(DB, "WIFI_INCOMPLET") == "", "")
    verifie("civilité vide : pas d'invention",
            (core.corriger_client(DB, "WIFI_INCOMPLET"), core.client_wifi(DB, "WIFI_INCOMPLET"))[1][
                "civilite"] == "", str(core.client_wifi(DB, "WIFI_INCOMPLET")["civilite"]))
    verifie("corriger deux fois ne change plus rien", core.corriger_client(DB, "WIFI_ALIAS") == [], "")

    print("== synchronisation globale ==")
    resultat = core.synchroniser_clients(DB)
    verifie("compte-rendu : total", resultat["total"] == 3, str(resultat["total"]))
    verifie("compte-rendu : au niveau / en retard",
            resultat["au_niveau"] + resultat["en_retard"] == resultat["total"],
            f'{resultat["au_niveau"]}/{resultat["en_retard"]}')
    verifie("le client incomplet reste signalé en retard",
            next(d for d in resultat["details"] if d["nom_wifi"] == "WIFI_INCOMPLET")["statut"]
            == "en_retard", "")
    second = core.synchroniser_clients(DB)
    verifie("deuxième passage : plus rien à corriger",
            all(not d["corrections"] for d in second["details"]), str(second["corriges"]))

    print("== validation humaine obligatoire ==")
    ident = core.creer_approbation(DB, "SYNCHRO_CLIENTS", "12345",
                                   "Synchronisation de tous les clients au contrat")
    verifie("la demande seule ne corrige rien",
            core.client_wifi(DB, "WIFI_INCOMPLET")["civilite"] == "", "")
    verifie("demande en attente visible", any(a["id"] == ident and a["action"] == "SYNCHRO_CLIENTS"
                                              for a in core.approbations(DB)), "")
    ok, message, ligne = core.decider_approbation(DB, ident, True, 12345)
    verifie("demande validable", ok and ligne and ligne["action"] == "SYNCHRO_CLIENTS", message)

    print("== portail : page de conformité ==")
    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher("Conformite@Test2026")
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{serveur.server_address[1]}",
                          follow_redirects=False, timeout=10)
    r = client.get("/conformite")
    verifie("sans session : refusé", r.status_code == 302, str(r.status_code))
    r = client.get("/conformite", cookies={"sess": portail.jeton()})
    vue = r.text
    verifie("page servie", r.status_code == 200 and "Conformité des clients" in vue,
            str(r.status_code))
    verifie("empreinte affichée", empreinte in vue, "")
    verifie("client au niveau marqué", "Au niveau" in vue, "")
    verifie("client en retard + motif", "En retard" in vue and "civilité absente" in vue, "")
    verifie("compteurs 2/3 au niveau", "2/3 au niveau" in vue, vue[vue.find("Contrat"):][:80])
    r = client.get("/dashboard", cookies={"sess": portail.jeton()})
    verifie("bouton sur le tableau de bord", 'href="/conformite"' in r.text, "")

    DB.unlink(missing_ok=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
