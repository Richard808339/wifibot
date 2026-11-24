"""Bot client MILLION_WIFI — menus cliquables + commandes historiques.

Demarrage :  .venv\\Scripts\\python.exe bot_client.py
"""
from __future__ import annotations

import asyncio
import logging

import httpx
from telegram import Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

import config
import agents_sante
import core
import auth
import evts
import formulaire
import rapport
import ui
import verrou

import journal

journal.configurer("bot_client")
log = logging.getLogger("wifi.client")

DB = config.DB_CLIENT
ETATS: dict[int, dict] = {}          # chat_id -> {"action": str, "data": dict}
DERNIER_BATTEMENT: dict[str, str] = {"ok": "jamais"}


# ------------------------------------------------------------------ helpers --
def autorise(update: Update) -> bool:
    if not config.ADMIN_IDS:
        return True
    user = update.effective_user
    return bool(user and user.id in config.ADMIN_IDS)


ANTIBRUTE = auth.AntiBruteforce()
ADMIN_SEULEMENT = ("f:", "v:new", "v:lot:", "v:lotc:", "c:edit", "c:edc:")


def est_admin(update: Update) -> bool:
    """Admin = id Telegram liste dans ADMIN_IDS, ou chat authentifie par mot de passe."""
    user = update.effective_user
    if config.ADMIN_IDS and user and user.id in config.ADMIN_IDS:
        return True
    if not config.AUTH_REQUISE:
        return True
    try:
        return auth.est_admin(DB, update.effective_chat.id)
    except Exception:
        return False


async def refus(update: Update) -> None:
    identifiant = getattr(update.effective_user, "id", "?")
    # toute tentative hors liste est bloquee ET remontee au bot de surveillance
    evts.acces_refuse("bot_client", f"telegram={identifiant}", "identifiant non autorise")
    texte = f"⛔ Accès réservé.\nTon identifiant Telegram : {identifiant}"
    if update.callback_query:
        await update.callback_query.edit_message_text(texte)
    else:
        await update.message.reply_text(texte)


async def ecran(update: Update, texte: str, clavier) -> None:
    """Affiche un ecran, que l'on vienne d'un message ou d'un bouton."""
    if update.callback_query:
        await update.callback_query.edit_message_text(texte, reply_markup=clavier, parse_mode="HTML")
    else:
        await update.message.reply_text(texte, reply_markup=clavier, parse_mode="HTML")


def nb_vendeurs() -> int:
    return len(core.lister_vendeurs(DB))


async def publier(action: str, vendeur: str = "", montant: float = 0.0, detail: str = "") -> None:
    """Previent le service de surveillance : deux bots Telegram ne peuvent pas se
    parler, donc c'est un appel HTTP au service commun qui sert de bus d'evenements."""
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.post(config.MONITOR_URL + "/event", json={
                "bot_id": config.BOT_ID, "action": action, "vendeur": vendeur,
                "montant": montant, "detail": detail,
            })
    except Exception as exc:            # surveillance arretee : l'action reste valide
        log.debug("evenement non transmis : %s", exc)


async def demander(update: Update, texte: str, action: str, data: dict | None = None) -> None:
    ETATS[update.effective_chat.id] = {"action": action, "data": data or {}}
    await ecran(update, texte, ui.menu_vendeurs() if action == "new_vendeur" else None)


# ----------------------------------------------------------------- commandes --
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    # lien direct : t.me/CLIENT_NOM_bot?start=CODE -> rattache le client a son vendeur
    args = list(getattr(context, "args", None) or [])
    if args:
        chat = update.effective_chat.id
        nom = core.vendeur_par_code(DB, args[0])
        if nom:
            core.lier_client(DB, chat, nom)
            evts.publier("ACCES_AUTORISE", nom, 0, f"origine=bot_client | chat={chat} | lien",
                         bot_id=config.BOT_ID)
            await livrer_si_possible(context)   # le vendeur vient d'ouvrir son lien
            return await route_client(update, "menu")
        return await ecran(update, "⚠️ <b>Lien inconnu</b>\n\nCe code ne correspond à aucun vendeur "
                                   "actif. Demande un nouveau lien à ton fournisseur.",
                           ui.kb_login())
    if est_admin(update):
        return await ecran(update, ui.texte_menu(config.BOT_LABEL, nb_vendeurs()),
                           ui.menu_principal(config.BOT_LABEL, True))
    chat = update.effective_chat.id
    if config.AUTH_REQUISE and not core.vendeur_du_chat(DB, chat):
        ETATS[chat] = {"action": "login", "data": {}}
        return await ecran(update, ui.texte_login(), ui.kb_login())
    return await route_client(update, "menu")


