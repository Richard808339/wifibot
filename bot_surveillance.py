"""Bot de surveillance — @SURVEILLANCE_WIFI_bot.

Interroge le service (monitor.py) et alerte quand un bot client passe hors ligne.
Lancement :  .venv\\Scripts\\python.exe bot_surveillance.py
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from datetime import datetime

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup as KB, Update


def B(label: str, data: str) -> InlineKeyboardButton:
    """Bouton a callback — jamais d'URL en 2e position (piege de l'API)."""
    return InlineKeyboardButton(label, callback_data=data)


from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

import config
import auth
import agents_sante
import agent_api
import core
import evts
import incidents
import mikrotik
import formulaire
import monitor
import rapport
import ui
import verrou

import journal

journal.configurer("bot_surveillance")
log = logging.getLogger("wifi.surv")

ETATS_CONNUS: dict[str, bool] = {}
DERNIER_EVT = 0
ETATS_F: dict[int, dict] = {}          # formulaire vendeur cote surveillance


async def ecran(update: Update, texte: str, clavier) -> None:
    if update.callback_query:
        await update.callback_query.edit_message_text(texte, reply_markup=clavier, parse_mode="HTML")
    else:
        await update.message.reply_text(texte, reply_markup=clavier, parse_mode="HTML")


async def publier_surv(action: str, vendeur: str = "", montant: float = 0.0, detail: str = "") -> None:
    """Ecrit l'evenement directement dans la base du service (meme machine)."""
    try:
        monitor.ajouter_evenement(config.BOT_ID, action, vendeur, montant, detail)
    except Exception as exc:
        log.debug("evenement non enregistre : %s", exc)


FORM = formulaire.Formulaire(ETATS_F, lambda: config.DB_CLIENT, publier_surv, ecran)

ANTIBRUTE = auth.AntiBruteforce()


def surv_admin(update: Update) -> bool:
    user = update.effective_user
    if config.ADMIN_IDS and user and user.id in config.ADMIN_IDS:
        return True
    if not config.AUTH_REQUISE:
        return True
    try:
        return auth.est_admin(config.DB_CLIENT, update.effective_chat.id)
    except Exception:
        return False


def preparer_reset(client: str, chat: int) -> tuple[bool, str, int | None]:
    """Prepare une reinitialisation : cree la demande, ne touche a RIEN.

    La fonction verifie seulement que le client existe et pose une ligne `approbations`
    en attente. Aucun mot de passe n'est lu, ecrit ou choisi ici : l'appel a l'API
    n'arrive qu'apres le ✅ d'un administrateur.
    """
    nom = core.normaliser(client, 24)
    if not nom or not core.client_wifi(config.DB_CLIENT, nom):
        return False, ("Client inconnu : envoie le nom exact du Wi-Fi "
                       "(ex. WIFI_ALINO_0704963142)."), None
    for a in core.approbations(config.DB_CLIENT):
        if a.get("action") == "REINITIALISER_CLIENT" and a.get("cible") == nom:
            return True, (f"⏳ Demande #{a['id']} déjà en attente : valide-la dans "
                          "⏳ Validations."), a["id"]
    ident = core.creer_approbation(
        config.DB_CLIENT, "REINITIALISER_CLIENT", nom,
        f"Réinitialisation du mot de passe de {nom} : lien à usage unique de 15 minutes. "
        f"Aucun mot de passe affiché ni choisi. Demandé par le chat {chat}.",
        f"chat:{chat}")
    return True, (f"⏳ Demande #{ident} créée. Rien n'est modifié avant ton ✅ dans "
                  "⏳ Validations : le lien s'affichera à ce moment-là."), ident


def decision_autorisee(ligne: dict | None, admin: bool) -> bool:
    """Une réinitialisation ne se valide que par un administrateur connecté."""
    if not ligne:
        return True     # ligne introuvable : decider_approbation refusera de toute facon
    return admin or (ligne.get("action") != "REINITIALISER_CLIENT")


def texte_rang(donnees: dict) -> str:
    """Classement lisible : ce que l'agent rang a recu, rien de plus."""
    clients = donnees.get("classement_clients") or []
    vendeurs = donnees.get("classement_vendeurs") or []
    lignes = ["🏆 <b>Classement par ventes</b>", ""]
    if clients:
        lignes.append("<b>Clients</b>")
        for c in clients[:10]:
            lignes.append(f"{int(c.get('rang') or 0)}. "
                          f"{html_echap(c.get('client') or c.get('client_wifi') or '')} — "
                          f"{float(c.get('vendu') or 0):,.0f} F · "
                          f"{int(c.get('tickets') or 0)} ticket(s)")
    else:
        lignes.append("Aucun client dans le périmètre du jeton.")
    if vendeurs:
        lignes += ["", "<b>Vendeurs</b>"]
        for v in vendeurs[:10]:
            lignes.append(f"{int(v.get('rang') or 0)}. {html_echap(v.get('vendeur') or '')} "
                          f"({html_echap(v.get('client_wifi') or '')}) — "
                          f"{float(v.get('vendu') or 0):,.0f} F")
    return "\n".join(lignes)


def texte_zones(donnees: dict) -> str:
    """Clients regroupes par zone, tels que l'agent zones les a recus."""
    zones = donnees.get("zones") or {}
    if not zones:
        return "🗺 Aucun client dans le périmètre du jeton."
    lignes = ["🗺 <b>Clients par zone</b>", ""]
    for zone in sorted(zones):
        clients = zones[zone] or []
        lignes.append(f"<b>{html_echap(zone)}</b> — {len(clients)} client(s)")
        for c in clients:
            lignes.append(f"    {html_echap(c.get('client') or c.get('client_wifi') or '')}"
                          f" · {int(c.get('vendeurs') or 0)} vendeur(s)"
                          f" · {html_echap(c.get('telephone') or '—')}")
    return "\n".join(lignes)


def _client():
    """Import tardif : evite que le journal du bot client prenne la main sur le notre."""
    import bot_client
    return bot_client


def pastille(online: bool) -> str:
    return "🟢" if online else "🔴"


