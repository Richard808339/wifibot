"""Plateforme par client (Wi-Fi + zone) : un lien par zone, agrégation des vendeurs."""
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
DB = RACINE / "test_services.db"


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
    core.creer_vendeur(DB, "kouame", "0707", "soubré", "jean", "k@x.com", "million wifi", "Madame")
    core.creer_vendeur(DB, "yao", "0708", "soubré", "marie", "y@x.com", "million wifi", "M")
    core.creer_vendeur(DB, "konan", "0709", "abidjan", "paul", "p@x.com", "wifi alino", "M")
    core.attribuer_lot(DB, "KOUAME", 500, 20)
    core.creer_tickets(DB, "KOUAME", 500, 3)
    core.attribuer_lot(DB, "YAO", 500, 20)
    core.creer_tickets(DB, "YAO", 500, 2)
    core.attribuer_lot(DB, "KONAN", 500, 10)
    core.creer_tickets(DB, "KONAN", 500, 1)
    core.verser(DB, "KOUAME", 1000)

    print("== regroupement par client (Wi-Fi + zone) ==")
    services = core.services(DB)
    verifie("deux clients distincts", len(services) == 2, str([s["libelle"] for s in services]))
    soubre = next(s for s in services if s["zone"] == "SOUBRE")
    abidjan = next(s for s in services if s["zone"] == "ABIDJAN")
    verifie("deux vendeurs a Soubré", len(soubre["vendeurs"]) == 2, str(soubre["vendeurs"]))
    verifie("un vendeur a Abidjan", len(abidjan["vendeurs"]) == 1)
    verifie("ventes agregees du service", soubre["ventes"]["mois"]["tickets"] == 5,
            str(soubre["ventes"]["mois"]))
    verifie("montant agrege", abs(soubre["ventes"]["mois"]["montant"] - 2500) < 1e-6,
            str(soubre["ventes"]["mois"]))
    verifie("verse agrege", abs(soubre["verse30"] - 1000) < 1e-6, str(soubre["verse30"]))
    verifie("manque calcule", abs(soubre["manque30"] - 1500) < 1e-6, str(soubre["manque30"]))
    verifie("code stable", soubre["code"] == core.code_service("MILLION_WIFI", "SOUBRE"),
            soubre["code"])

    print("== acces par lien ==")
    portail.DB_CLIENT = DB
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, timeout=6)

    r = client.get(f"/s/{soubre['code']}")
    verifie("lien sans session : renvoi vers la connexion du client",
            r.status_code == 302 and "/client/login" in r.headers.get("location", ""),
            r.headers.get("location", ""))
    verifie("le retour garde la page demandee (suite=)",
            "suite=%2Fs%2F" in r.headers.get("location", "").replace("/s/", "%2Fs%2F")
            or "suite=/s/" in r.headers.get("location", ""), r.headers.get("location", ""))
    cookies = {"sesscli": portail.jeton_client(soubre["wifi"])}
    r = client.get(f"/s/{soubre['code']}", cookies=cookies)
    verifie("page servie avec le mot de passe du client", r.status_code == 200, str(r.status_code))
    texte = r.text
    verifie("service et zone affiches", "MILLION_WIFI" in texte and "SOUBRE" in texte)
    verifie("les deux vendeurs listes", "KOUAME" in texte and "YAO" in texte)
    verifie("ventes 1/7/30 jours", "1 jour" in texte and "30 jours" in texte)
    verifie("argent du service", "Montant vendu 30 j" in texte and "Reste à verser" in texte)
    verifie("boutons imprimer et PDF", "Imprimer" in texte and f"/s/{soubre['code']}/pdf" in texte)
    verifie("aucun agent visible",
            "Agent MikroTik" not in texte and "Orchestrateur" not in texte
            and "agent_id" not in texte)
    verifie("aucune donnee d'un autre client", "WIFI_ALINO" not in texte and "KONAN" not in texte)

    print("== pdf du service ==")
    verifie("pdf sans session : renvoi vers la connexion",
            client.get(f"/s/{soubre['code']}/pdf").status_code == 302, "")
    r = client.get(f"/s/{soubre['code']}/pdf", cookies=cookies)
    verifie("pdf genere", r.status_code == 200 and r.content.startswith(b"%PDF-1.4"),
            str(r.status_code))
    verifie("pdf nomme par service", f"service-{soubre['code']}.pdf" in
            r.headers.get("content-disposition", ""))
    Path("apercu_service.pdf").write_bytes(r.content)

    print("== codes invalides ==")
    verifie("code inconnu = 404", client.get("/s/ZZZZZZZZ").status_code == 404)
    verifie("pdf inconnu = 404", client.get("/s/ZZZZZZZZ/pdf").status_code == 404)

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
