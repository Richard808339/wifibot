"""Portail admin : acces, refus, blocage, API. Serveur reel sur un port libre."""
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
DB = RACINE / "test_portail.db"
MOT_DE_PASSE = "Portail@Test2026"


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
    core.creer_vendeur(DB, "kouassi", "0707070707", "cocody", "aristide", "k@exemple.com")
    core.creer_vendeur(DB, "marie", "+225 07 00 00 00 01", "soubré", "jeanne", "marie@exemple.com")
    core.attribuer_lot(DB, "MARIE", 500, 10)
    core.creer_tickets(DB, "MARIE", 500, 3)

    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    portail.API_TOKEN = "jeton-api-de-test"
    # les tests ne doivent pas ecrire dans le bus de surveillance reel
    portail.evts = type("FauxEvts", (), {"publier": staticmethod(lambda *a, **k: False),
                                         "acces_refuse": staticmethod(lambda *a, **k: False),
                                         "interroger": staticmethod(lambda *a, **k: None)})()

    serveur = portail.servir(port=0, bind="127.0.0.1")
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=5)

    print("== acces non authentifie ==")
    r = client.get("/")
    verifie("page de connexion servie", r.status_code == 200 and "Connexion" in r.text, str(r.status_code))
    r = client.get("/dashboard")
    verifie("tableau de bord protege", r.status_code == 302 and r.headers["location"] == "/", str(r.status_code))
    r = client.get("/api/etat")
    verifie("API refusee sans jeton", r.status_code == 401, str(r.status_code))
    r = client.get("/healthz")
    verifie("healthz public", r.status_code == 200, str(r.status_code))
    r = client.get("/inconnu")
    verifie("page inconnue renvoie vers la connexion", r.status_code == 302, str(r.status_code))

    print("== mot de passe ==")
    r = client.post("/login", data={"mot_de_passe": "mauvais"})
    verifie("mauvais mot de passe refuse", r.status_code == 401, str(r.status_code))
    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    verifie("bon mot de passe accepte", r.status_code == 302 and r.headers["location"] == "/dashboard",
            str(r.status_code))
    biscuit = r.headers.get("set-cookie", "")
    verifie("cookie HttpOnly + SameSite", "HttpOnly" in biscuit and "SameSite=Strict" in biscuit, biscuit)
    verifie("session signee valide", portail.jeton_valide(biscuit.split("sess=")[1].split(";")[0]))

    client.cookies.set("sess", biscuit.split("sess=")[1].split(";")[0])

    print("== tableau de bord ==")
    r = client.get("/dashboard")
    verifie("tableau de bord accessible", r.status_code == 200, str(r.status_code))
    verifie("numerotation 001/002", ">001<" in r.text and ">002<" in r.text, "numeros absents")
    verifie("vendeurs listes", "KOUASSI" in r.text and "MARIE" in r.text)
    verifie("coordonnees affichees", "k@exemple.com" in r.text and "0707070707" in r.text)
    verifie("tickets du jour visibles", ">3<" in r.text or "3 / 3 / 3" in r.text, "compteurs absents")

    print("== fiche vendeur ==")
    r = client.get("/vendeur/MARIE")
    verifie("fiche servie", r.status_code == 200, str(r.status_code))
    verifie("coordonnees completes", "marie@exemple.com" in r.text and "+225 07 00 00 00 01" in r.text)
    verifie("lien client present", "t.me/" in r.text and "?start=" in r.text)
    verifie("ordre : vendeur puis activite puis date",
            r.text.index("Fiche vendeur") < r.text.index("Activité") < r.text.index("Date"))
    r = client.get("/vendeur/INCONNU")
    verifie("vendeur inconnu = 404", r.status_code == 404, str(r.status_code))

    print("== vitrine publique (page generee par le reseau d'agents) ==")
    vitrine = RACINE / "test_portail_vitrine"
    vitrine.mkdir(exist_ok=True)
    slug_service = core.services(DB)[0]["slug"]
    (vitrine / f"{slug_service}.html").write_text(
        '<!doctype html><html lang="fr"><body>VITRINE TEST</body></html>', encoding="utf-8")
    portail.VITRINE_DIR = vitrine
    r = httpx.get(base + f"/vitrine/{slug_service}", timeout=5)
    verifie("vitrine servie sans session", r.status_code == 200 and "VITRINE TEST" in r.text,
            str(r.status_code))
    r = httpx.get(base + f"/vitrine/{slug_service.upper()}", timeout=5)
    verifie("slug insensible a la casse", r.status_code == 200, str(r.status_code))
    r = httpx.get(base + "/vitrine/million-wifi-cocody", timeout=5)
    verifie("vitrine non publiee = 404", r.status_code == 404, str(r.status_code))
    r = httpx.get(base + "/vitrine/%2e%2e%2fconfig", timeout=5)
    verifie("traversee de dossier refusee", r.status_code == 404, str(r.status_code))
    page = portail.page_service(core.services(DB)[0]).decode()
    verifie("lien vitrine sur la page service (code)", f"/vitrine/{slug_service}" in page, page[:120])
    page_web = portail.page_service_web(core.services(DB)[0], True).decode()
    verifie("lien vitrine sur la page service (slug)", f"/vitrine/{slug_service}" in page_web,
            page_web[:200])
    page_web_lecture = portail.page_service_web(core.services(DB)[0], False).decode()
    verifie("lien vitrine visible sans session",
            f"/vitrine/{slug_service}" in page_web_lecture, page_web_lecture[:200])

    print("== api ==")
    r = client.get("/api/vendeurs")
    verifie("API avec session", r.status_code == 200 and len(r.json()["vendeurs"]) == 2, r.text[:80])
    r = httpx.get(base + "/api/etat", headers={"X-Api-Token": "jeton-api-de-test"}, timeout=5)
    verifie("API avec jeton", r.status_code == 200 and "bots" in r.json(), r.text[:80])
    r = httpx.get(base + "/api/etat", headers={"X-Api-Token": "faux"}, timeout=5)
    verifie("mauvais jeton refuse", r.status_code == 401, str(r.status_code))
    r = httpx.get(base + "/api/etat?sess=falsifie", timeout=5)
    verifie("session falsifiee refusee", r.status_code == 401, str(r.status_code))

    print("== blocage apres 5 echecs ==")
    portail.LIMITEUR = portail.Limiteur()
    codes = [client.post("/login", data={"mot_de_passe": "faux"}).status_code for _ in range(5)]
    verifie("5 echecs = 401 puis 429", codes[:4] == [401] * 4 and codes[4] == 429, str(codes))
    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    verifie("meme bon mot de passe bloque", r.status_code == 429, str(r.status_code))
    r = client.get("/dashboard")
    verifie("IP bloquee sur tout le site", r.status_code == 429, str(r.status_code))

    print("== journal ==")
    # le journal du test, pas celui de la production : logs/portail.log appartient au
    # service qui tourne, et il est archive a chaque demarrage depuis la rotation.
    journal_txt = (Path(os.environ["WIFIBOT_LOG_DIR"]) / "portail.log").read_text(encoding="utf-8")
    verifie("tentatives journalisees", "echec de connexion" in journal_txt, journal_txt[-200:])
    verifie("connexion reussie journalisee", "connexion admin acceptee" in journal_txt)
    verifie("API non authentifiee journalisee", "API refusee" in journal_txt)

    print("== fenetres financieres et formulaire vendeur ==")
    portail.LIMITEUR = portail.Limiteur()          # le blocage 5 essais ne doit pas bloquer ici
    slug = core.services(DB)[0]["slug"]
    core.maj_vendeur(DB, "KOUASSI", {"tablette": "TAB-014"})
    page = portail.page_service_web(core.services(DB)[0], True).decode()
    for libelle in ("Total vendu (2 jours)", "Total vendu (5 jours)", "Total vendu (30 jours)",
                    "Total avancé (2 jours)", "Total avancé (5 jours)", "Total avancé (30 jours)",
                    "Total manquant (2 jours)", "Total manquant (7 jours)",
                    "Total manquant (1 mois / 30 jours)"):
        verifie(f"libelle « {libelle} »", libelle in page, "")
    verifie("regle du manquant affichee", "Manquant = Total vendu" in page)
    verifie("lien client a envoyer present", f"/s/" in page and "Lien à envoyer au client" in page)

    fiche = core.fiche_vendeur(DB, "KOUASSI")
    page_mod = portail.page_service_web(core.services(DB)[0], True, modif=fiche).decode()
    verifie("Modifier precharge le nom", 'name="nom" value="KOUASSI"' in page_mod, "")
    verifie("Modifier precharge la tablette", 'name="tablette" value="TAB-014"' in page_mod, "")
    verifie("bouton Modifier present", "💾 Modifier" in page_mod and "Nouveau vendeur" in page_mod)
    verifie("liste : un lien Modifier par vendeur", "?modifier=KOUASSI" in page, "")

    envoye = []
    portail.evts = type("Evts", (), {
        "publier": staticmethod(lambda *a, **k: envoye.append(a) or True),
        "acces_refuse": staticmethod(lambda *a, **k: True),
        "interroger": staticmethod(lambda *a, **k: None)})()
    r = client.post(f"/service/{slug}", data={"action": "sauvegarder", "nom": "KOUASSI",
                                              "tablette": "TAB-015", "prenom": "ARISTIDE"})
    verifie("enregistrer/modifier alerte la surveillance",
            any("VENDEUR_MODIFIE" in str(a) for a in envoye), f"{r.status_code} {envoye[:2]}")
    verifie("la modification est enregistree",
            core.fiche_vendeur(DB, "KOUASSI")["tablette"] == "TAB-015",
            core.fiche_vendeur(DB, "KOUASSI")["tablette"])

    print("== nouveau client depuis le tableau de bord ==")
    portail.LIMITEUR = portail.Limiteur()
    avant = len(core.services(DB))
    r = client.get("/client/nouveau")
    verifie("formulaire affiche pour l'admin", r.status_code == 200 and "Nouveau client" in r.text,
            str(r.status_code))
    verifie("champs du gabarit client", all(n in r.text for n in
            ('name="nom_wifi"', 'name="ville"', 'name="nom_client"', 'name="prenom_client"')))
    dash = client.get("/dashboard")
    verifie("bouton au-dessus de l'arborescence",
            "➕ Nouveau client" in dash.text
            and dash.text.index("➕ Nouveau client") < dash.text.index("Arborescence client"),
            "")
    r = client.post("/client/nouveau", data={"nom_wifi": "ZONE_ABOBO", "ville": "ABOBO",
                                             "nom_client": "KONE", "prenom_client": "Awa",
                                             "civilite": "Madame"},
                    follow_redirects=False)
    verifie("creation -> redirection vers le tableau de bord",
            r.status_code in (302, 303) and "fait=client" in (r.headers.get("location") or ""),
            f"{r.status_code} {r.headers.get('location')}")
    apres = core.services(DB)
    verifie("le client entre dans l'arborescence", len(apres) == avant + 1,
            f"{avant} -> {len(apres)}")
    nouveau = next((s for s in apres if s["wifi"] == "ZONE_ABOBO"), None)
    verifie("service declare sans vendeur", nouveau is not None and nouveau["declare"]
            and nouveau["zone"] == "ABOBO" and nouveau["vendeurs"] == [],
            str(nouveau and {k: nouveau[k] for k in ("wifi", "zone", "declare")}))
    verifie("client enregistre dans clients_wifi",
            (core.client_wifi(DB, "ZONE_ABOBO") or {}).get("nom_client") == "KONE",
            str(core.client_wifi(DB, "ZONE_ABOBO")))
    page_bord = client.get("/dashboard?fait=client&nom=ZONE_ABOBO")
    verifie("le tableau de bord montre le nouveau client",
            "ZONE_ABOBO" in page_bord.text
            and f"/service/{nouveau['slug']}" in page_bord.text,
            nouveau and nouveau["slug"])
    verifie("message de confirmation affiche", "Client ZONE_ABOBO" in page_bord.text, "")
    r = client.post("/client/nouveau", data={"nom_wifi": "ZONE_ABOBO", "ville": "ABOBO",
                                             "nom_client": "KONE", "prenom_client": "Awa",
                                             "civilite": "Madame"})
    verifie("pas de doublon si on recree", len(core.services(DB)) == len(apres),
            f"{len(core.services(DB))} services")
    r = client.post("/client/nouveau", data={"nom_wifi": "", "ville": ""})
    verifie("champs obligatoires controles", r.status_code == 200 and "obligatoires" in r.text,
            str(r.status_code))
    r = client.post("/client/nouveau", data={"nom_wifi": "ZONE_SANS_TITRE", "ville": "DALOA",
                                             "nom_client": "YAO", "prenom_client": "Paul"})
    verifie("civilite obligatoire : refus sans choix",
            r.status_code == 200 and "Choisissez la civilité" in r.text
            and core.client_wifi(DB, "ZONE_SANS_TITRE") is None,
            f"{r.status_code} / fiche={core.client_wifi(DB, 'ZONE_SANS_TITRE')}")
    conn = core.connect(DB)
    with conn:
        conn.execute("DELETE FROM clients_wifi WHERE nom_wifi = 'ZONE_ABOBO'")
    conn.close()

    print("== civilite et recherche par zone ==")
    portail.LIMITEUR = portail.Limiteur()
    r = client.get("/client/nouveau")
    verifie("select civilité présent et obligatoire",
            '<select name="civilite" required>' in r.text, r.text[r.text.find("civilite") - 40:][:80])
    verifie("trois civilités proposées", all(c in r.text for c in core.CIVILITES_CLIENT),
            str(core.CIVILITES_CLIENT))
    ok, msg = core.definir_client_wifi(DB, "WIFI_SOUBRE", "SOUBRE", "kone", "awa", "Madame")
    verifie("client Soubré créé", ok, msg)
    ok, msg = core.definir_client_wifi(DB, "WIFI_BOUAKE", "BOUAKE", "yao", "paul", "Monsieur")
    verifie("client Bouaké créé", ok, msg)
    ok, msg = core.definir_client_wifi(DB, "WIFI_FAUX", "DALOA", "", "", "Docteur")
    verifie("civilité inconnue refusée", not ok, msg)
    fiche_soubre = core.client_wifi(DB, "WIFI_SOUBRE")
    verifie("civilité enregistrée en code court", fiche_soubre["civilite"] == "MME", str(fiche_soubre))
    trouve = core.clients_par_zone(DB, "Soubré")
    verifie("recherche accentuée trouve la zone", [c["wifi"] for c in trouve] == ["WIFI_SOUBRE"],
            str([c["wifi"] for c in trouve]))
    verifie("recherche sans accent aussi", [c["wifi"] for c in core.clients_par_zone(DB, "soubre")]
            == ["WIFI_SOUBRE"])
    verifie("zone voisine non mélangée", core.clients_par_zone(DB, "Soubré")[0]["wifi"] != "WIFI_BOUAKE")
    verifie("Bouaké ne renvoie que Bouaké",
            [c["wifi"] for c in core.clients_par_zone(DB, "bouake")] == ["WIFI_BOUAKE"],
            str([c["wifi"] for c in core.clients_par_zone(DB, "bouake")]))
    verifie("zones connues listées", {"SOUBRE", "BOUAKE"} <= set(core.zones_connues(DB)),
            str(core.zones_connues(DB)))
    # tableau par zone : numero propre a chaque client + numerotation + tri par nom
    ok, msg = core.definir_client_wifi(DB, "WIFI_SOUBRE", "SOUBRE", "kone", "awa", "Madame",
                                       "07 00 00 00 02")
    verifie("numéro de téléphone accepté à la création", ok, msg)
    verifie("numéro rangé dans la fiche",
            (core.client_wifi(DB, "WIFI_SOUBRE") or {}).get("telephone") == "07 00 00 00 02",
            str(core.client_wifi(DB, "WIFI_SOUBRE")))
    core.definir_client_wifi(DB, "WIFI_DEUX", "SOUBRE", "akissi", "ange", "Madame")
    core.definir_client_wifi(DB, "WIFI_ALINO_0704963142", "SOUBRE", "zambele", "paul", "Monsieur")
    verifie("numéro lu dans le nom du Wi-Fi",
            core.numero_dans_nom("WIFI_ALINO_0704963142") == "0704963142")
    verifie("pas de faux numéro sur un nom court", core.numero_dans_nom("WIFI_2") == "")
    r = client.get("/zones?zone=Soubré")
    verifie("colonne N° du tableau par zone", "<th>N°</th>" in r.text, str(r.status_code))
    verifie("numéro du client affiché dans son tableau", "07 00 00 00 02" in r.text, "")
    verifie("numéro repris du nom du Wi-Fi quand la fiche est vide",
            "0704963142" in r.text, "")
    verifie("tableau trié par nom (AKISSI avant KONE avant ZAMBELE)",
            r.text.find("AKISSI") < r.text.find("KONE") < r.text.find("ZAMBELE"),
            f'{r.text.find("AKISSI")}/{r.text.find("KONE")}/{r.text.find("ZAMBELE")}')
    verifie("lignes numérotées de 1 à 3",
            '<td>1</td>' in r.text and '<td>2</td>' in r.text and '<td>3</td>' in r.text, "")
    r = client.get("/zones?zone=Soubré")
    verifie("page de recherche par zone", r.status_code == 200 and "Rechercher par zone" in r.text)
    verifie("résultat filtré : Mme KONE", "Mme" in r.text and "KONE" in r.text, "")
    verifie("résultat filtré : Bouaké absent", "WIFI_BOUAKE" not in r.text, "")
    r = client.get("/zones")
    verifie("page de recherche sans filtre",
            r.status_code == 200 and "Clients de la zone" not in r.text, str(r.status_code))
    dash = client.get("/dashboard")
    verifie("bouton Rechercher par zone sur le tableau de bord", "🔎 Rechercher par zone" in dash.text)
    client_soubre = next(c for c in core.clients(DB) if c["wifi"] == "WIFI_SOUBRE")
    page_client = portail.page_portail_client(client_soubre).decode()
    attendu = (f"{core.civilite_courte(client_soubre['civilite'])} {client_soubre['nom_client']} "
               f"{client_soubre['prenom_client']}")
    verifie("portail du client affiche la civilité",
            attendu in page_client and "SOUBRE" in page_client,
            f"{attendu} / {page_client[:160]}")
    service_soubre = next(s for s in core.services(DB) if s["wifi"] == "WIFI_SOUBRE")
    r = client.get(f"/service/{service_soubre['slug']}")
    verifie("page service affiche la civilité du client",
            r.status_code == 200 and attendu in r.text, f"{r.status_code} {attendu}")
    r = client.get(f"/s/{service_soubre['code']}",
                   cookies={"sesscli": portail.jeton_client("WIFI_SOUBRE")})
    verifie("lien de lecture seule affiche la civilité",
            r.status_code == 200 and attendu in r.text, f"{r.status_code} {attendu}")
    r = client.get("/service/MILLION-WIFI-COCODY")
    verifie("client sans civilité : pas de ligne vide",
            r.status_code in (200, 404) and 'class="identite"></p>' not in r.text,
            str(r.status_code))
    conn = core.connect(DB)
    with conn:
        conn.execute("DELETE FROM clients_wifi WHERE nom_wifi IN "
                     "('WIFI_SOUBRE','WIFI_BOUAKE','WIFI_DEUX','WIFI_ALINO_0704963142')")
    conn.close()

    print("== compte admin du client (priorite sur le .env) ==")
    portail.LIMITEUR = portail.Limiteur()
    ok, msg = core.definir_compte_admin(DB, "MILLION_WIFI", "admin", "AdminDuClient2026", par=1)
    verifie("compte du client defini", ok, msg)
    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    verifie("mot de passe du .env refuse quand un compte client existe", r.status_code == 401,
            str(r.status_code))
    r = client.post("/login", data={"mot_de_passe": "AdminDuClient2026"})
    verifie("mot de passe du client accepte", r.status_code == 302, str(r.status_code))
    core.effacer_compte_admin(DB, "MILLION_WIFI")
    portail.LIMITEUR = portail.Limiteur()
    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    verifie("apres retrait, retour au mot de passe du .env", r.status_code == 302, str(r.status_code))

    serveur.shutdown()
    client.close()
    DB.unlink(missing_ok=True)
    for fichier in (RACINE / "test_portail_vitrine").glob("*.html"):
        fichier.unlink(missing_ok=True)
    (RACINE / "test_portail_vitrine").rmdir()
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