async def cmd_monid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Ton identifiant Telegram : {update.effective_user.id}\n"
                                    f"(à mettre dans config.ADMIN_IDS pour restreindre l'accès)")


async def cmd_donner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    if not est_admin(update):
        return await ecran(update, "🔐 Action réservée à l'administrateur.",
                           ui.menu_principal(config.BOT_LABEL, False))
    try:
        nom, coupure, qte = context.args[0], int(context.args[1]), int(context.args[2])
    except (IndexError, ValueError):
        return await update.message.reply_text("Format : /donner [vendeur] [200|500|1000] [quantite]")
    ok, msg = core.attribuer_lot(DB, nom, coupure, qte)
    if ok:
        await publier("LOT_ATTRIBUE", nom.upper(), detail=f"{qte}x{coupure}F")
    await ecran(update, ("✅ " if ok else "⚠️ ") + msg, ui.fiche_vendeur(nom.upper()) if ok else ui.menu_vendeurs())


async def cmd_couper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    if not est_admin(update):
        return await ecran(update, "🔐 Action réservée à l'administrateur.",
                           ui.menu_principal(config.BOT_LABEL, False))
    try:
        nom, coupure, qte = context.args[0], int(context.args[1]), int(context.args[2])
    except (IndexError, ValueError):
        return await update.message.reply_text("Format : /couper [vendeur] [200|500|1000] [quantite]")
    ok, msg, codes = core.creer_tickets(DB, nom, coupure, qte)
    if ok:
        await publier("TICKETS_CREES", nom.upper(), montant=core.prix_de(DB, coupure) * qte,
                      detail=f"{qte}x{coupure}F")
    corps = msg + ("\n\nCodes :\n" + "\n".join(codes[:15]) if ok else "")
    await ecran(update, ("✅ " if ok else "⚠️ ") + corps, ui.fiche_vendeur(nom.upper()) if ok else ui.menu_tickets())


async def cmd_stock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    if not context.args:
        return await ecran(update, "📦 Choisis un vendeur :", ui.liste_vendeurs([v["nom"] for v in core.lister_vendeurs(DB)], "v:stock"))
    nom = context.args[0].upper()
    await ecran(update, ui.texte_vendeur(core.fiche_vendeur(DB, nom)), ui.fiche_vendeur(nom))


