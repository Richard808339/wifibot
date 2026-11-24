"""Lecture d'etat inter-brique : GET /etat et son client evts.interroger.

On verifie :
  - une zone connue rend ses services, ses vendeurs et ses fenetres 2/5/30 j ;
  - une zone inconnue rend `trouve: False` et des zeros, sans lever ;
  - un service declare sans vendeur n'emprunte pas les chiffres des autres zones ;
  - une base client absente (table manquante) donne `ok: False` avec son motif ;
  - le MikroTik non configure est annonce « NON CONFIGURE », jamais « ACTIF » ;
  - service arrete : `evts.interroger` rend None et ne leve pas.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import config  # noqa: E402
import core  # noqa: E402
import evts  # noqa: E402
import monitor  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> int:
    dossier = Path(tempfile.mkdtemp(prefix="etat_"))
    db = dossier / "client.db"
    db_monitor = dossier / "monitor.db"
    core.init_db(db)
    config.DB_CLIENT = db
    config.DB_MONITOR = db_monitor
    monitor.DB = db_monitor
    monitor.init_db()
    config.MIKROTIK_HOST = ""            # aucun routeur : etat NON CONFIGURE attendu

    wifi = "WIFI_ALINO_0704963142"
    ok, message = core.creer_vendeur(db, "KOUASSI", zone="Soubre", nom_wifi=wifi)
    verifie("vendeur de Soubre cree", ok, message)
    ok, message, codes = core.generer_lot(db, "KOUASSI", wifi, 500, 3)
    verifie("lot genere", ok and len(codes) == 3, message)
    for code in codes[:2]:
        ok, message = core.vendre_code(db, code)
        verifie(f"code {code} vendu", ok, message)
    prix = core.prix_de(db, 500)

    print("== zone connue ==")
    etat = monitor.etat_zone("Soubre", db_path=db)
    verifie("reponse ok", etat.get("ok") is True, str(etat)[:120])
    verifie("zone trouvee", etat.get("trouve") is True)
    services = etat.get("services") or []
    verifie("un seul service", len(services) == 1, str(services)[:120])
    if services:
        service = services[0]
        verifie("wifi du service", service["wifi"] == wifi, service["wifi"])
        verifie("vendeur du service", service["vendeurs"] == ["KOUASSI"], str(service["vendeurs"]))
        verifie("fenetres 2/5/30", set(service["fenetres"]) == {"2", "5", "30"},
                str(sorted(service["fenetres"])))
        verifie("vendu 30 j = 2 tickets", service["fenetres"]["30"]["vendu"] == 2 * prix,
                str(service["fenetres"]["30"]))
        verifie("tickets 30 j = 2", service["fenetres"]["30"]["tickets"] == 2)
        verifie("avance nulle sans versement", service["fenetres"]["30"]["avance"] == 0)
        verifie("manquant = vendu sur la meme fenetre",
                service["fenetres"]["30"]["manquant"] == 2 * prix)
    totaux = etat.get("totaux") or {}
    verifie("totaux 3 fenetres", set(totaux) == {"2", "5", "30"}, str(sorted(totaux)))
    verifie("total 2 j coherent", totaux.get("2", {}).get("vendu") == 2 * prix,
            str(totaux.get("2")))
    verifie("mikrotik non configure", etat.get("mikrotik", {}).get("etat") == "NON CONFIGURE",
            str(etat.get("mikrotik")))

    print("== forme neutralisee (accents, casse) ==")
    for recherche in ("SOUBRE", "soubré", "Soubré"):
        verifie(f"« {recherche} » trouve Soubre",
                monitor.etat_zone(recherche, db_path=db).get("trouve") is True)

    print("== zone inconnue ==")
    inconnu = monitor.etat_zone("ZONE_QUI_N_EXISTE_PAS", db_path=db)
    verifie("pas une erreur", inconnu.get("ok") is True, str(inconnu)[:120])
    verifie("trouve: false", inconnu.get("trouve") is False)
    verifie("aucun service", inconnu.get("services") == [])
    verifie("totaux a zero", inconnu["totaux"]["30"]["vendu"] == 0
            and inconnu["totaux"]["30"]["manquant"] == 0, str(inconnu.get("totaux")))

    print("== service declare sans vendeur ==")
    ok, message = core.definir_client_wifi(db, "WIFI_BOUAKE", ville="Bouake")
    verifie("client declare", ok, message)
    vide = monitor.etat_zone("Bouake", db_path=db)
    verifie("service vide trouve", vide.get("trouve") is True, str(vide)[:120])
    if vide.get("services"):
        verifie("aucun vendeur", vide["services"][0]["vendeurs"] == [],
                str(vide["services"][0]["vendeurs"]))
        verifie("zeros, pas le total des autres zones",
                vide["services"][0]["fenetres"]["30"]["vendu"] == 0,
                str(vide["services"][0]["fenetres"]["30"]))
    verifie("total de la zone vide a zero", vide["totaux"]["30"]["vendu"] == 0)

    print("== base client absente (aucune table) ==")
    orpheline = dossier / "pas_de_tables.db"
    casse = monitor.etat_zone("Soubre", db_path=orpheline)
    verifie("ok: false, pas d'exception", casse.get("ok") is False, str(casse)[:120])
    verifie("motif lisible", "lecture base client impossible" in (casse.get("erreur") or ""),
            str(casse.get("erreur")))

    print("== HTTP : requete / reponse ==")
    serveur = ThreadingHTTPServer(("127.0.0.1", 0), monitor.Handler)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    port = serveur.server_address[1]
    config.MONITOR_URL = f"http://127.0.0.1:{port}"
    config.DB_CLIENT = db
    reponse = evts.interroger("Soubre")
    verifie("interroger rend un dict", isinstance(reponse, dict), str(reponse)[:120])
    verifie("interroger voit le service", bool(reponse) and reponse.get("trouve") is True)
    verifie("interroger rend les totaux", bool(reponse) and reponse["totaux"]["30"]["vendu"] == 2 * prix)
    vide_http = evts.interroger("ZONE_QUI_N_EXISTE_PAS")
    verifie("zone inconnue en HTTP reste lisible",
            isinstance(vide_http, dict) and vide_http.get("trouve") is False, str(vide_http)[:120])

    config.DB_CLIENT = orpheline
    indisponible = evts.interroger("Soubre")
    verifie("base cassee -> ok: false, pas None", isinstance(indisponible, dict)
            and indisponible.get("ok") is False, str(indisponible)[:120])
    config.DB_CLIENT = db

    print("== portail : bloc consolide lu via /etat ==")
    import html as html_mod
    import re
    import portail

    def tableau_du_bloc(rendu: str) -> list[str]:
        """Lignes du <pre> : c'est la seule facon de verifier l'alignement."""
        contenu = re.search(r"<pre[^>]*>(.*?)</pre>", rendu, re.S).group(1)
        return html_mod.unescape(contenu).split("\n")

    lu = portail.etat_consolide("Soubre")
    verifie("le portail lit par /etat", isinstance(lu, dict) and lu.get("trouve") is True,
            str(lu)[:120])
    bloc = portail.bloc_etat_consolide(lu)
    verifie("bloc nomme la zone", "SOUBRE" in bloc.upper(), bloc[:120])
    verifie("bloc nomme le vendeur", "KOUASSI" in bloc)
    verifie("bloc titre les trois fenetres",
            all(t in bloc for t in ("2 JOURS", "5 JOURS", "30 JOURS")), bloc[:160])
    verifie("en-tetes ecrits une seule fois", bloc.count("&gt;ZONE") == 0 and bloc.count("VENDEURS") == 1,
            str(bloc.count("VENDEURS")))
    verifie("bloc annonce le MikroTik", "MIKROTIK : NON CONFIGURE" in bloc)
    verifie("bloc horodate la lecture", "lu via GET /etat à" in bloc)

    print("== alignement : montants larges et noms longs ==")
    large = {"ok": True, "ts": 1795000000,
             "services": [{"zone": "YOPOUGON ATTECOUBE-NORD", "wifi": "WIFI_MILLION_EXTREME_PLUS_2026",
                           "vendeurs": ["KOUASSI_JEAN_BAPTISTE", "TRAORE_ABDOULAYE"],
                           "fenetres": {c: {"vendu": 1250000.0, "avance": 980000.0,
                                            "manquant": 270000.0} for c in ("2", "5", "30")}},
                          {"zone": "SOUBRE", "wifi": "MILLION_WIFI", "vendeurs": ["KOUASSI"],
                           "fenetres": {c: {"vendu": 1200.0, "avance": 0.0,
                                            "manquant": 1200.0} for c in ("2", "5", "30")}}],
             "totaux": {c: {"vendu": 1251200.0, "avance": 980000.0, "manquant": 271200.0}
                        for c in ("2", "5", "30")},
             "mikrotik": {"etat": "HORS-LIGNE", "age_s": 4321}}
    lignes = tableau_du_bloc(portail.bloc_etat_consolide(large))
    rang = {cle: next(i for i, l in enumerate(lignes) if motif in l)
            for cle, motif in (("grand", "YOPOUGON"), ("total", "TOTAL"))}
    tableau = [l for l in lignes if l and (l[0] == "-" or "ZONE" in l or "YOPOUGON" in l
                                          or "SOUBRE" in l or l.startswith("TOTAL"))]
    verifie("toutes les lignes du tableau ont la meme longueur",
            len({len(l) for l in tableau}) == 1, str({len(l) for l in tableau}))
    verifie("montant a sept chiffres conserve", "1 250 000" in lignes[rang["grand"]],
            lignes[rang["grand"]][:120])
    verifie("noms longs coupes avec ellipse",
            "YOPOUGON ATTECO…" in lignes[rang["grand"]]
            and "KOUASSI_JEAN_BAPTISTE…" in lignes[rang["grand"]], lignes[rang["grand"]][:120])
    verifie("pas de virgule orpheline avant l'ellipse", ", …" not in lignes[rang["grand"]],
            lignes[rang["grand"]][:120])
    verifie("ligne TOTAL sans tiret parasite",
            "—" not in lignes[rang["total"]], lignes[rang["total"]][:120])
    verifie("total aligne sous le dernier 30 j",
            lignes[rang["total"]].rstrip().endswith("271 200")
            and len(lignes[rang["total"]]) == len(lignes[rang["grand"]]))

    print("== filtre par zone ==")
    filtre = portail.bloc_etat_consolide(lu, "Soubre")
    verifie("le titre rappelle la zone", "État consolidé — Soubre" in filtre, filtre[:140])
    vide = portail.bloc_etat_consolide({"ok": True, "services": [], "totaux": {},
                                        "mikrotik": {"etat": "NON CONFIGURE"}}, "ZONE_FANTOME")
    verifie("zone sans service : phrase, pas de tableau vide",
            "Aucun service pour « ZONE_FANTOME »" in vide and "<pre" not in vide, vide[:160])
    bord_filtre = portail.page_bord([], [], [], [], [], [], [], etat_service=lu,
                                    zone_etat="Soubre").decode()
    verifie("tableau de bord filtre", "État consolidé — Soubre" in bord_filtre)
    verifie("page zones sans filtre : pas de bloc",
            "État consolidé" not in portail.page_zones("", None, None).decode())
    avec_filtre = portail.page_zones("Soubre", [], lu).decode()
    verifie("page zones filtree : bloc present",
            "État consolidé — Soubre" in avec_filtre and "KOUASSI" in avec_filtre,
            avec_filtre[:120])

    coupee = portail.bloc_etat_consolide(None)
    verifie("liaison coupee -> phrase, pas de tableau", "non lu" in coupee and "<pre" not in coupee,
            coupee[:120])
    erreur = portail.bloc_etat_consolide({"ok": False, "erreur": "base cassee"})
    verifie("erreur du service affichee", "base cassee" in erreur, erreur[:120])

    tableau = portail.page_bord([], [], [], [], [], [], [], etat_service=lu).decode()
    verifie("tableau de bord porte le bloc", "État consolidé" in tableau and "KOUASSI" in tableau)
    sans_liaison = portail.page_bord([], [], []).decode()
    verifie("tableau de bord tient sans le service", "État consolidé non lu" in sans_liaison)

    serveur.shutdown()
    serveur.server_close()
    debut = time.time()
    arret = evts.interroger("Soubre")
    duree = time.time() - debut
    verifie("service arrete -> None", arret is None, repr(arret))
    verifie("echec rapide (< 5 s)", duree < 5, f"{duree:.1f} s")

    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    return 0 if ATTENDU["ko"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
