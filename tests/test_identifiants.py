"""Identifiants vendeur : numero de tablette, mot de passe chiffre, codes de lien.

Aucun appel Telegram, aucun serveur : couche metier + rendu Telegram.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import core  # noqa: E402
import ui  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_identifiants.db"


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

    print("== chiffrement des mots de passe ==")
    clair = "K7MF-9PXA-3RTQ"
    blob = core.chiffrer(clair)
    verifie("le blob ne contient pas le clair", clair not in blob, blob[:40])
    verifie("le blob est versionne", blob.startswith("v1."), blob[:8])
    verifie("dechiffrement identique", core.dechiffrer(blob) == clair, core.dechiffrer(blob))
    verifie("deux chiffrements du meme texte different", core.chiffrer(clair) != blob)
    verifie("blob altere rejete", core.dechiffrer(blob[:-4] + "AAAA") == "")
    verifie("blob vide = vide", core.dechiffrer("") == "")
    ancienne = os.environ.get("PORTAL_SECRET")
    os.environ["PORTAL_SECRET"] = "une-autre-cle"
    verifie("cle differente = illisible", core.dechiffrer(blob) == "")
    if ancienne is None:
        os.environ.pop("PORTAL_SECRET", None)
    else:
        os.environ["PORTAL_SECRET"] = ancienne

    print("== generation ==")
    mdp = core.generer_mot_de_passe()
    verifie("format 3 groupes de 4", len(mdp) == 14 and mdp.count("-") == 2, mdp)
    verifie("alphabet sans confusion", all(c in core.ALPHABET_MDP or c == "-" for c in mdp), mdp)
    verifie("jamais deux fois le meme", len({core.generer_mot_de_passe() for _ in range(50)}) == 50)

    print("== creation d'un vendeur ==")
    ok, msg = core.creer_vendeur(DB, "kouassi", "0707", "soubré", "aristide",
                                 "k@exemple.com", "million wifi", "M",
                                 tablette="tab 014 / b", mot_de_passe="")
    verifie("cree", ok, msg)
    fiche = core.fiche_vendeur(DB, "KOUASSI")
    verifie("mot de passe genere a la creation", len(fiche["mot_de_passe"]) == 14, fiche["mot_de_passe"])
    verifie("date de creation du mot de passe", bool(fiche["mdp_maj_le"]), fiche["mdp_maj_le"])
    verifie("tablette normalisee", fiche["tablette"] == "TAB014B", fiche["tablette"])
    verifie("code d'acces a 12 caracteres", len(fiche["code_acces"]) == 12, fiche["code_acces"])
    verifie("mot de passe absent du fichier en clair",
            fiche["mot_de_passe"].encode() not in DB.read_bytes())

    print("== mot de passe impose par l'administrateur ==")
    ok, msg = core.maj_vendeur(DB, "KOUASSI", {"tablette": "TAB-014", "mot_de_passe": "MONCHOIX-2026"})
    verifie("mise a jour acceptee", ok, msg)
    fiche = core.fiche_vendeur(DB, "KOUASSI")
    verifie("mot de passe impose conserve", fiche["mot_de_passe"] == "MONCHOIX-2026",
            fiche["mot_de_passe"])
    verifie("tablette conservee avec tiret", fiche["tablette"] == "TAB-014", fiche["tablette"])

    print("== regeneration ==")
    ancien = fiche["mot_de_passe"]
    ok, msg, nouveau = core.regenerer_mot_de_passe(DB, "KOUASSI")
    verifie("regeneration acceptee", ok and len(nouveau) == 14, f"{msg} {nouveau}")
    verifie("l'ancien ne marche plus", core.fiche_vendeur(DB, "KOUASSI")["mot_de_passe"] != ancien)
    verifie("le nouveau est relu", core.fiche_vendeur(DB, "KOUASSI")["mot_de_passe"] == nouveau)

    print("== deux vendeurs, identifiants distincts ==")
    core.creer_vendeur(DB, "yao", "0708", "soubré", "marie", "", "million wifi", "MME",
                       tablette="TAB-015")
    a, b = core.fiche_vendeur(DB, "KOUASSI"), core.fiche_vendeur(DB, "YAO")
    verifie("mots de passe differents", a["mot_de_passe"] != b["mot_de_passe"])
    verifie("codes differents", a["code_acces"] != b["code_acces"])
    verifie("chaque code retrouve son vendeur",
            core.vendeur_par_code_acces(DB, b["code_acces"]) == "YAO")

    print("== migration d'une base ancienne ==")
    import sqlite3
    vieille = RACINE / "test_identifiants_vieux.db"
    vieille.unlink(missing_ok=True)
    conn = sqlite3.connect(vieille)
    conn.execute("CREATE TABLE vendeurs (nom TEXT PRIMARY KEY, actif INTEGER DEFAULT 1, cree_le TEXT, "
                 "telephone TEXT DEFAULT '', zone TEXT DEFAULT '', prenom TEXT DEFAULT '', "
                 "email TEXT DEFAULT '', code_acces TEXT, numero INTEGER, wifi TEXT, civilite TEXT)")
    conn.execute("INSERT INTO vendeurs (nom, actif, code_acces, numero) VALUES ('ANCIEN', 1, 'A1B2C3', 1)")
    conn.commit()
    conn.close()
    core.init_db(vieille)
    f = core.fiche_vendeur(vieille, "ANCIEN")
    verifie("ancien code court remplace", len(f["code_acces"]) == 12, f["code_acces"])
    verifie("mot de passe cree pour l'ancienne fiche", len(f["mot_de_passe"]) == 14, f["mot_de_passe"])
    vieille.unlink(missing_ok=True)

    print("== code de service (HMAC, non devinable) ==")
    import hashlib
    code = core.code_service("MILLION_WIFI", "SOUBRE")
    verifie("10 caracteres", len(code) == 10, code)
    verifie("pas le sha1 public d'avant",
            code != hashlib.sha1(b"MILLION_WIFI|SOUBRE").hexdigest()[:8].upper())  # nosec B324
    verifie("stable", code == core.code_service("million wifi", "soubré"))
    verifie("deux zones, deux codes", code != core.code_service("MILLION_WIFI", "ABIDJAN"))

    print("== affichage Telegram : ordre Wi-Fi -> vendeur -> tablette -> mot de passe ==")
    fiche = core.fiche_vendeur(DB, "KOUASSI")
    bloc = ui.bloc_acces(fiche, "MILLION_WIFI - SOUBRE - KOUASSI")
    repere = [bloc.find(x) for x in ("Wi-Fi", "Vendeur", "Tablette", "Mot de passe")]
    verifie("quatre lignes", all(p >= 0 for p in repere), str(repere))
    verifie("ordre respecte", repere == sorted(repere), str(repere))
    verifie("mot de passe present", fiche["mot_de_passe"] in bloc)
    verifie("bouton de regeneration disponible", "f:mdp" in str(ui.kb_formulaire({}, False).inline_keyboard))
    gabarit = ui.texte_formulaire({"nom": "KOUASSI", "tablette": "TAB-014",
                                   "mot_de_passe": fiche["mot_de_passe"]}, True)
    verifie("case tablette dans le formulaire", "Tablette" in gabarit)
    verifie("case mot de passe dans le formulaire", "Mot de passe" in gabarit)

    print("== envoi automatique des identifiants ==")
    import asyncio
    import bot_client

    bot_client.DB = DB
    en_file = core.envois_en_attente(DB)
    verifie("creation = envoi en file", any(e["vendeur"] == "KOUASSI" for e in en_file),
            str([e["vendeur"] for e in en_file]))
    verifie("aucun doublon dans la file", core.demander_envoi(DB, "KOUASSI") is None)
    verifie("une seule ligne par vendeur",
            len([e for e in core.envois_en_attente(DB) if e["vendeur"] == "KOUASSI"]) == 1)
    verifie("le mot de passe n'est pas dans la file",
            all(core.fiche_vendeur(DB, e["vendeur"])["mot_de_passe"] not in str(e)
                for e in en_file))

    class FauxBot:
        def __init__(self, casse: bool = False):
            self.envoyes, self.casse = [], casse

        async def send_message(self, chat_id, texte, parse_mode=None):
            if self.casse:
                raise RuntimeError("403 bot bloque")
            self.envoyes.append((chat_id, texte))

    class FauxApp:
        def __init__(self, casse: bool = False):
            self.bot = FauxBot(casse)

    app = FauxApp()
    livres = asyncio.run(bot_client.livrer_envois(app))
    verifie("sans chat rattache, rien ne part", livres == 0 and app.bot.envoyes == [], str(livres))
    verifie("l'envoi reste en attente",
            any(e["vendeur"] == "YAO" for e in core.envois_en_attente(DB)))

    core.lier_client(DB, 4242, "KOUASSI")
    livres = asyncio.run(bot_client.livrer_envois(app))
    verifie("chat rattache = livraison", livres == 1 and len(app.bot.envoyes) == 1,
            f"{livres} {app.bot.envoyes}")
    chat, envoi = app.bot.envoyes[0]
    verifie("message au bon chat", chat == 4242, str(chat))
    for morceau in ("Identifiants", "Wi-Fi", "Tablette", "Mot de passe", "/client/"):
        verifie(f"message contient {morceau}", morceau in envoi)
    verifie("le mot de passe envoye est le bon",
            core.fiche_vendeur(DB, "KOUASSI")["mot_de_passe"] in envoi)
    verifie("la file se vide apres livraison",
            not any(e["vendeur"] == "KOUASSI" for e in core.envois_en_attente(DB)))

    print("== regeneration = nouvel envoi ==")
    ok, _, nouveau = core.regenerer_mot_de_passe(DB, "KOUASSI")
    verifie("regeneration en file", ok and any(e["vendeur"] == "KOUASSI"
                                               for e in core.envois_en_attente(DB)))
    app.bot.envoyes.clear()
    asyncio.run(bot_client.livrer_envois(app))
    verifie("le nouveau mot de passe part", app.bot.envoyes and nouveau in app.bot.envoyes[0][1],
            str(app.bot.envoyes[:1]))

    print("== echec Telegram ==")
    core.demander_envoi(DB, "KOUASSI")
    asyncio.run(bot_client.livrer_envois(FauxApp(casse=True)))
    apres = {(e["vendeur"], e["id"]): (e["tentatives"], e["erreur"])
             for e in core.envois_en_attente(DB)}
    verifie("un echec incremente les tentatives",
            any(e["vendeur"] == "KOUASSI" and e["tentatives"] == 1 and e["erreur"]
                for e in core.envois_en_attente(DB)), str(apres))
    verifie("un vendeur sans chat n'est pas tente",
            any(e["vendeur"] == "YAO" and e["tentatives"] == 0 for e in core.envois_en_attente(DB)),
            str(apres))
    for _ in range(2):                     # trois echecs = abandon de la ligne
        asyncio.run(bot_client.livrer_envois(FauxApp(casse=True)))
    verifie("trois echecs = on n'insiste plus",
            not any(e["vendeur"] == "KOUASSI" for e in core.envois_en_attente(DB)),
            str(core.envois_en_attente(DB)))

    print("== suppression = file annulee ==")
    verifie("YAO encore en file", any(e["vendeur"] == "YAO" for e in core.envois_en_attente(DB)))
    core.supprimer_vendeur(DB, "YAO")
    verifie("envoi annule avec le vendeur",
            not any(e["vendeur"] == "YAO" for e in core.envois_en_attente(DB)))

    print("== mot de passe illisible ==")
    conn = core.connect(DB)
    with conn:
        conn.execute("UPDATE vendeurs SET mdp_chiffre = 'v1.casse' WHERE nom = 'KOUASSI'")
    conn.close()
    casse = core.fiche_vendeur(DB, "KOUASSI")
    verifie("fiche signale l'illisibilite", casse["mdp_illisible"] is True, str(casse["mdp_illisible"]))
    avert = ui.texte_identifiants(casse, "MILLION_WIFI - SOUBRE - KOUASSI")
    verifie("le message previent au lieu de mentir", "plus lisible" in avert, avert)

    print("== liens du message : plateforme et bot ==")
    fiche = core.fiche_vendeur(DB, "KOUASSI")
    complet = ui.texte_identifiants(
        fiche, "MILLION_WIFI - SOUBRE - KOUASSI",
        "http://127.0.0.1:8100/client/" + fiche["code_acces"],
        "https://t.me/CLIENT_NOM_bot?start=" + fiche["code_acces"])
    verifie("lien plateforme present", "/client/" + fiche["code_acces"] in complet, complet[-160:])
    verifie("lien du bot client present avec le code du vendeur",
            f"t.me/CLIENT_NOM_bot?start={fiche['code_acces']}" in complet, complet[-160:])
    verifie("le code du lien rattache bien le chat a ce vendeur",
            core.vendeur_par_code(DB, fiche["code_acces"]) == "KOUASSI",
            str(core.vendeur_par_code(DB, fiche["code_acces"])))
    sans = ui.texte_identifiants(fiche, "MILLION_WIFI - SOUBRE - KOUASSI")
    verifie("sans arguments : aucun lien invente", "t.me/" not in sans and "/client/" not in sans,
            sans[-120:])

    print("== bouton d'envoi sur la fiche ==")
    verifie("bouton identifiants present",
            "v:ident:KOUASSI" in str(ui.fiche_vendeur("KOUASSI", True).inline_keyboard))

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
