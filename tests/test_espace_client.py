"""Espace client web : cloisonnement (agents, IP, pertes, sessions invisibles)."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402

import core  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_espace_client.db"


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
    core.creer_vendeur(DB, "kouame", "+225 07 00 00 00 00", "soubré", "jean",
                       "k@exemple.com", "", "Madame", tablette="TAB-014",
                       mot_de_passe="K7MF-9PXA-3RTQ")
    # second vendeur, autre service : ses identifiants ne doivent jamais fuiter ici
    core.creer_vendeur(DB, "yao", "0708", "abidjan", "marie", "y@exemple.com", "",
                       "M", tablette="TAB-099", mot_de_passe="SECRET-YAO-2026")
    core.attribuer_lot(DB, "KOUAME", 500, 10)
    ok, _, codes = core.creer_tickets(DB, "KOUAME", 500, 3)
    core.verser(DB, "KOUAME", 1200)
    code = core.code_acces(DB, "KOUAME")

    portail.DB_CLIENT = DB
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, timeout=6)

    print("== acces par le lien ==")
    r = client.get(f"/client/{code}")
    verifie("page servie sans mot de passe", r.status_code == 200, str(r.status_code))
    texte = r.text

    print("== ce que le client doit voir ==")
    verifie("nom du service", "MILLION_WIFI" in texte)
    verifie("identite : service, zone, vendeur",
            "SOUBRE" in texte and "KOUAME" in texte and "Vendeur" in texte)
    verifie("civilite affichee",
            any(x in texte for x in ("Madame", "Monsieur", "Mademoiselle", "Mme", "Mr", "Mlle"))
            and ">MME<" not in texte and ">MR<" not in texte)
    verifie("ventes 1 / 7 / 30 jours", "1 jour" in texte and "7 jours" in texte and "30 jours" in texte)
    verifie("montants vendu / verse / reste / manque",
            "Montant vendu" in texte and "Montant versé" in texte
            and "Reste à verser" in texte and "Manque" in texte)
    verifie("tickets avec date et heure", "Tickets pris" in texte and "Émis le" in texte)
    verifie("e-mail cliquable", 'href="mailto:' in texte)
    verifie("tarifs en lecture seule", "Tarifs" in texte and "500 F" in texte)
    verifie("mention lecture seule", "Lecture seule" in texte)

    print("== identifiants : ordre Wi-Fi -> vendeur -> tablette -> mot de passe ==")
    mdp = core.fiche_vendeur(DB, "KOUAME")["mot_de_passe"]
    repere = [texte.find(x) for x in ("Nom du Wi-Fi", "Vendeur", "Numéro de tablette", "Mot de passe")]
    verifie("les quatre champs presents", all(p >= 0 for p in repere), str(repere))
    verifie("ordre respecte", repere == sorted(repere), str(repere))
    verifie("Wi-Fi en tete de page", texte.find("MILLION_WIFI") < texte.find("SOUBRE"))
    verifie("tablette affichee", "TAB-014" in texte)
    verifie("mot de passe affiche", bool(mdp) and mdp in texte, mdp)
    verifie("mot de passe genere automatiquement", len(mdp) >= 12, mdp)
    verifie("mot de passe jamais en clair en base", mdp.encode() not in DB.read_bytes())
    verifie("date de changement indiquee", "Mot de passe défini le" in texte)

    print("== cloisonnement : rien d'un autre vendeur ==")
    verifie("pas le nom du second vendeur", "YAO" not in texte)
    verifie("pas sa tablette", "TAB-099" not in texte)
    verifie("pas son mot de passe", "SECRET-YAO-2026" not in texte)
    verifie("pas son e-mail", "y@exemple.com" not in texte)

    print("== ce qui doit rester invisible ==")
    for interdit in ("Agent MikroTik", "Orchestrateur", "MikroTik", "IP :", "Pertes", "Session",
                     "Valider", "Refuser", "wifi.portail", "million_wifi.db"):
        verifie(f"pas de « {interdit} »", interdit not in texte, texte[:80])
    verifie("pas de lien vers l'administration", "/dashboard" not in texte)

    print("== codes invalides ==")
    r = client.get("/client/ZZZZZZ")
    verifie("code inconnu = 404", r.status_code == 404, str(r.status_code))
    verifie("message clair", "n'est plus valable" in r.text)
    verifie("page d'erreur anonyme sans chemin de base ni entete admin",
            "test_espace_client.db" not in r.text and "Administration" not in r.text,
            r.text[:200])
    r = client.get("/client/")
    verifie("sans code = 404", r.status_code in (404, 302), str(r.status_code))

    print("== boutons imprimer / PDF ==")
    verifie("bouton Imprimer", "Imprimer" in texte and "window.print()" in texte)
    verifie("bouton PDF", f"/client/{code}/pdf" in texte)
    r = client.get(f"/client/{code}/pdf")
    verifie("PDF telechargeable", r.status_code == 200 and r.content.startswith(b"%PDF-1.4"),
            str(r.status_code))
    verifie("PDF non vide", len(r.content) > 800, str(len(r.content)))
    verifie("PDF signale comme piece jointe", "attachment" in r.headers.get("content-disposition", ""))
    verifie("nom du client dans le PDF", b"Client" in r.content)
    r = client.get("/client/ZZZZZZ/pdf")
    verifie("PDF refuse sur code inconnu", r.status_code == 404, str(r.status_code))

    print("== rafraichissement automatique : l'empreinte suit les donnees ==")
    r = client.get(f"/client/{code}/etat")
    verifie("etat JSON servi", r.status_code == 200 and "empreinte" in r.text, str(r.status_code))
    avant = r.json()["empreinte"]
    verifie("aucun identifiant dans le JSON d'etat",
            "TAB-014" not in r.text and mdp not in r.text)
    core.regenerer_mot_de_passe(DB, "KOUAME")
    apres = client.get(f"/client/{code}/etat").json()["empreinte"]
    verifie("empreinte change quand le mot de passe change", avant != apres, f"{avant} / {apres}")
    verifie("le HTML embarque la meme empreinte", f'data-empreinte="{apres}"' in
            client.get(f"/client/{code}").text)
    verifie("sondage present dans la page", "setInterval(verifier" in texte
            and "/etat" in texte)

    print("== cloisonnement : un vendeur supprime perd son lien ==")
    core.supprimer_vendeur(DB, "KOUAME")
    r = client.get(f"/client/{code}")
    verifie("lien mort apres suppression", r.status_code == 404, str(r.status_code))

    print("== anti-enumeration des codes ==")
    vus = [client.get(f"/client/FAUX{i:04d}").status_code for i in range(14)]
    verifie("blocage apres une serie de codes faux", 429 in vus, str(vus))
    verifie("blocage au plus tard au 12e essai", vus.index(429) <= 12 if 429 in vus else False, str(vus))
    verifie("lien valide bloque aussi pendant le blocage",
            client.get(f"/client/{code}").status_code == 429)
    portail.LIMITEUR_CODES = portail.Limiteur(max_echecs=10, fenetre=600, blocage=900)

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
