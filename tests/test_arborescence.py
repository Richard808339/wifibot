"""Arborescence client -> service -> vendeur (les trois ecrans du gabarit).

Aucun appel Telegram : serveur HTTP reel sur un port libre, base temporaire.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_arborescence.db"
MOT_DE_PASSE = "Arbo@Test2026"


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
    # client 1 : MILLION_WIFI, un service (SOUBRE) et deux vendeurs
    core.creer_vendeur(DB, "kouassi", "0707070707", "soubré", "aristide",
                       "k@exemple.com", "million wifi", "M", tablette="TAB-014")
    core.creer_vendeur(DB, "yao", "0708", "soubré", "marie",
                       "y@exemple.com", "million wifi", "MME", tablette="TAB-015")
    # client 2 : WIFI_ALINO, un service (ABIDJAN) et un vendeur
    core.creer_vendeur(DB, "konan", "0709", "abidjan", "paul",
                       "p@exemple.com", "wifi alino", "M", tablette="TAB-099")
    core.attribuer_lot(DB, "KOUASSI", 500, 20)
    core.creer_tickets(DB, "KOUASSI", 500, 4)

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=6)

    print("== ecran 1 : portail client (services seulement) ==")
    r = client.get("/client/million-wifi")
    verifie("portail servi", r.status_code == 200, str(r.status_code))
    texte = r.text
    verifie("lien du service present", "/service/million-wifi-soubre" in texte)
    verifie("aucun autre client", "abidjan" not in texte.lower() and "ALINO" not in texte)
    verifie("aucun vendeur nomme", "KOUASSI" not in texte and "YAO" not in texte)
    verifie("aucun mot de passe", "Mot de passe" not in texte and "TAB-014" not in texte)
    r = client.get("/client/wifi-alino")
    verifie("second client servi", r.status_code == 200, str(r.status_code))
    verifie("ses services seulement", "abidjan" in r.text.lower() and "soubre" not in r.text.lower())
    verifie("portail inconnu = 404", client.get("/client/inexistant").status_code == 404)

    print("== ecran 2 : page du service, non authentifie ==")
    r = client.get("/service/million-wifi-soubre")
    verifie("page servie", r.status_code == 200, str(r.status_code))
    lecture = r.text
    verifie("agregats du service", "Tickets jour" in lecture and "Service SUOBRE" not in lecture)
    verifie("aucun nom de vendeur", "KOUASSI" not in lecture and "YAO" not in lecture)
    verifie("aucun formulaire d'ecriture", 'method="post"' not in lecture)
    verifie("gestion signalee reservee", "réservée" in lecture)
    verifie("service inconnu = 404", client.get("/service/nulle-part").status_code == 404)

    print("== ecriture sans session refusee ==")
    r = client.post("/service/million-wifi-soubre", data={"action": "enregistrer", "nom": "INTRUS"})
    verifie("redirige vers la connexion", r.status_code == 302 and r.headers["location"] == "/",
            str(r.status_code))
    verifie("rien cree en base", core.vendeur_par_code_acces(DB, core.code_acces(DB, "KOUASSI"))
            is not None and "INTRUS" not in [v["nom"] for v in core.lister_vendeurs(DB)])

    print("== connexion admin ==")
    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    verifie("connecte", r.status_code == 302 and r.headers["location"] == "/dashboard",
            str(r.status_code))
    client.cookies.set("sess", r.headers.get("set-cookie", "").split("sess=")[1].split(";")[0])

    print("== cycle complet sur un vendeur test ==")
    r = client.get("/service/million-wifi-soubre")
    gestion = r.text
    verifie("formulaire present", 'name="nom"' in gestion and 'method="post"' in gestion)
    verifie("trois boutons", all(x in gestion for x in ('value="enregistrer"', 'value="sauvegarder"',
                                                       'value="supprimer"')))
    verifie("barre de recherche", "Quel vendeur voulez-vous chercher" in gestion)

    r = client.post("/service/million-wifi-soubre",
                    data={"action": "enregistrer", "nom": "Test_Vendeur",
                          "prenom": "Awa", "telephone": "0101010101", "tablette": "TAB-777"})
    verifie("creation redirige avec confirmation", r.status_code == 302
            and "fait=enregistre" in r.headers["location"], str(r.headers.get("location")))
    fiche = core.fiche_vendeur(DB, "TEST_VENDEUR")
    verifie("fiche creee dans le bon service",
            fiche["wifi"] == "MILLION_WIFI" and fiche["zone"] == "SOUBRE",
            f"{fiche['wifi']}/{fiche['zone']}")
    verifie("tablette enregistree", fiche["tablette"] == "TAB-777", fiche["tablette"])
    verifie("numero attribue", fiche["numero"] != "—", fiche["numero"])
    numero = fiche["numero"]

    r = client.get("/service/million-wifi-soubre?q=Test_Vendeur")
    verifie("recherche = redirection directe vers la fiche",
            r.status_code == 302 and r.headers["location"] == f"/vendeur/{numero}",
            r.headers.get("location"))

    print("== ecran 3 : fiche vendeur ==")
    r = client.get(f"/vendeur/{numero}")
    fiche_html = r.text
    verifie("fiche servie", r.status_code == 200, str(r.status_code))
    for champ, selecteur in (("Nom", 'name="nom"'), ("Prénom", 'name="prenom"'),
                             ("Téléphone", 'name="telephone"'), ("E-mail", 'name="email"')):
        verifie(f"champ {champ}", selecteur in fiche_html)
    verifie("compteurs jour / semaine / mois",
            "Tickets jour" in fiche_html and "Tickets semaine" in fiche_html
            and "Tickets mois" in fiche_html)
    verifie("bouton Imprimer", "window.print()" in fiche_html)
    verifie("bouton Sauvegarder", 'value="sauvegarder"' in fiche_html)
    verifie("bouton Supprimer", 'value="supprimer"' in fiche_html)
    stocke = core.fiche_vendeur(DB, "TEST_VENDEUR")
    verifie("identite preremplie",
            f'value="{stocke["nom"]}"' in fiche_html and f'value="{stocke["prenom"]}"' in fiche_html,
            f"{stocke['nom']}/{stocke['prenom']}")

    print("== persistance apres sauvegarde ==")
    r = client.post(f"/vendeur/{numero}", data={"action": "sauvegarder", "nom": "Test_Vendeur",
                                               "prenom": "Awa", "telephone": "0999999999",
                                               "email": "awa@exemple.com", "civilite": "MME"})
    verifie("sauvegarde redirige", r.status_code == 302, str(r.status_code))
    r = client.get(f"/vendeur/{numero}")
    verifie("telephone persiste", "0999999999" in r.text)
    verifie("civilite persiste", core.fiche_vendeur(DB, "TEST_VENDEUR")["civilite"] == "MME")

    print("== cloisonnement entre services ==")
    r = client.post("/service/million-wifi-soubre",
                    data={"action": "sauvegarder", "nom": "KONAN", "telephone": "0000000000"})
    verifie("action sur un vendeur d'un autre service refusee",
            r.status_code == 302 and "err=1" in r.headers["location"], r.headers.get("location"))
    verifie("son telephone est intact",
            core.fiche_vendeur(DB, "KONAN")["telephone"] == "0709",
            core.fiche_vendeur(DB, "KONAN")["telephone"])

    print("== suppression et retablissement ==")
    r = client.post("/service/million-wifi-soubre",
                    data={"action": "supprimer", "nom": "Test_Vendeur"})
    verifie("suppression immediate", r.status_code == 302 and "fait=supprime" in r.headers["location"],
            r.headers.get("location"))
    verifie("disparu de la recherche", client.get("/vendeur/%s" % numero).status_code == 404)
    r = client.get("/service/million-wifi-soubre?q=Test_Vendeur")
    verifie("page de recherche sans resultat", r.status_code == 200 and "Aucun vendeur" in r.text)
    r = client.post("/service/million-wifi-soubre",
                    data={"action": "retablir", "nom": "Test_Vendeur"})
    verifie("retablissement", r.status_code == 302 and "fait=retabli" in r.headers["location"],
            r.headers.get("location"))
    verifie("fiche de nouveau accessible", client.get(f"/vendeur/{numero}").status_code == 200)

    print("== suppression depuis la fiche ==")
    r = client.post(f"/vendeur/{numero}", data={"action": "supprimer"})
    verifie("renvoie vers le service", r.status_code == 302
            and r.headers["location"].startswith("/service/million-wifi-soubre"),
            r.headers.get("location"))
    verifie("vendeur retire des listes", client.get(f"/vendeur/{numero}").status_code == 404)

    print("== l'ancien lien vendeur continue de marcher ==")
    code = core.code_acces(DB, "KOUASSI")
    r = client.get(f"/client/{code}")
    verifie("page personnelle servie", r.status_code == 200, str(r.status_code))
    verifie("identifiants toujours la", "TAB-014" in r.text and "Mot de passe" in r.text)
    verifie("pas confondue avec un portail client", "/service/" not in r.text)

    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)
    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