def ip_locale() -> str:
    """IP de la machine qui heberge le service (celle a donner pour l'acces)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def clavier_bots(bots: list[dict]) -> KB:
    lignes = [[B(f"{pastille(b['online'])} {b['name']}", f"bot:{b['bot_id']}")] for b in bots]
    lignes.append([B("👤 Vendeurs", "v:menu"), B("🎟 Tickets", "t:menu")])
    lignes.append([B("🧾 Versements", "p:menu"), B("📈 Bilan", "b:menu")])
    lignes.append([B("💰 Tarifs", "c:menu"), B("➕ Nouveau vendeur", "v:new")])
    lignes.append([B("🕓 Dernières actions", "evts"), B("🔄 Rafraîchir", "refresh")])
    lignes.append([B("📡 MikroTik", "mk"), B("🩺 Service", "svc")])
    lignes.append([B("🧩 Agents", "agents"), B("📄 Rapports", "rep:demander")])
    lignes.append([B("🚨 Incidents", "inc:list"), B("⏳ Validations", "ap:list")])
    lignes.append([B("🩺 Budget", "bud:show"), B("🌐 Liens clients", "liens")])
    lignes.append([B("✅ Conformité", "sync:etat"), B("🔄 Synchroniser les clients", "sync:clients")])
    return KB(lignes)


# Libelles des evenements du bus : le bot de surveillance parle la meme langue que la base.
LIBELLES = {
    "ACCES_REFUSE": "⛔ Accès refusé",
    "ACCES_AUTORISE": "🚪 Entrée autorisée",
    "SESSION_OUVERTE": "🟢 Entrée — connexion ouverte",
    "SESSION_FERMEE": "🔴 Sortie — connexion fermée",
    "CODE_GENERE": "🎟 Codes générés",
    "CODE_VENDU": "💳 Code vendu",
    "COMPTE_ADMIN": "🔑 Compte administrateur",
    "VENDEUR_CREE": "➕ Vendeur créé",
    "VENDEUR_MODIFIE": "✏️ Vendeur modifié",
    "SUPPRESSION_DEMANDEE": "🗑 Suppression demandée",
    "LOT_ATTRIBUE": "📦 Lot attribué",
    "TICKETS_CREES": "🎟 Tickets créés",
    "VERSEMENT": "💵 Versement",
    "APPROUVE_RELANCER_AGENT": "✅ Relance validée",
    "APPROUVE_CONTACTER_VENDEUR": "✅ Message validé",
    "DEMANDE_REINIT": "🔑 Réinitialisation demandée",
    "REINIT_APPROUVEE": "✅ Lien de réinitialisation créé",
    "REINIT_REFUSEE": "✕ Réinitialisation refusée",
    "APPROUVE_REINITIALISER_CLIENT": "✅ Réinitialisation validée",
    "REFUSE_REINITIALISER_CLIENT": "✕ Réinitialisation refusée",
}


def texte_evenements() -> str:
    evts = monitor.evenements(0, 12)[::-1]
    if not evts:
        return "🕓 <b>Dernières actions</b>\n\nAucune action enregistrée pour l'instant."
    import time as _t
    lignes = ["🕓 <b>Dernières actions</b>", ""]
    for e in evts:
        heure = _t.strftime("%H:%M", _t.localtime(e["ts"]))
        montant = f" — {e['montant']:.0f} F" if e["montant"] else ""
        detail = f" ({e['detail']})" if e["detail"] else ""
        lignes.append(f"• {heure} · <b>{e['action']}</b> · {e['vendeur'] or '—'}{montant}{detail}")
    return "\n".join(lignes)


def texte_evenement(e: dict) -> str:
    import time as _t
    heure = _t.strftime("%d/%m %H:%M", _t.localtime(e["ts"]))
    montant = f" — <b>{e['montant']:.0f} F</b>" if e["montant"] else ""
    detail = f"\n{e['detail']}" if e["detail"] else ""
    action = LIBELLES.get(e["action"], e["action"])
    return f"🔔 <b>{action}</b>\n{e['vendeur'] or '—'}{montant}{detail}\n<i>{heure}</i>"


# ------------------------------------------------------------- incidents ---
EMOJI_SEV = {"haute": "🔴", "moyenne": "🟠", "basse": "🟡"}


def _duree(secondes: int) -> str:
    if secondes < 3600:
        return f"{max(1, secondes // 60)} min"
    if secondes < 172800:
        return f"{secondes // 3600} h"
    return f"{secondes // 86400} j"


def texte_incident(item: dict, etat: dict) -> str:
    """Message d'alerte d'un incident qui vient de s'ouvrir (ou de s'aggraver)."""
    entete = ("🚨 <b>Nouvel incident</b>" if etat.get("nouveau")
              else "⚠️ <b>Incident qui s'aggrave</b>")
    return (f"{entete} — {EMOJI_SEV.get(item['severite'], '•')} <b>{item['cause']}</b>\n"
            f"<b>Cible</b> : {item['cible']}\n{item['preuve']}\n"
            f"<i>occurrence {etat.get('occurrences', 1)} · /incidents pour clôturer</i>")


def texte_incidents(liste: list[dict]) -> str:
    if not liste:
        return ("🚨 <b>Incidents</b>\n\nAucun incident ouvert.\n\n"
                "La corrélation surveille : agents muets, bots hors ligne, rafales d'actions, "
                "suppressions répétées, dettes sans versement.")
    lignes = [f"🚨 <b>Incidents ouverts — {len(liste)}</b>", ""]
    for i in liste:
        lignes.append(f"{EMOJI_SEV.get(i['severite'], '•')} <b>{i['cause']}</b> — "
                      f"{html_echap(i['cible'])}")
        lignes.append(f"    {html_echap(i['preuve'])}")
        lignes.append(f"    <i>{i['occurrences']} occurrence(s) · vue il y a "
                      f"{_duree(int(i.get('age_s') or 0))}</i>")
    return "\n".join(lignes)


def html_echap(texte: str) -> str:
    """Les preuves viennent de donnees : on echappe avant parse_mode=HTML."""
    import html as _html
    return _html.escape(str(texte or ""))


def clavier_incidents(liste: list[dict]) -> KB:
    lignes = [[B(f"👉 {i['cause']}", f"inc:voir:{i['cle']}"),
               B("✅ Clôturer", f"inc:clos:{i['cle']}")] for i in liste[:6]]
    lignes.append([B("📜 Historique", "inc:hist"), B("🩺 Budget", "bud:show")])
    lignes.append([B("⬅️ Retour", "refresh")])
    return KB(lignes)


def texte_historique(liste: list[dict]) -> str:
    if not liste:
        return "📜 <b>Historique</b>\n\nAucun incident fermé pour l'instant."
    lignes = ["📜 <b>Derniers incidents fermés</b>", ""]
    for i in liste:
        quand = datetime.fromtimestamp(i["derniere_ts"] or 0).strftime("%d/%m %H:%M")
        etat = "clôturé" if i["statut"] == "clos" else "disparu"
        lignes.append(f"• {quand} · <b>{html_echap(i['cause'])}</b> — "
                      f"{html_echap(i['cible'])} ({etat}, {i['occurrences']}×)")
    return "\n".join(lignes)


def texte_conformite(tableau: dict) -> str:
    """Chaque client face au contrat commun (civilité, nom, ville, accès plateforme)."""
    lignes = [f"✅ <b>Conformité au contrat {html_echap(tableau['empreinte'])}</b>", "",
              f"{tableau['au_niveau']}/{tableau['total']} au niveau · "
              f"{tableau['en_retard']} en retard", ""]
    if not tableau["clients"]:
        lignes.append("Aucun client déclaré.")
    for client in tableau["clients"]:
        if client["statut"] == "au_niveau":
            lignes.append(f"✅ <b>{html_echap(client['nom_wifi'])}</b> — au niveau")
        else:
            motifs = ", ".join(client["motifs"])
            lignes.append(f"⚠️ <b>{html_echap(client['nom_wifi'])}</b> — {html_echap(motifs)}")
    return "\n".join(lignes)


def texte_synchro(resultat: dict) -> str:
    """Compte-rendu de la synchronisation : ce qui a bougé, ce qui reste en retard."""
    lignes = [f"🔄 <b>Synchronisation terminée</b> · contrat {html_echap(resultat['empreinte'])}",
              f"{resultat['au_niveau']}/{resultat['total']} au niveau · "
              f"{resultat['en_retard']} en retard · {resultat['corriges']} corrigé(s)", ""]
    for detail in resultat["details"]:
        nom = html_echap(detail["nom_wifi"])
        if detail["corrections"]:
            lignes.append(f"✅ {nom} : " + html_echap(", ".join(detail["corrections"])))
        elif detail["statut"] != "au_niveau":
            lignes.append(f"⚠️ {nom} : " + html_echap(", ".join(detail["motifs"])))
        else:
            lignes.append(f"• {nom} : déjà au niveau")
    return "\n".join(lignes)


def texte_budget() -> str:
    etats = monitor.budget_etat()
    lignes = ["🩺 <b>Budget d'actions</b>", "",
              "Plafonds : 3 alertes par incident et par 24 h · 20 messages par heure et par "
              "abonné · relance d'un agent : 1 par 5 min.", ""]
    if not etats:
        lignes.append("Aucune action comptabilisée pour l'instant.")
    for e in etats[:15]:
        lignes.append(f"• <code>{html_echap(e['cle'])}</code> — {e['compte']} action(s), "
                      f"dernière il y a {_duree(int(e['age_s']))}")
    return "\n".join(lignes)


# ------------------------------------------------ action proposee (incident) ---
SCRIPTS_PAR_AGENT = {"client": "bot_client.py", "surveillance": "bot_surveillance.py",
                     "portail": "portail.py"}
MESSAGE_VENDEUR = ("Bonjour, merci de vérifier votre fiche et vos derniers mouvements "
                   "(tickets, versements), puis de confirmer à la direction.")


def script_de(cle: str) -> str | None:
    """Quelle brique relancer pour cette cause ? (None si aucune relance n'a de sens)."""
    if cle.startswith(("agent_muet:", "agent_erreur:")):
        return SCRIPTS_PAR_AGENT.get(cle.split(":", 1)[1])
    if cle.startswith("bot_hors_ligne"):
        return "bot_client.py"
    return None


def propositions(i: dict) -> list[tuple[str, str, str]]:
    """[(libelle, action, valeur)] reellement applicables a cet incident."""
    cle = i["cle"]
    if cle == "panne_commune":
        return [(f"Relancer {nom}", "RELANCER_AGENT", script)
                for nom, script in SCRIPTS_PAR_AGENT.items()]
    script = script_de(cle)
    if script:
        return [(f"Relancer {script}", "RELANCER_AGENT", script)]
    if cle.startswith(("rafale:", "suppressions:", "impaye:")):
        return [("Prévenir le vendeur", "CONTACTER_VENDEUR", i["cible"])]
    return []


def texte_incident_detail(i: dict) -> str:
    return (f"{EMOJI_SEV.get(i['severite'], '•')} <b>{html_echap(i['cause'])}</b>\n\n"
            f"<b>Cible</b> : {html_echap(i['cible'])}\n"
            f"<b>Preuve</b> : {html_echap(i['preuve'])}\n\n"
            f"{i['occurrences']} occurrence(s) · vue il y a {_duree(int(i.get('age_s') or 0))}\n"
            f"Première vue : "
            f"{datetime.fromtimestamp(i['premiere_ts'] or 0).strftime('%d/%m %H:%M')}\n"
            f"<code>{html_echap(i['cle'])}</code>")


def clavier_incident_detail(i: dict) -> KB:
    lignes = [[B("🔧 Proposer une action", f"inc:act:{i['cle']}")]] if propositions(i) else []
    lignes.append([B("✅ Clôturer", f"inc:clos:{i['cle']}"), B("⬅️ Incidents", "inc:list")])
    return KB(lignes)


def texte_propositions(i: dict) -> str:
    lignes = [f"🔧 <b>Action pour : {html_echap(i['cause'])}</b>",
              f"Cible : {html_echap(i['cible'])}", "",
              "Ton choix crée une <b>demande en attente</b> : rien ne s'exécute avant ton ✅ "
              "dans ⏳ Validations.", ""]
    for libelle, action, valeur in propositions(i):
        lignes.append(f"• {libelle} — <code>{action}</code> {html_echap(valeur)}")
    return "\n".join(lignes)


def clavier_propositions(i: dict) -> KB:
    lignes = [[B(libelle, f"inc:faire:{action}:{valeur[:40]}")]
              for libelle, action, valeur in propositions(i)]
    lignes.append([B("⬅️ Incident", f"inc:voir:{i['cle']}")])
    return KB(lignes)


def texte_bots(bots: list[dict]) -> str:
    if not bots:
        return ("📡 <b>Surveillance</b>\n\nAucun bot client enregistré pour l'instant.\n"
                "Démarre un bot client : il s'annonce tout seul.")
    lignes = [f"📡 <b>Surveillance</b> — {sum(b['online'] for b in bots)}/{len(bots)} en ligne", ""]
    for b in bots:
        age = f"{b['age_s']} s" if b["age_s"] is not None else "jamais"
        lignes.append(f"{pastille(b['online'])} <b>{b['name']}</b> — dernier contact : {age}")
        lignes.append(f"    vendeurs {b['vendeurs']} · tickets {b['tickets']} · dette {b['dette']:.0f} F")
    return "\n".join(lignes)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    monitor.abonner(update.effective_chat.id)
    if not surv_admin(update):
        ETATS_F[update.effective_chat.id] = {"action": "login", "data": {}}
        return await ecran(update, ui.texte_login(), ui.menu_principal(config.BOT_LABEL, False))
    bots = monitor.bots()
    await update.message.reply_text(texte_bots(bots), reply_markup=clavier_bots(bots), parse_mode="HTML")


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/admin <mot de passe> : definit le compte admin du client. /admin off : le retire."""
    if not surv_admin(update):
        return await update.message.reply_text("⛔ Accès réservé à l'administrateur connecté.")
    args = list(context.args or [])
    if not args:
        compte = core.compte_admin(config.DB_CLIENT, config.BOT_LABEL) or {}
        etat = (f"compte « {compte['login']} » défini le {compte['maj_le']}" if compte
                else "aucun compte en base : le mot de passe du .env fait foi")
        return await update.message.reply_text(
            f"🔑 Compte admin de {config.BOT_LABEL}\n{etat}\n\n"
            "/admin <mot de passe>  (8 caractères minimum)\n"
            "/admin off  (retirer : retour au .env)")
    if args[0].lower() in ("off", "retirer", "effacer"):
        fait = core.effacer_compte_admin(config.DB_CLIENT, config.BOT_LABEL)
        monitor.ajouter_evenement(config.BOT_ID, "COMPTE_ADMIN", config.BOT_LABEL, 0, "retire")
        return await update.message.reply_text(
            "✅ Compte retiré : l'accès repasse au mot de passe du .env." if fait
            else "Aucun compte à retirer.")
    mot_de_passe = " ".join(args)
    ok, msg = core.definir_compte_admin(config.DB_CLIENT, config.BOT_LABEL, "admin",
                                        mot_de_passe, getattr(update.effective_user, "id", 0) or 0)
    try:                                    # le mot de passe ne reste pas dans l'historique
        await update.message.delete()
    except Exception:
        pass
    if ok:
        monitor.ajouter_evenement(config.BOT_ID, "COMPTE_ADMIN", config.BOT_LABEL, 0, "defini")
        for chat_id in monitor.subscribers():
            try:
                await context.bot.send_message(
                    chat_id, f"🔑 Compte admin de {config.BOT_LABEL} défini depuis la "
                             "surveillance : le mot de passe du .env n'est plus accepté.")
            except Exception:
                pass
    await update.message.reply_text(("✅ " if ok else "⚠️ ") + msg)


async def cmd_cle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/cle <clé> : ouvre le verrou du routeur 30 minutes. /cle off : le referme.

    Sans cette clé, la plateforme ne se connecte pas au routeur : l'agent MikroTik
    reste inactif et le portail affiche VERROUILLE. Le message qui porte la clé est
    supprimé du chat pour ne pas la laisser dans l'historique.
    """
    if not surv_admin(update):
        return await update.message.reply_text("⛔ Accès réservé à l'administrateur connecté.")
    args = list(context.args or [])
    verrou = await asyncio.to_thread(core.verrou_routeur, config.DB_CLIENT)
    if not args:
        etat = (f"ouvert encore {verrou['restant_s'] // 60} min" if verrou["ouvert"]
                else "fermé")
        return await update.message.reply_text(
            f"🔒 Verrou du routeur : {etat}\n"
            f"Clé configurée : {'oui' if verrou['configure'] else 'non'}\n\n"
            "/cle <clé>  (ouvre 30 minutes)\n"
            "/cle off  (referme tout de suite)")
    if args[0].lower() in ("off", "fermer", "verrouiller"):
        await asyncio.to_thread(core.fermer_routeur, config.DB_CLIENT,
                                str(getattr(update.effective_user, "id", "")))
        await publier_surv("VERROU_ROUTEUR", config.BOT_LABEL, 0, "fermé par l'admin")
        return await update.message.reply_text("🔒 Routeur reverrouillé : plus aucune connexion "
                                               "jusqu'à la prochaine clé.")
    cle = " ".join(args)
    ok, msg = await asyncio.to_thread(core.ouvrir_routeur, config.DB_CLIENT, cle,
                                      str(getattr(update.effective_user, "id", "")))
    try:                                    # la clé ne doit pas rester dans l'historique
        await update.message.delete()
    except Exception:
        pass
    await publier_surv("VERROU_ROUTEUR", config.BOT_LABEL, 0,
                       "ouvert 30 min" if ok else "clé refusée")
    await update.message.reply_text(("✅ " if ok else "⛔ ") + msg)


async def cmd_bots(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    monitor.abonner(update.effective_chat.id)
    bots = monitor.bots()
    await update.message.reply_text(texte_bots(bots), reply_markup=clavier_bots(bots), parse_mode="HTML")


async def cmd_rang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/rang : classement clients/vendeurs, lu par l'API avec le jeton d'agent."""
    if not surv_admin(update):
        return await update.message.reply_text("⛔ Accès réservé à l'administrateur connecté.")
    try:
        donnees = await asyncio.to_thread(agent_api.rang)
    except agent_api.ErreurAgent as exc:
        return await update.message.reply_text(f"⚠️ {exc}")
    await update.message.reply_text(texte_rang(donnees), parse_mode="HTML",
                                    reply_markup=KB([[B("🔄 Rafraîchir", "ag:rang")]]))


async def cmd_zones(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/zones : clients regroupes par zone, lus par l'API avec le jeton d'agent."""
    if not surv_admin(update):
        return await update.message.reply_text("⛔ Accès réservé à l'administrateur connecté.")
    try:
        donnees = await asyncio.to_thread(agent_api.zones)
    except agent_api.ErreurAgent as exc:
        return await update.message.reply_text(f"⚠️ {exc}")
    await update.message.reply_text(texte_zones(donnees), parse_mode="HTML",
                                    reply_markup=KB([[B("🔄 Rafraîchir", "ag:zones")]]))


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/reset <client> : CREE une demande. Le lien n'existe qu'apres un ✅ humain."""
    if not surv_admin(update):
        return await update.message.reply_text("⛔ Accès réservé à l'administrateur connecté.")
    args = list(context.args or [])
    if not args:
        return await update.message.reply_text(
            "🔑 <b>Réinitialiser un client</b>\n\n"
            "/reset &lt;NOM_DU_WIFI&gt;\n\n"
            "La demande part en validation : le lien (15 minutes, usage unique) n'est créé "
            "qu'après ton ✅. Aucun mot de passe n'est affiché ni choisi par le bot.",
            parse_mode="HTML")
    ok, message, ident = await asyncio.to_thread(preparer_reset, " ".join(args),
                                                 update.effective_chat.id)
    clavier = KB([[B("⏳ Validations", "ap:list")]]) if ok else None
    await update.message.reply_text(("✅ " if ok else "⚠️ ") + message,
                                    reply_markup=clavier, parse_mode="HTML")


async def on_bouton(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    log.info("surveillance clic %s", data)
    adm = surv_admin(update)
    if data == "auth:login":
        ETATS_F[update.effective_chat.id] = {"action": "login", "data": {}}
        return await ecran(update, ui.texte_login(), ui.kb_login())
    if not adm and (data in ("v:new", "v:list") or data.startswith("f:")
                    or data.startswith("v:card:")):
        return await ecran(update, "🔐 La liste et les fiches vendeurs sont réservées à "
                                   "l'administrateur.", ui.menu_principal(config.BOT_LABEL, False))
    bots = monitor.bots()

    if data.startswith("inc:voir:"):
        i = monitor.incident(data[len("inc:voir:"):])
        if not i:
            return await ecran(update, "Incident introuvable (peut-être déjà fermé).",
                               KB([[B("⬅️ Incidents", "inc:list")]]))
        return await ecran(update, texte_incident_detail(i), clavier_incident_detail(i))
    if data.startswith("inc:act:"):
        i = monitor.incident(data[len("inc:act:"):])
        if not i or not propositions(i):
            return await ecran(update, "Aucune action proposable pour cet incident.",
                               KB([[B("⬅️ Incidents", "inc:list")]]))
        return await ecran(update, texte_propositions(i), clavier_propositions(i))
    if data.startswith("inc:faire:"):
        _, _, reste = data.split(":", 2)
        action, valeur = reste.split(":", 1)
        if action == "RELANCER_AGENT":
            ident = core.creer_approbation(config.DB_CLIENT, "RELANCER_AGENT", valeur,
                                           f"Relance de {valeur} proposée depuis un incident",
                                           valeur)
            quoi = f"Relancer <b>{html_echap(valeur)}</b>"
        elif action == "CONTACTER_VENDEUR":
            ident = core.creer_approbation(config.DB_CLIENT, "CONTACTER_VENDEUR", valeur,
                                           "Message de vérification au vendeur", MESSAGE_VENDEUR)
            quoi = f"Écrire à <b>{html_echap(valeur)}</b>"
        else:
            return await ecran(update, "Action inconnue.",
                               KB([[B("⬅️ Incidents", "inc:list")]]))
        return await ecran(update,
                           f"⏳ <b>Demande #{ident}</b> créée : {quoi}.\n\n"
                           "Rien n'est fait avant ton ✅ dans ⏳ Validations.",
                           KB([[B("⏳ Validations", "ap:list"), B("🚨 Incidents", "inc:list")]]))
    if data == "inc:list":
        liste = monitor.incidents("ouvert", 12)
        return await ecran(update, texte_incidents(liste), clavier_incidents(liste))
    if data == "inc:hist":
        return await ecran(update, texte_historique(monitor.incidents_historique(10)),
                           KB([[B("⬅️ Incidents", "inc:list")]]))
    if data.startswith("inc:clos:"):
        cle = data[len("inc:clos:"):]
        fait = monitor.incident_cloturer(cle, str(update.effective_chat.id))
        liste = monitor.incidents("ouvert", 12)
        preface = ("✅ Incident clôturé : silence 24 h sur cette cause.\n\n" if fait
                   else "⚠️ Incident déjà fermé.\n\n")
        return await ecran(update, preface + texte_incidents(liste), clavier_incidents(liste))
    if data == "bud:show":
        return await ecran(update, texte_budget(), KB([[B("⬅️ Retour", "refresh")]]))

    if data in ("refresh",):
        return await q.edit_message_text(texte_bots(bots), reply_markup=clavier_bots(bots), parse_mode="HTML")

    if data == "v:new":
        return await FORM.ouvrir(update)
    if data.startswith("f:"):
        return await FORM.route(update, data)
    if data == "v:list":
        noms = [v["nom"] for v in core.lister_vendeurs(config.DB_CLIENT)]
        if not noms:
            return await ecran(update, "Aucun vendeur en base.",
                               KB([[B("➕ Nouveau vendeur", "v:new")], [B("⬅️ Retour", "refresh")]]))
        return await ecran(update, "👥 Choisis un vendeur :", ui.liste_vendeurs(noms))
    if data.startswith("v:card:"):
        nom = data.split(":", 2)[2]
        fiche = core.fiche_vendeur(config.DB_CLIENT, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"])
        ventes = core.ventes_periodes(config.DB_CLIENT, nom)
        pertes = core.pertes_periodes(config.DB_CLIENT, nom)
        entree = next((b for b in bots if b["bot_id"] == config.BOT_ID), None)
        texte = ui.fiche_surveillance(
            fiche, etiquette, ventes, pertes,
            bot_nom=config.CLIENT_BOT_USERNAME,
            en_ligne=bool(entree and entree["online"]),
            ip=ip_locale(),
            horodatage=datetime.now().strftime("%d/%m/%Y %H:%M"),
            suivi=core.suivi_vendeur(config.DB_CLIENT, nom, "mois"))
        tickets = core.derniers_tickets(config.DB_CLIENT, nom)
        if tickets:
            texte += "\n\n🎟 <b>Tickets émis (date et heure)</b>"
            for t in tickets:
                texte += (f"\n• <code>{t['code']}</code> — {t['coupure']} F ({t['duree']})"
                          f" — {t['heure']}")
        base = ui.fiche_vendeur(nom, True)
        lignes = [list(r) for r in base.inline_keyboard] + [[B("🔗 Rattacher un chat", f"cli:lier:{nom}")]]
        return await ecran(update, texte, KB(lignes))
    if data.startswith("v:ident:"):
        nom = data.split(":", 2)[2]
        fiche = core.fiche_vendeur(config.DB_CLIENT, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"],
                                 fiche["nom"], fiche["prenom"])
        web = f"{config.PORTAL_URL}/client/{fiche['code_acces']}"
        core.demander_envoi(config.DB_CLIENT, nom)
        chats = core.chats_du_vendeur(config.DB_CLIENT, nom)
        # ce bot ne peut pas ecrire au vendeur : c'est le bot client qui livre
        etat = ("⏳ En file d'envoi : le bot client transmet au vendeur au prochain tour (60 s max)."
                if chats else "⏳ Aucun chat rattaché : le message partira dès que le vendeur "
                              "ouvrira son lien.")
        return await ecran(update, ui.texte_identifiants(
            fiche, etiquette, web,
            f"https://t.me/{config.CLIENT_BOT_USERNAME}?start={fiche['code_acces']}") + "\n\n" + etat,
                           ui.fiche_vendeur(nom, True))

    if data.startswith("cli:lier:"):
        nom = data.split(":", 2)[2]
        ETATS_F[update.effective_chat.id] = {"action": "lier", "data": {"vendeur": nom}}
        return await ecran(update, f"🔗 Envoie l'<b>identifiant Telegram</b> (chiffres) du client à "
                                   f"rattacher à <b>{nom}</b>.\n\n"
                                   "Le client le trouve avec /monid dans ce bot.", None)

    if data == "evts":
        return await q.edit_message_text(texte_evenements(),
                                         reply_markup=KB([[B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data == "svc":
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(config.MONITOR_URL + "/health")
                etat = f"✅ service joignable (HTTP {r.status_code})" if r.status_code == 200 else f"⚠️ HTTP {r.status_code}"
        except Exception as exc:
            etat = f"❌ service injoignable : {type(exc).__name__}"
        return await q.edit_message_text(f"🩺 <b>Service de surveillance</b>\n\n{config.MONITOR_URL}\n{etat}",
                                         reply_markup=KB([[B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data.startswith("bot:"):
        bot_id = data.split(":", 1)[1]
        b = next((x for x in bots if x["bot_id"] == bot_id), None)
        if not b:
            return await q.edit_message_text("Bot inconnu.", reply_markup=KB([[B("⬅️ Retour", "refresh")]]))
        age = f"{b['age_s']} s" if b["age_s"] is not None else "jamais"
        texte = (f"{pastille(b['online'])} <b>{b['name']}</b>\n\n"
                 f"Identifiant : <code>{b['bot_id']}</code>\n"
                 f"État : {'en ligne' if b['online'] else 'hors ligne'}\n"
                 f"Dernier contact : {age}\n"
                 f"Vendeurs : {b['vendeurs']}\nTickets créés : {b['tickets']}\n"
                 f"Dette en cours : {b['dette']:.0f} F\nEncaissé : {b['encaisse']:.0f} F")
        return await q.edit_message_text(texte, reply_markup=KB([[B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data == "liens":
        liste = core.services(config.DB_CLIENT)
        if not liste:
            texte = "🌐 <b>Liens clients</b>\n\nAucun service : crée d'abord un vendeur avec son Wi-Fi et sa zone."
        else:
            texte = "🌐 <b>Liens clients par zone</b>\n\n"
            for s in liste:
                lien = f"{config.PORTAL_URL}/s/{s['code']}"
                texte += (f"<b>{s['wifi']} · {s['zone'] or '—'}</b>\n"
                          f"   {len(s['vendeurs'])} vendeur(s) · "
                          f"{s['ventes']['mois']['tickets']} ticket(s) / 30 j\n"
                          f"   <code>{lien}</code>\n\n")
            texte += ("Chaque lien ouvre la plateforme du client : ventes de ses vendeurs, "
                      "montants, impression et PDF. Lecture seule.")
        return await q.edit_message_text(texte,
                                         reply_markup=KB([[B("⬅️ Retour", "refresh")]]),
                                         parse_mode="HTML")

    if data == "agents":
        return await q.edit_message_text(
            ui.texte_agents(agents_sante.etats(), core.zones(config.DB_CLIENT)),
            reply_markup=KB([[B("🔄 Rafraîchir", "agents"), B("🚨 Incidents", "inc:list")]]),
            parse_mode="HTML")

    if data == "rep:demander":
        ok, message, _ = rapport.demander(config.DB_CLIENT, update.effective_chat.id,
                                          "le bot de surveillance", surv_admin(update))
        return await q.edit_message_text(("✅ " if ok else "⚠️ ") + message,
                                         reply_markup=clavier_bots(monitor.bots()),
                                         parse_mode="HTML")

    if data in ("ag:rang", "ag:zones"):
        if not adm:
            return await q.edit_message_text(
                "⛔ Accès réservé à l'administrateur connecté.",
                reply_markup=KB([[B("⬅️ Retour", "refresh")]]))
        try:
            donnees = await asyncio.to_thread(
                agent_api.rang if data == "ag:rang" else agent_api.zones)
        except agent_api.ErreurAgent as exc:
            return await q.edit_message_text(f"⚠️ {exc}",
                                             reply_markup=KB([[B("⬅️ Retour", "refresh")]]))
        texte = texte_rang(donnees) if data == "ag:rang" else texte_zones(donnees)
        return await q.edit_message_text(texte, parse_mode="HTML",
                                         reply_markup=KB([[B("⬅️ Retour", "refresh")]]))

    if data == "reset:demander":
        if not adm:
            return await q.edit_message_text(
                "⛔ Accès réservé à l'administrateur connecté.",
                reply_markup=KB([[B("⬅️ Retour", "refresh")]]))
        ETATS_F[update.effective_chat.id] = {"action": "reset_client", "data": {}}
        return await q.edit_message_text(
            "🔑 Envoie le nom exact du Wi-Fi du client (ex. WIFI_ALINO_0704963142).\n\n"
            "Rien ne sera modifié avant ton ✅ dans ⏳ Validations.",
            reply_markup=KB([[B("⬅️ Annuler", "refresh")]]))

    if data == "ap:list":
        liste = core.approbations(config.DB_CLIENT)
        return await q.edit_message_text(ui.texte_approbations(liste),
                                         reply_markup=ui.kb_approbations(liste), parse_mode="HTML")

    if data.startswith("ap:ok:") or data.startswith("ap:no:"):
        _, decision, identifiant = data.split(":", 2)
        valider = decision == "ok"
        chat = update.effective_chat.id
        # QUI decide : une reinitialisation exige un administrateur connecte, meme si le
        # bouton est visible dans un chat abonne.
        demandee = await asyncio.to_thread(core.approbation, config.DB_CLIENT, int(identifiant))
        if not decision_autorisee(demandee, adm):
            return await q.edit_message_text(
                "⛔ Une réinitialisation ne se valide que par un administrateur connecté.",
                reply_markup=KB([[B("⏳ Validations", "ap:list")]]))
        ok, message, ligne = core.decider_approbation(config.DB_CLIENT, int(identifiant), valider, chat)
        suite = ""
        if ok and valider and ligne:
            if ligne.get("action") == "RAPPORT_AGENTS":
                # Le tableau est construit ICI, apres le ✅ : jamais au clic.
                donnees = rapport.construire(config.DB_CLIENT, monitor)
                cible = int(ligne.get("cible") or chat)
                try:
                    await context.bot.send_message(cible, donnees["texte"], parse_mode="HTML")
                    rapport.livre(config.DB_CLIENT, ligne["id"])
                    applique, detail = True, f"Rapport envoyé à {cible}."
                except Exception as exc:
                    applique, detail = False, f"Envoi impossible : {type(exc).__name__}"
            elif ligne.get("action") == "SYNCHRO_CLIENTS":
                # Le contrat est applique ICI, apres le ✅ : jamais au clic du bouton.
                resultat = core.synchroniser_clients(config.DB_CLIENT)
                applique = True
                detail = (f"Contrat {resultat['empreinte']} : {resultat['au_niveau']}/"
                          f"{resultat['total']} au niveau, {resultat['corriges']} corrigé(s).")
                cible = int(ligne.get("cible") or chat)
                try:
                    await context.bot.send_message(cible, texte_synchro(resultat),
                                                   parse_mode="HTML")
                except Exception as exc:
                    detail += f" Compte-rendu non transmis ({type(exc).__name__})."
            elif ligne.get("action") == "CONTACTER_VENDEUR":
                chats = core.chats_du_vendeur(config.DB_CLIENT, ligne.get("cible") or "")
                texte_vendeur = (ligne.get("payload") or "").strip()
                envoyes = 0
                for c in chats:
                    try:
                        await context.bot.send_message(c, f"📩 {texte_vendeur}")
                        envoyes += 1
                    except Exception:
                        pass
                applique = envoyes > 0
                detail = (f"Message transmis à {envoyes} chat(s)." if applique else
                          "Aucun chat rattaché à ce vendeur : message non transmis.")
            elif ligne.get("action") == "REINITIALISER_CLIENT":
                # L'appel d'API n'arrive qu'ICI, apres le ✅ : le lien est cree maintenant,
                # jamais au clic du bouton de demande.
                applique, detail = await asyncio.to_thread(
                    agent_api.appliquer_reinitialisation, ligne)
            else:
                applique, detail = core.appliquer_approbation(config.DB_CLIENT, ligne)
            suite = f"\n{'✅' if applique else '⚠️'} {detail}"
            if ligne.get("action") == "REINITIALISER_CLIENT" and applique:
                # message separe : le lien reste copiable meme quand la liste se rafraichit
                try:
                    await context.bot.send_message(chat, f"🔑 {detail}")
                except Exception:
                    pass
            if applique:
                monitor.ajouter_evenement(config.BOT_ID, f"APPROUVE_{ligne['action']}",
                                          ligne.get("cible") or "", 0, f"par {chat}")
        elif ok:
            monitor.ajouter_evenement(config.BOT_ID, f"REFUSE_{ligne['action'] if ligne else ''}",
                                      (ligne or {}).get("cible") or "", 0, f"par {chat}")
        liste = core.approbations(config.DB_CLIENT)
        return await q.edit_message_text(f"{'✅' if ok else '⚠️'} {message}{suite}\n\n" +
                                         ui.texte_approbations(liste),
                                         reply_markup=ui.kb_approbations(liste), parse_mode="HTML")

    if data == "sync:etat":
        tableau = core.tableau_conformite(config.DB_CLIENT)
        return await q.edit_message_text(
            texte_conformite(tableau),
            reply_markup=KB([[B("🔄 Synchroniser les clients", "sync:clients")],
                             [B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data == "sync:clients":
        # Un clic = une demande ; RIEN n'est applique avant le ✅ dans ⏳ Validations.
        deja = [a for a in core.approbations(config.DB_CLIENT)
                if a.get("action") == "SYNCHRO_CLIENTS"]
        if deja:
            return await q.edit_message_text(
                f"⏳ Demande #{deja[0]['id']} déjà en attente : valide-la dans ⏳ Validations.",
                reply_markup=KB([[B("⏳ Validations", "ap:list")],
                                 [B("⬅️ Retour", "refresh")]]))
        ident = core.creer_approbation(config.DB_CLIENT, "SYNCHRO_CLIENTS",
                                       str(update.effective_chat.id),
                                       "Synchronisation de tous les clients au contrat")
        return await q.edit_message_text(
            f"⏳ Demande #{ident} créée.\nRien n'est appliqué avant ton ✅ dans ⏳ Validations.",
            reply_markup=KB([[B("⏳ Validations", "ap:list")],
                             [B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data == "mk":
        hote = config.MIKROTIK_HOST
        if not hote:
            etat = {"joignable": False, "erreur": "MIKROTIK_HOST n'est pas defini dans .env"}
        else:
            etat = await asyncio.to_thread(mikrotik.etat, hote, config.MIKROTIK_USER,
                                           config.MIKROTIK_PASS, config.MIKROTIK_PORT,
                                           6.0, config.MIKROTIK_TLS)
        ventes = core.total_jour(config.DB_CLIENT)
        return await q.edit_message_text(
            ui.texte_mikrotik(etat, ventes, hote),
            reply_markup=KB([[B("🔄 Re-tester", "mk"), B("⬅️ Retour", "refresh")]]), parse_mode="HTML")

    if data.startswith("cli:lien:"):
        nom = data.split(":", 2)[2]
        fiche = core.fiche_vendeur(config.DB_CLIENT, nom)
        etiquette = core.libelle(fiche.get("wifi") or config.BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"])
        code = core.code_acces(config.DB_CLIENT, nom)
        lien = f"https://t.me/{config.CLIENT_BOT_USERNAME}?start={code}"
        web = f"{config.PORTAL_URL}/client/{code}"
        return await q.edit_message_text(ui.texte_lien(etiquette, lien, code, web),
                                         reply_markup=KB([[B("⬅️ Retour", "refresh")]]),
                                         parse_mode="HTML")

    # Tout le metier (vendeurs, tickets, versements, bilan, tarifs) vient du bot client :
    # une seule console, les memes ecrans, la meme base.
    if data == "menu" or data.split(":")[0] in ("v", "t", "p", "b", "c", "s"):
        return await _client().on_bouton(update, context)


async def on_texte(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mot de passe admin, puis formulaire vendeur : sinon le message est ignore."""
    texte = update.message.text or ""
    log.info("surveillance saisie : %r", texte[:40])
    etat = ETATS_F.get(update.effective_chat.id)
    if not etat:
        return
    if etat.get("action") == "login":
        chat = update.effective_chat.id
        if not ANTIBRUTE.autorise(chat):
            ETATS_F.pop(chat, None)
            return await ecran(update, "⛔ Trop d'essais. Réessaie dans 5 minutes.",
                               ui.menu_principal(config.BOT_LABEL, False))
        if (core.verifier_mot_de_passe_admin(config.DB_CLIENT, config.BOT_LABEL, texte)
                or (not core.compte_admin(config.DB_CLIENT,
                                          core.cle_compte_admin(config.DB_CLIENT, config.BOT_LABEL))
                    and auth.verifier(texte, config.ADMIN_PASSWORD_HASH))):
            ANTIBRUTE.reussite(chat)
            auth.promouvoir(config.DB_CLIENT, chat)
            ETATS_F.pop(chat, None)
            try:
                await update.message.delete()
            except Exception:
                pass
            bots = monitor.bots()
            return await ecran(update, "✅ <b>Connecté en administrateur.</b>\n\n" + texte_bots(bots),
                               clavier_bots(bots))
        restants = ANTIBRUTE.echec(chat)
        try:
            await update.message.delete()
        except Exception:
            pass
        return await ecran(update, f"⛔ Mot de passe incorrect. {restants} essai(s) restant(s).",
                           ui.kb_login())
    if etat.get("action") == "lier":
        chat = update.effective_chat.id
        vendeur = etat["data"]["vendeur"]
        ETATS_F.pop(chat, None)
        chiffres = "".join(c for c in texte if c.isdigit())
        if not chiffres:
            return await ecran(update, "⚠️ Identifiant invalide : envoie uniquement des chiffres.",
                               ui.menu_principal(config.BOT_LABEL, True))
        ok, msg = core.lier_client(config.DB_CLIENT, int(chiffres), vendeur)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + msg,
                           ui.menu_principal(config.BOT_LABEL, True))
    if etat.get("action") == "reset_client":
        chat = update.effective_chat.id
        ETATS_F.pop(chat, None)
        # defense en profondeur : l'etat n'est pose que par un bouton admin, mais un
        # droits retire en cours de saisie ne doit pas laisser passer la demande.
        if not surv_admin(update):
            return await ecran(update, "⛔ Accès réservé à l'administrateur connecté.",
                               ui.menu_principal(config.BOT_LABEL, False))
        ok, message, ident = await asyncio.to_thread(preparer_reset, texte, chat)
        return await ecran(update, ("✅ " if ok else "⚠️ ") + message,
                           KB([[B("⏳ Validations", "ap:list")], [B("⬅️ Menu", "refresh")]]))
    if etat.get("action") == "form":
        return await FORM.saisie(update, texte)
    # saisie attendue par un ecran delegue (quantite, montant, tarif, formulaire...)
    if _client().ETATS.get(update.effective_chat.id):
        return await _client().on_texte(update, context)


ETAT_ROUTEUR: dict = {"vu": None, "dernier_test": 0.0}


async def surveiller_routeur(app: Application) -> None:
    """Teste le (ou les) routeur(s) toutes les 5 min et previent au changement d'etat.

    Un routeur par zone quand la table `routeurs` en declare (le mot de passe reste global) ;
    sinon l'hote MIKROTIK_HOST sert de routeur unique, comme avant. Chaque test ecrit le
    battement de SA zone : un routeur muet a Soubre ne rend pas Yopougon « hors-ligne ».
    """
    cibles = await asyncio.to_thread(core.routeurs, config.DB_CLIENT)
    if not cibles:
        if not config.MIKROTIK_HOST:
            await asyncio.to_thread(agents_sante.battre, "mikrotik", "Agent MikroTik", "inactif",
                                    "aucun routeur déclaré")
            return
        cibles = [{"zone": config.BOT_LABEL, "hote": config.MIKROTIK_HOST,
                   "port": config.MIKROTIK_PORT, "utilisateur": config.MIKROTIK_USER}]
    verrou = await asyncio.to_thread(core.verrou_routeur, config.DB_CLIENT)
    if verrou["verrouille"]:
        # Aucune connexion au routeur sans la cle : ce n'est pas une panne, c'est le verrou.
        await asyncio.to_thread(agents_sante.battre, "mikrotik", "Agent MikroTik", "inactif",
                                "verrouillé : clé du routeur requise (/cle)")
        return
    if time.time() - ETAT_ROUTEUR["dernier_test"] < 300:
        return
    ETAT_ROUTEUR["dernier_test"] = time.time()

    resultats: dict[str, dict] = {}
    for cible in cibles:
        zone = cible.get("zone") or config.BOT_LABEL
        hote = (cible.get("hote") or "").strip()
        if not hote:
            resultats[zone] = {"joignable": False, "erreur": "aucun hôte déclaré"}
            await asyncio.to_thread(core.battement_routeur, config.DB_CLIENT, zone, False,
                                    "aucun hôte déclaré")
            continue
        try:
            e = await asyncio.to_thread(mikrotik.etat, hote,
                                        cible.get("utilisateur") or config.MIKROTIK_USER,
                                        config.MIKROTIK_PASS,
                                        int(cible.get("port") or config.MIKROTIK_PORT),
                                        6.0, config.MIKROTIK_TLS)
        except Exception as exc:
            e = {"joignable": False, "erreur": str(exc)}
        resultats[zone] = e
        await asyncio.to_thread(core.battement_routeur, config.DB_CLIENT, zone,
                                bool(e.get("joignable")),
                                (f"{e.get('actifs', 0)} connecté(s)" if e.get("joignable")
                                 else str(e.get("erreur") or "")[:100]),
                                e.get("actifs", 0) or 0)

    actives = [zone for zone, e in resultats.items() if e.get("joignable")]
    await asyncio.to_thread(agents_sante.battre, "mikrotik", "Agent MikroTik",
                            "actif" if actives else "erreur",
                            f"{len(actives)}/{len(resultats)} routeur(s) joignable(s)")
    premier = next((e for e in resultats.values() if e.get("joignable")), None)
    if premier:
        try:
            entrees, sorties = await asyncio.to_thread(
                core.synchroniser_sessions_detail, config.DB_CLIENT, premier.get("seances", []))
            for s in entrees:
                await asyncio.to_thread(
                    evts.publier, "SESSION_OUVERTE", s["vendeur"], 0,
                    f"code={s['code']} | ip={s['ip']}", config.BOT_ID)
            for s in sorties:
                await asyncio.to_thread(
                    evts.publier, "SESSION_FERMEE", s["vendeur"], 0,
                    f"code={s['code']} | ip={s['ip']} | entrée {s['debut_txt']}", config.BOT_ID)
            if entrees or sorties:
                log.info("sessions : %s ouverte(s), %s fermee(s)", len(entrees), len(sorties))
        except Exception as exc:
            log.debug("synchronisation des sessions impossible : %s", exc)
    joignable = bool(actives)
    if joignable == ETAT_ROUTEUR["vu"]:
        return
    ETAT_ROUTEUR["vu"] = joignable
    if joignable:
        texte = (f"✅ <b>Routeur(s) de nouveau joignable(s)</b>\n"
                 f"{len(actives)}/{len(resultats)} — "
                 + ", ".join(f"{z} ({resultats[z].get('actifs', 0)} connecté(s))"
                             for z in actives))
    else:
        texte = ("🔴 <b>Aucun routeur joignable</b>\n" + ", ".join(
            f"{z} : <code>{str(e.get('erreur') or 'inconnu')[:60]}</code>"
            for z, e in resultats.items()))
    for chat_id in monitor.subscribers():
        try:
            await app.bot.send_message(chat_id, texte, parse_mode="HTML")
        except Exception:
            pass


async def prevenir_approbations(app: Application) -> None:
    """Pousse chaque nouvelle demande en attente avec ses deux boutons."""
    for a in core.approbations(config.DB_CLIENT, notifiees=False):
        texte = (f"⏳ <b>Validation requise #{a['id']}</b>\n\n"
                 f"<b>Action :</b> {a['action']}\n<b>Cible :</b> {a['cible']}\n"
                 + (f"{a['detail']}\n" if a.get("detail") else "")
                 + "\nRien n'est appliqué sans ton accord.")
        clavier = KB([[B("✅ Valider", f"ap:ok:{a['id']}"), B("❌ Refuser", f"ap:no:{a['id']}")]])
        envoye = False
        for chat_id in monitor.subscribers():
            try:
                await app.bot.send_message(chat_id, texte, reply_markup=clavier, parse_mode="HTML")
                envoye = True
            except Exception:
                pass
        if envoye:
            core.marquer_notifiee(config.DB_CLIENT, a["id"])


async def veiller_incidents(app: Application) -> None:
    """Correle les signaux, memorise les incidents, n'alerte qu'une fois par cause.

    C'est le coeur du dispositif : au lieu de pousser chaque evenement, on regroupe
    par cause + cible, on garde l'incident en base (memoire) et on plafonne les
    messages par incident et par abonne (budget).
    """
    try:
        evenements = monitor.derniers_evenements(500)
        agents = monitor.agents()
        bots = monitor.bots()
        fiches = [{"nom": f["nom"], "dette": f["dette"]}
                  for f in core.fiches_tous(config.DB_CLIENT)]
        trouves = incidents.correler(evenements, agents, bots, fiches)
        cles = []
        for item in trouves:
            etat = monitor.incident_upsert(**item)
            cles.append(item["cle"])
            if etat["statut"] != "ouvert":
                continue                 # clôture manuelle : silence 24 h
            if not (etat["nouveau"] or etat["escalade"]):
                continue                 # déjà signalé : la mémoire évite le doublon
            if not monitor.budget_autoriser(f"alerte:{item['cle']}", 3, 86400):
                log.info("budget d'alerte épuisé pour %s", item["cle"])
                continue
            texte = texte_incident(item, etat)
            for chat_id in monitor.subscribers():
                if not monitor.budget_autoriser(f"chat:{chat_id}", 20, 3600):
                    log.info("budget de messages atteint pour %s", chat_id)
                    continue
                try:
                    await app.bot.send_message(chat_id, texte, parse_mode="HTML")
                except Exception:
                    pass
        fermes = monitor.incidents_fermer_absents(cles, delai=180)
        if fermes:
            log.info("%s incident(s) fermé(s) faute de signal", fermes)
    except Exception as exc:
        log.debug("veiller_incidents : %s", exc)


async def veille(app: Application) -> None:
    """Detecte les transitions en ligne/hors ligne et previent les abonnes."""
    while True:
        try:
            for b in monitor.bots():
                avant = ETATS_CONNUS.get(b["bot_id"])
                if avant is not None and avant != b["online"]:
                    emoji = "🟢 revenu en ligne" if b["online"] else "🔴 HORS LIGNE"
                    for chat_id in monitor.subscribers():
                        try:
                            await app.bot.send_message(chat_id, f"{emoji} — <b>{b['name']}</b>",
                                                       parse_mode="HTML")
                        except Exception:
                            pass
                ETATS_CONNUS[b["bot_id"]] = b["online"]
            await surveiller_routeur(app)
            await prevenir_approbations(app)
            await veiller_incidents(app)
            await asyncio.to_thread(agents_sante.battre, "surveillance", "Agent Surveillance",
                                    "actif", f"{len(monitor.bots())} bot(s) suivi(s)")
        except Exception as exc:
            log.debug("veille : %s", exc)
        await asyncio.sleep(60)


async def relais(app: Application) -> None:
    """Pousse chaque nouvelle action du bot client vers les abonnes de la surveillance."""
    global DERNIER_EVT
    try:
        existants = monitor.evenements(0, 1000)
        DERNIER_EVT = max([e["id"] for e in existants] or [0])
    except Exception:
        DERNIER_EVT = 0
    while True:
        try:
            nouveaux = monitor.evenements(DERNIER_EVT)
            abonnes = monitor.subscribers()
            for e in nouveaux:
                DERNIER_EVT = max(DERNIER_EVT, e["id"])
                for chat_id in abonnes:
                    try:
                        await app.bot.send_message(chat_id, texte_evenement(e), parse_mode="HTML")
                    except Exception:
                        pass
        except Exception as exc:
            log.debug("relais : %s", exc)
        await asyncio.sleep(15)


async def post_init(app: Application) -> None:
    app.create_task(veille(app))
    app.create_task(relais(app))
    log.info("bot de surveillance demarre")


async def erreur_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if type(context.error).__name__ == "Conflict":
        log.warning("409 Conflict : un autre programme interroge ce jeton (2 instances ?)")
    else:
        log.warning("erreur ignoree : %r", context.error)


def main() -> None:
    monitor.init_db()
    core.init_db(config.DB_CLIENT)
    auth.init_table(config.DB_CLIENT)
    cadenas = verrou.prendre_verrou(config.BASE / "bot_surveillance.lock")
    try:
        app = Application.builder().token(config.TOKEN_SURVEILLANCE).post_init(post_init).build()
        app.add_handler(CommandHandler("start", cmd_start))
        app.add_handler(CommandHandler("bots", cmd_bots))
        app.add_handler(CommandHandler("admin", cmd_admin))
        app.add_handler(CommandHandler("cle", cmd_cle))
        app.add_handler(CommandHandler("rang", cmd_rang))
        app.add_handler(CommandHandler("zones", cmd_zones))
        app.add_handler(CommandHandler("reset", cmd_reset))
        app.add_handler(CallbackQueryHandler(on_bouton))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_texte))
        app.add_error_handler(erreur_handler)
        print("Bot de surveillance @SURVEILLANCE_WIFI_bot demarre", flush=True)
        app.run_polling(drop_pending_updates=True)
    finally:
        verrou.liberer(cadenas)


if __name__ == "__main__":
    main()