async def cmd_verser(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    if not est_admin(update):
        return await ecran(update, "🔐 Action réservée à l'administrateur.",
                           ui.menu_principal(config.BOT_LABEL, False))
    try:
        nom, montant = context.args[0], float(context.args[1])
    except (IndexError, ValueError):
        return await update.message.reply_text("Format : /verser [vendeur] [montant]")
    ok, msg = core.verser(DB, nom, montant)
    if ok:
        await publier("VERSEMENT", nom.upper(), montant=montant)
    await ecran(update, ("✅ " if ok else "⚠️ ") + msg, ui.fiche_vendeur(nom.upper()) if ok else ui.menu_paiements())


async def cmd_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/code [vendeur] [coupure] [quantite] [wifi] — ou /code vendre [CODE]."""
    if not autorise(update):
        return await refus(update)
    if not est_admin(update):
        return await ecran(update, "🔐 Action réservée à l'administrateur.",
                           ui.menu_principal(config.BOT_LABEL, False))
    args = list(context.args or [])
    if len(args) >= 2 and args[0].lower() == "vendre":
        ok, msg = core.vendre_code(DB, args[1])
        if ok:
            evts.publier("CODE_VENDU", msg.split("pour ")[-1].rstrip("."), 0, args[1].upper(),
                         config.BOT_ID)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + msg, ui.menu_tickets())
    if len(args) < 3:
        return await update.message.reply_text(
            "Format :\n/code [vendeur] [coupure] [quantite] [wifi]\n"
            "/code vendre [CODE]\n\nExemple : /code KOFFI 200 20 MILLION_WIFI")
    nom, wifi = args[0].upper(), (args[3] if len(args) > 3 else "")
    try:
        coupure, quantite = int(args[1]), int(args[2])
    except ValueError:
        return await update.message.reply_text("La coupure et la quantite doivent etre des nombres.")
    wifi = wifi or core.fiche_vendeur(DB, nom)["wifi"] or config.BOT_LABEL
    ok, msg, codes = core.generer_lot(DB, nom, wifi, coupure, quantite)
    if ok:
        evts.publier("CODE_GENERE", nom, 0, f"{quantite}x{coupure}F | wifi={wifi}", config.BOT_ID)
    corps = msg + ("\n\n" + "\n".join(codes[:20]) + ("\n…" if len(codes) > 20 else "")
                   if ok else "")
    return await ecran(update, ("✅ " if ok else "⚠️ ") + corps,
                       ui.fiche_vendeur(nom) if ok else ui.menu_tickets())


async def cmd_portail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/portail : les liens d'acces, sans bouton (les claviers gardent leur forme).

    Le lien d'administration est le portail complet ; le lien vendeur est celui du chat
    rattache, s'il y en a un. Rien n'est invente : sans vendeur lie, seule la page de
    connexion est envoyee.
    """
    if not autorise(update):
        return await refus(update)
    chat = update.effective_chat.id
    adm = est_admin(update)
    nom = core.vendeur_du_chat(DB, chat)
    lignes = ["🔐 <b>Page de connexion</b> — administration du portail :",
              f"<code>{config.PORTAL_URL}/</code>"]
    if nom:
        fiche = core.fiche_vendeur(DB, nom)
        if fiche.get("code_acces"):
            lignes += ["", f"🏪 <b>Ma plateforme</b> ({nom}, lecture seule, imprimable et PDF) :",
                       f"<code>{config.PORTAL_URL}/client/{fiche['code_acces']}</code>"]
    lignes += ["", "<i>Le portail ecoute sur cette machine (127.0.0.1). Depuis un telephone, "
                   "il faut l'ouvrir au reseau local (WIFIBOT_BIND=0.0.0.0) ou passer par "
                   "l'adresse publique derriere Caddy.</i>"]
    return await ecran(update, "\n".join(lignes),
                       ui.fiche_vendeur(nom, adm) if nom else ui.menu_principal(config.BOT_LABEL,
                                                                               nb_vendeurs()))


async def cmd_bilan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    await ecran(update, ui.texte_bilan(core.bilan_global(DB)), ui.menu_bilan())


# ------------------------------------------------------------------ boutons ---
async def route_client(update: Update, data: str) -> None:
    """Espace client : uniquement SON vendeur, son Wi-Fi et les tarifs. Rien d'autre."""
    chat = update.effective_chat.id
    vendeur = core.vendeur_du_chat(DB, chat)
    if not vendeur:
        return await ecran(update, ui.texte_non_rattache(), ui.menu_principal(config.BOT_LABEL, False))
    fiche = core.fiche_vendeur(DB, vendeur)
    etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"])
    if data in ("menu", "cli:espace", "refresh"):
        web = f"{config.PORTAL_URL}/client/{core.code_acces(DB, vendeur)}"
        return await ecran(update, ui.texte_espace_client(fiche, etiquette, core.tarifs(DB), web),
                           ui.menu_principal(config.BOT_LABEL, False))
    if data == "cli:tarifs":
        return await ecran(update, ui.texte_couts(core.tarifs(DB)),
                           ui.menu_principal(config.BOT_LABEL, False))
    if data == "s:status":
        return await ecran(update, f"🩺 <b>{etiquette}</b>\n\nSolde à verser : <b>{fiche['dette']:.0f} F</b>",
                           ui.menu_principal(config.BOT_LABEL, False))
    return await ecran(update, "⛔ Action indisponible sur cet accès.",
                       ui.menu_principal(config.BOT_LABEL, False))


FORM = formulaire.Formulaire(ETATS, lambda: DB, publier, ecran)


async def montrer_formulaire(update: Update) -> None:
    return await FORM.montrer(update)


async def route_formulaire(update: Update, data: str) -> None:
    return await FORM.route(update, data)


async def on_bouton(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    if not autorise(update):
        return await refus(update)

    data = q.data or ""
    log.info("clic %s", data)
    adm = est_admin(update)

    if data == "auth:login":
        ETATS[update.effective_chat.id] = {"action": "login", "data": {}}
        return await ecran(update, ui.texte_login(), ui.kb_login())

    if not adm:
        return await route_client(update, data)

    if data.startswith("cli:lien:"):
        nom = data.split(":", 2)[2]
        fiche = core.fiche_vendeur(DB, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"])
        code = core.code_acces(DB, nom)
        lien = f"https://t.me/{config.CLIENT_BOT_USERNAME}?start={code}"
        web = f"{config.PORTAL_URL}/client/{code}"
        return await ecran(update, ui.texte_lien(etiquette, lien, code, web), ui.fiche_vendeur(nom))

    parts = data.split(":")
    action, args = parts[0], parts[1:]
    nom_vendeurs = [v["nom"] for v in core.lister_vendeurs(DB)]

    if data == "menu":
        return await ecran(update, ui.texte_menu(config.BOT_LABEL, nb_vendeurs()), ui.menu_principal(config.BOT_LABEL, adm))

    if data == "rep:demander":
        ok, message, _ = rapport.demander(DB, update.effective_chat.id, "le bot client", adm)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + message,
                           ui.menu_principal(config.BOT_LABEL, adm))

    # ---- vendeurs
    if data == "v:menu":
        return await ecran(update, "👤 <b>Vendeurs</b>\nCrée, recherche ou ouvre la fiche d'un vendeur.", ui.menu_vendeurs())
    if data == "v:new":
        ETATS[update.effective_chat.id] = {"action": "form",
                                           "data": {"draft": {}, "existant": False, "original": ""}}
        return await montrer_formulaire(update)
    if data.startswith("f:"):
        await route_formulaire(update, data)
        return await livrer_si_possible(context)   # creation/modif : identifiants
    if data == "v:search":
        return await demander(update, "🔎 Envoie un nom, un téléphone ou une zone.", "search")
    if data == "v:list":
        if not nom_vendeurs:
            return await ecran(update, "Aucun vendeur. Utilise « ➕ Créer un vendeur ».", ui.menu_vendeurs())
        return await ecran(update, "👥 Choisis un vendeur :", ui.liste_vendeurs(nom_vendeurs))
    if action == "v" and args and args[0] == "card":
        nom = args[1]
        return await ecran(update, ui.texte_vendeur(core.fiche_vendeur(DB, nom)), ui.fiche_vendeur(nom, adm))
    if action == "v" and args and args[0] == "stock":
        nom = args[1]
        return await ecran(update, ui.texte_vendeur(core.fiche_vendeur(DB, nom)), ui.fiche_vendeur(nom, adm))
    if action == "v" and args and args[0] == "recap":
        nom = args[1]
        fiche = core.fiche_vendeur(DB, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"])
        return await ecran(update, ui.texte_recap_client(fiche, core.tarifs(DB), etiquette),
                           ui.fiche_vendeur(nom, adm))
    if action == "v" and args and args[0] == "ident":
        nom = args[1]
        fiche = core.fiche_vendeur(DB, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"],
                                 fiche["nom"], fiche["prenom"])
        web = f"{config.PORTAL_URL}/client/{fiche['code_acces']}"
        core.demander_envoi(DB, nom)
        await livrer_si_possible(context)
        reste = [e for e in core.envois_en_attente(DB) if e["vendeur"] == nom]
        chats = core.chats_du_vendeur(DB, nom)
        if not reste:
            etat = "📤 Envoyé au vendeur sur Telegram."
        elif chats:
            etat = "⚠️ Telegram a refusé l'envoi — transmets le bloc ci-dessous à la main."
        else:
            etat = ("⏳ Aucun chat rattaché à ce vendeur : il recevra ce message dès qu'il "
                    "ouvrira son lien. En attendant, transmets le bloc ci-dessous.")
        return await ecran(update, ui.texte_identifiants(
            fiche, etiquette, web,
            f"https://t.me/{config.CLIENT_BOT_USERNAME}?start={fiche['code_acces']}") + "\n\n" + etat,
                           ui.fiche_vendeur(nom, adm))
    if action == "v" and args and args[0] == "lot":
        nom = args[1]
        return await ecran(update, f"➕ <b>Lot pour {nom}</b>\nChoisis la coupure :",
                           ui.choix_coupure(core.tarifs(DB), f"v:lotc:{nom}"))
    if action == "v" and args and args[0] == "lotc":
        nom, coupure = args[1], int(args[2])
        return await demander(update, f"➕ Combien de tickets {coupure} F pour {nom} ?", "lot_qty",
                              {"vendeur": nom, "coupure": coupure})
    if action == "v" and args and args[0] == "mk":
        nom = args[1]
        return await ecran(update, f"🎟 <b>Tickets pour {nom}</b>\nChoisis la coupure :",
                           ui.choix_coupure(core.tarifs(DB), f"v:mkc:{nom}"))
    if action == "v" and args and args[0] == "mkc":
        nom, coupure = args[1], int(args[2])
        return await demander(update, f"🎟 Combien de tickets {coupure} F pour {nom} ?", "ticket_qty",
                              {"vendeur": nom, "coupure": coupure})

    # ---- tickets
    if data == "t:menu":
        return await ecran(update, "🎟 <b>Tickets</b>\nCrée un ticket (code) ou consulte le stock.", ui.menu_tickets())
    if data == "t:new":
        return await ecran(update, "🎟 Choisis la coupure :", ui.choix_coupure(core.tarifs(DB), "t:newc"))
    if action == "t" and args and args[0] == "newc":
        coupure = int(args[1])
        if not nom_vendeurs:
            return await ecran(update, "Aucun vendeur : crée d'abord un vendeur.", ui.menu_vendeurs())
        return await ecran(update, f"🎟 {coupure} F — choisis le vendeur :",
                           ui.choix_vendeur(nom_vendeurs, f"t:vend:{coupure}"))
    if action == "t" and args and args[0] == "vend":
        coupure, nom = int(args[1]), args[2]
        return await demander(update, f"🎟 Combien de tickets {coupure} F pour {nom} ?", "ticket_qty",
                              {"vendeur": nom, "coupure": coupure})
    if data == "t:stock":
        if not nom_vendeurs:
            return await ecran(update, "Aucun vendeur.", ui.menu_tickets())
        return await ecran(update, "📦 Stock de quel vendeur ?", ui.liste_vendeurs(nom_vendeurs, "v:stock"))

    # ---- couts
    if data == "c:menu":
        return await ecran(update, ui.texte_couts(core.tarifs(DB)), ui.menu_couts())
    if data == "c:edit":
        return await ecran(update, "✏️ Quel tarif modifier ?", ui.choix_coupure(core.tarifs(DB), "c:edc"))
    if action == "c" and args and args[0] == "edc":
        coupure = int(args[1])
        return await demander(update, f"✏️ Nouveau prix pour la coupure {coupure} F ?", "prix", {"coupure": coupure})

    # ---- versements
    if data == "p:menu":
        return await ecran(update, "🧾 <b>Versements</b>\nEnregistre un versement ou consulte les dettes.", ui.menu_paiements())
    if data == "p:new":
        if not nom_vendeurs:
            return await ecran(update, "Aucun vendeur.", ui.menu_paiements())
        return await ecran(update, "🧾 Versement de quel vendeur ?", ui.liste_vendeurs(nom_vendeurs, "p:new"))
    if action == "p" and args and args[0] == "new":
        nom = args[1]
        return await demander(update, f"🧾 Montant versé par {nom} (en F) ?", "versement", {"vendeur": nom})
    if data == "p:dettes":
        rows = [r for r in core.bilan_global(DB) if (r["dette_actuelle"] or 0) > 0]
        corps = "\n".join(f"• {r['vendeur']} : {r['dette_actuelle']:.0f} F" for r in rows) or "Aucune dette 🎉"
        return await ecran(update, "📊 <b>Dettes</b>\n\n" + corps, ui.menu_paiements())

    # ---- bilan
    if data == "b:menu":
        return await ecran(update, "📈 <b>Bilan</b>", ui.menu_bilan())
    if data == "b:global":
        return await ecran(update, ui.texte_bilan(core.bilan_global(DB)), ui.menu_bilan())
    if data == "b:vendeurs":
        if not nom_vendeurs:
            return await ecran(update, "Aucun vendeur.", ui.menu_bilan())
        return await ecran(update, "👥 Fiche de quel vendeur ?", ui.liste_vendeurs(nom_vendeurs))
    if data == "b:hist":
        return await ecran(update, ui.texte_historique(core.historique(DB)), ui.menu_bilan())

    # ---- statut
    if data == "s:status":
        st = core.stats(DB)
        texte = (f"🩺 <b>Statut du bot</b>\n\n"
                 f"• Vendeurs : {st['vendeurs']}\n• Tickets créés : {st['tickets']}\n"
                 f"• Encaisse : {st['encaisse']:.0f} F\n• Dette totale : {st['dette']:.0f} F\n\n"
                 f"Surveillance : {config.MONITOR_URL}\nDernier battement : {DERNIER_BATTEMENT['ok']}")
        return await ecran(update, texte, ui.menu_principal(config.BOT_LABEL, adm))

    return await ecran(update, ui.texte_menu(config.BOT_LABEL, nb_vendeurs()), ui.menu_principal(config.BOT_LABEL, adm))


# ---------------------------------------------------------------- saisie ------
async def on_texte(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not autorise(update):
        return await refus(update)
    chat = update.effective_chat.id
    etat = ETATS.get(chat)
    adm = est_admin(update)
    texte = (update.message.text or "").strip()
    log.info("saisie (%s) : %r", (ETATS.get(chat) or {}).get("action"), texte[:40])
    if not etat:
        return await ecran(update, ui.texte_menu(config.BOT_LABEL, nb_vendeurs()), ui.menu_principal(config.BOT_LABEL, adm))

    action, data = etat["action"], etat["data"]
    ETATS.pop(chat, None)

    if action == "login":
        if not config.AUTH_REQUISE:
            ETATS.pop(chat, None)
            return await ecran(update, ui.texte_menu(config.BOT_LABEL, nb_vendeurs()),
                               ui.menu_principal(config.BOT_LABEL, True))
        if not ANTIBRUTE.autorise(chat):
            ETATS.pop(chat, None)
            return await ecran(update, "⛔ Trop d'essais. Réessaie dans 5 minutes.",
                               ui.menu_principal(config.BOT_LABEL, False))
        if (core.verifier_mot_de_passe_admin(DB, config.BOT_LABEL, texte)
                or (not core.compte_admin(DB, core.cle_compte_admin(DB, config.BOT_LABEL))
                    and auth.verifier(texte, config.ADMIN_PASSWORD_HASH))):
            ANTIBRUTE.reussite(chat)
            auth.promouvoir(DB, chat)
            ETATS.pop(chat, None)
            try:                        # ne pas laisser le mot de passe dans l'historique
                await update.message.delete()
            except Exception:
                pass
            log.info("connexion admin reussie (chat %s)", chat)
            return await ecran(update, "✅ <b>Connecté en administrateur.</b>\n\n"
                               + ui.texte_menu(config.BOT_LABEL, nb_vendeurs()),
                               ui.menu_principal(config.BOT_LABEL, True))
        restants = ANTIBRUTE.echec(chat)
        ETATS[chat] = {"action": "login", "data": {}}
        try:
            await update.message.delete()
        except Exception:
            pass
        log.warning("mot de passe admin refuse (chat %s, %s essai(s) restant(s))", chat, restants)
        return await ecran(update, f"⛔ Mot de passe incorrect. {restants} essai(s) restant(s).",
                           ui.kb_login())

    if action == "form" and not adm:
        ETATS.pop(chat, None)
        return await ecran(update, "🔐 La gestion des vendeurs est réservée à l'administrateur.",
                           ui.menu_principal(config.BOT_LABEL, False))

    if action == "form":
        ETATS[chat] = {"action": action, "data": data}   # on_texte a vide le magasin avant dispatch
        await FORM.saisie(update, texte)
        return await livrer_si_possible(context)

    if action == "search":
        trouves = core.rechercher(DB, texte)
        if not trouves:
            return await ecran(update, f"🔎 Aucun vendeur ne contient « {texte} ».", ui.menu_vendeurs())
        return await ecran(update, f"🔎 {len(trouves)} résultat(s) :",
                           ui.liste_vendeurs([v["nom"] for v in trouves]))

    if action == "lot_qty":
        try:
            qte = int(texte)
        except ValueError:
            return await ecran(update, "⚠️ Envoie un nombre entier.", ui.menu_vendeurs())
        ok, msg = core.attribuer_lot(DB, data["vendeur"], data["coupure"], qte)
        if ok:
            await publier("LOT_ATTRIBUE", data["vendeur"], detail=f"{qte}x{data['coupure']}F")
        return await ecran(update, ("✅ " if ok else "⚠️ ") + msg, ui.fiche_vendeur(data["vendeur"]))

    if action == "ticket_qty":
        try:
            qte = int(texte)
        except ValueError:
            return await ecran(update, "⚠️ Envoie un nombre entier.", ui.menu_tickets())
        ok, msg, codes = core.creer_tickets(DB, data["vendeur"], data["coupure"], qte)
        if ok:
            await publier("TICKETS_CREES", data["vendeur"], montant=core.prix_de(DB, data["coupure"]) * qte,
                          detail=f"{qte}x{data['coupure']}F")
        corps = msg + ("\n\n" + "\n".join(codes[:20]) if ok else "")
        return await ecran(update, ("✅ " if ok else "⚠️ ") + corps, ui.fiche_vendeur(data["vendeur"]))

    if action == "versement":
        try:
            montant = float(texte.replace(" ", "").replace(",", "."))
        except ValueError:
            return await ecran(update, "⚠️ Envoie un montant (ex. 5000).", ui.menu_paiements())
        ok, msg = core.verser(DB, data["vendeur"], montant)
        if ok:
            await publier("VERSEMENT", data["vendeur"], montant=montant)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + msg, ui.fiche_vendeur(data["vendeur"]))

    if action == "prix":
        try:
            prix = float(texte.replace(" ", "").replace(",", "."))
        except ValueError:
            return await ecran(update, "⚠️ Envoie un prix (ex. 500).", ui.menu_couts())
        ok, msg = core.modifier_tarif(DB, data["coupure"], prix)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + msg + "\n\n" + ui.texte_couts(core.tarifs(DB)),
                           ui.menu_couts())


# ------------------------------------------------- livraison identifiants ---
async def _dire(app: Application, chat: int, texte: str) -> None:
    try:
        await app.bot.send_message(chat, texte, parse_mode="HTML")
    except Exception as exc:
        log.warning("message a %s non envoye : %s", chat, exc)


async def livrer_si_possible(context) -> int:
    """Livraison depuis un handler : les harnais de test n'ont pas d'application."""
    app = getattr(context, "application", None)
    if app is None:
        return 0
    return await livrer_envois(app)


async def livrer_envois(app: Application, prevenir_chat: int | None = None) -> int:
    """Livre les identifiants en attente aux vendeurs rattaches a ce bot.

    Le bot client est le seul a pouvoir ecrire a un vendeur (c'est SON lien que le
    vendeur a ouvert). Un envoi sans chat rattache reste en file : il part a la
    premiere connexion du vendeur. Trois echecs Telegram = on abandonne la ligne.
    """
    livres = 0
    for envoi in core.envois_en_attente(DB):
        chats = core.chats_du_vendeur(DB, envoi["vendeur"])
        if not chats:
            continue                    # vendeur pas encore connecte : on garde la file
        fiche = core.fiche_vendeur(DB, envoi["vendeur"])
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"],
                                 fiche["nom"], fiche["prenom"])
        texte = ui.texte_identifiants(fiche, etiquette,
                                      f"{config.PORTAL_URL}/client/{fiche['code_acces']}",
                                      f"https://t.me/{config.CLIENT_BOT_USERNAME}"
                                      f"?start={fiche['code_acces']}")
        parti = False
        for chat in chats:
            try:
                await app.bot.send_message(chat, texte, parse_mode="HTML")
                parti = True
            except Exception as exc:
                log.warning("identifiants non envoyes a %s : %s", chat, exc)
        if parti:
            core.marquer_envoi(DB, envoi["id"])
            livres += 1
            log.info("identifiants envoyes a %s (%s chat(s))", envoi["vendeur"], len(chats))
            if prevenir_chat:
                await _dire(app, prevenir_chat,
                            f"📤 Identifiants envoyés à <b>{envoi['vendeur']}</b> sur Telegram.")
        else:
            core.marquer_envoi(DB, envoi["id"], erreur="telegram refuse")
    return livres


# ------------------------------------------------------------- surveillance ---
async def battement_loop(app: Application) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                st = core.stats(DB)
                await client.post(config.MONITOR_URL + "/heartbeat", json={
                    "bot_id": config.BOT_ID, "name": config.BOT_LABEL,
                    "vendeurs": st["vendeurs"], "tickets": st["tickets"],
                    "dette": st["dette"], "encaisse": st["encaisse"],
                })
                from datetime import datetime
                DERNIER_BATTEMENT["ok"] = datetime.now().strftime("%H:%M:%S")
                await asyncio.to_thread(agents_sante.battre, "client", "Agent Client", "actif",
                                        f"{st['vendeurs']} vendeur(s), {st['tickets']} ticket(s)")
                await livrer_envois(app)
            except Exception as exc:  # service de surveillance arrete : on continue
                log.debug("battement non envoye : %s", exc)
            await asyncio.sleep(config.HEARTBEAT_SECONDS)


async def post_init(app: Application) -> None:
    app.create_task(battement_loop(app))
    log.info("bot client %s demarre (base %s)", config.BOT_LABEL, DB)


async def erreur_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Une erreur reseau/API ne doit pas arreter le bot ni polluer la console."""
    if type(context.error).__name__ == "Conflict":
        log.warning("409 Conflict : un autre programme interroge ce jeton (2 instances ?)")
    else:
        log.warning("erreur ignoree : %r", context.error)


def main() -> None:
    core.init_db(DB)
    auth.init_table(DB)
    cadenas = verrou.prendre_verrou(config.BASE / "bot_client.lock")
    try:
        app = Application.builder().token(config.TOKEN_CLIENT).post_init(post_init).build()
        app.add_handler(CommandHandler("start", cmd_start))
        app.add_handler(CommandHandler("menu", cmd_start))
        app.add_handler(CommandHandler("monid", cmd_monid))
        app.add_handler(CommandHandler("donner", cmd_donner))
        app.add_handler(CommandHandler("couper", cmd_couper))
        app.add_handler(CommandHandler("stock", cmd_stock))
        app.add_handler(CommandHandler("verser", cmd_verser))
        app.add_handler(CommandHandler("code", cmd_code))
        app.add_handler(CommandHandler("bilan", cmd_bilan))
        app.add_handler(CommandHandler("portail", cmd_portail))
        app.add_handler(CommandHandler("lien", cmd_portail))
        app.add_handler(CallbackQueryHandler(on_bouton))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_texte))
        app.add_error_handler(erreur_handler)
        print(f"Bot client @MILLION_WIFI_bot demarre — base {DB}", flush=True)
        app.run_polling(drop_pending_updates=True)
    finally:
        verrou.liberer(cadenas)


if __name__ == "__main__":
    main()
