"""Claviers (boutons) et textes des ecrans. Pur : pas d'acces base, pas d'etat."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup as KB


def B(text: str, data: str = "menu") -> InlineKeyboardButton:
    """Bouton a callback. Jamais d'URL: l'API met url en 2e position."""
    return InlineKeyboardButton(text, callback_data=data)


RETOUR_MENU = B("⬅️ Menu principal", "menu")


def _kb(rows: list[list[B]], retour: bool = True, retour_data: str = "menu", retour_label: str = "⬅️ Retour") -> KB:
    if retour:
        rows = rows + [[B(retour_label, retour_data)]]
    return KB(rows)


def menu_principal(bot_label: str = "", admin: bool = True) -> KB:
    if not admin:
        return KB([
            [B("🏪 Mon espace", "cli:espace"), B("💰 Tarifs", "cli:tarifs")],
            [B("🩺 Statut", "s:status")],
            [B("🔑 Se connecter (admin)", "auth:login")],
        ])
    return KB([
        [B("👤 Vendeurs", "v:menu"), B("🎟 Tickets", "t:menu")],
        [B("💰 Coûts des tickets", "c:menu"), B("🧾 Versements", "p:menu")],
        [B("📈 Bilan", "b:menu"), B("🩺 Statut du bot", "s:status")],
        [B("🏆 Rang", "ag:rang"), B("🗺 Zones", "ag:zones")],
        [B("🔑 Réinitialiser un client", "reset:demander")],
        [B("📄 Rapports", "rep:demander")],
    ])


def kb_login() -> KB:
    return KB([[B("🔑 Se connecter (admin)", "auth:login")]])


def texte_login() -> str:
    return ("🔐 <b>Accès réservé</b>\n\n"
            "Cette partie est protégée. Envoie le <b>mot de passe administrateur</b> "
            "pour gérer les vendeurs, les tarifs et les suppressions.\n\n"
            "Sans mot de passe, tu gardes l'accès en lecture : tickets, versements, bilan.")


def texte_mikrotik(etat: dict, ventes_jour: tuple[int, float], hote: str) -> str:
    if not etat.get("joignable"):
        return (f"📡 <b>MikroTik {hote or '(non configuré)'}</b>\n\n"
                f"🔴 <b>Injoignable</b>\n<code>{etat.get('erreur', 'erreur inconnue')}</code>\n\n"
                "Vérifie : routeur allumé, port 8728 (ou 8729 TLS) ouvert, utilisateur API "
                "autorisé, IP joignable depuis cette machine. Si tu es derrière une box, "
                "ouvre le port côté routeur ou passe par un VPN WireGuard.")
    nb, montant = ventes_jour
    actifs = etat.get("actifs", 0)
    lignes = [
        f"📡 <b>{etat.get('nom', hote)}</b>",
        f"🟢 Joignable — RouterOS {etat.get('version', '?')}",
        f"⏱ Uptime : {etat.get('uptime', '?')} · CPU {etat.get('cpu', '?')}%",
        "",
        f"👥 <b>Utilisateurs hotspot actifs : {actifs}</b>",
        f"🎟 Tickets émis aujourd'hui : <b>{nb}</b> ({montant:.0f} F)",
    ]
    if actifs > nb:
        lignes += ["", f"⚠️ <b>Écart : {actifs - nb} utilisateur(s) de plus que de tickets émis.</b>\n"
                       "À vérifier : partage de code, revente, ou simple session en cours depuis hier."]
    if etat.get("utilisateurs"):
        lignes += ["", "<b>Connectés</b> : " + ", ".join(f"<code>{u}</code>"
                                                         for u in etat["utilisateurs"][:10])]
    return "\n".join(lignes)


def fiche_surveillance(fiche: dict, etiquette: str, ventes: dict, pertes: dict,
                       bot_nom: str, en_ligne: bool, ip: str, horodatage: str,
                       suivi: dict | None = None) -> str:
    etat = "🟢 En ligne" if en_ligne else "🔴 Hors ligne"
    v, p = ventes, pertes
    lignes = [
        f"👤 <b>CLIENT : {etiquette}</b>",
        f"🤖 Bot : @{bot_nom} — {etat}",
        f"🌐 IP : <code>{ip}</code> <i>(accès service)</i>",
        "",
        f"📞 <b>Vendeur</b> : {fiche['nom']} {fiche['prenom'] or ''} — {fiche['telephone'] or '—'}",
        f"📍 Zone : {fiche['zone'] or '—'} · ✉️ {fiche['email'] or '—'}",
        "",
        f"🎟 <b>Tickets vendus</b> — jour : <b>{v['jour']['tickets']}</b> · semaine : "
        f"<b>{v['semaine']['tickets']}</b> · mois : <b>{v['mois']['tickets']}</b>",
        f"💸 <b>Pertes</b> (non encaissé) — jour : {p['jour']:.0f} F · "
        f"semaine : {p['semaine']:.0f} F · mois : {p['mois']:.0f} F",
        f"💰 Solde à verser : <b>{fiche['dette']:.0f} F</b> · encaissé {fiche['total_verse']:.0f} F",
        "",
    ]
    if suivi:
        lignes += [bloc_suivi(suivi), ""]
    lignes.append(f"🕓 <i>{horodatage}</i>")
    return "\n".join(lignes)


def texte_espace_client(fiche: dict, etiquette: str, tarifs: list[dict], lien_web: str = "") -> str:
    civ = fiche.get("civilite_longue") or ""
    client = f"{civ} {fiche['nom']} {fiche.get('prenom') or ''}".strip()
    lignes = [bloc_acces(fiche, etiquette), f"👤 Client : <b>{client}</b>"]
    contact = " · ".join(x for x in (f"📍 {fiche.get('zone')}" if fiche.get("zone") else "",
                                     f"📞 {fiche.get('telephone')}" if fiche.get("telephone") else "",
                                     f"✉️ {fiche.get('email')}" if fiche.get("email") else "") if x)
    if contact:
        lignes.append(contact)
    lignes.append("")
    if lien_web:
        lignes += [f"🌐 <b>Ma plateforme</b> (lecture seule, imprimable et PDF) :\n<code>{lien_web}</code>", ""]
    lignes += [f"• Ventes : <b>{fiche['total_pris']:.0f} F</b>",
               f"• Versé : <b>{fiche['total_verse']:.0f} F</b>",
               f"• Solde à verser : <b>{fiche['dette']:.0f} F</b>",
               f"• Tickets créés : {fiche['nb_tickets']}"]
    if fiche["stock"]:
        lignes += ["", "<b>Stock</b>"]
        for s in fiche["stock"]:
            restant = s["quantite_donnee"] - s["quantite_coupee"]
            lignes.append(f"• {s['coupure']} F ({s['duree']}) : {restant} restant(s)")
    lignes += ["", "<b>Tarifs</b>"]
    for t in tarifs:
        lignes.append(f"• {t['coupure']} F — {t['duree']}")
    return "\n".join(lignes)


def texte_non_rattache() -> str:
    return ("🔗 <b>Compte non rattaché</b>\n\n"
            "Ton identifiant Telegram n'est encore lié à aucun vendeur.\n"
            "Demande à l'administrateur de te rattacher depuis le bot de surveillance "
            "(bouton « 🔗 Rattacher un chat »).")


def menu_vendeurs() -> KB:
    return _kb([
        [B("➕ Créer un vendeur", "v:new"), B("🔎 Rechercher", "v:search")],
        [B("📋 Lister les vendeurs", "v:list")],
    ])


def liste_vendeurs(noms: list[str], prefixe: str = "v:card") -> KB:
    lignes, ligne = [], []
    for nom in noms:
        ligne.append(B(nom, f"{prefixe}:{nom}"))
        if len(ligne) == 2:
            lignes.append(ligne)
            ligne = []
    if ligne:
        lignes.append(ligne)
    return _kb(lignes, retour_data="v:menu", retour_label="⬅️ Vendeurs")


CHAMPS = [("civilite", "Civilité"), ("nom", "Nom"), ("prenom", "Prénom"),
          ("telephone", "Numéro"), ("email", "E-mail"), ("zone", "Zone"), ("wifi", "Wi-Fi"),
          ("tablette", "Tablette"), ("mot_de_passe", "Mot de passe")]
LARGEUR_CASE = 24

# Civilite AFFICHEE (Mr / Mme / Mlle) : la valeur stockee ne doit jamais apparaitre telle
# quelle dans un message au vendeur ou au client. Les alias sont ceux que la base peut
# contenir : fiches anciennes ("M", "Monsieur", "Mme", "F") comprises.
CIVILITES_LISIBLES = {"MR": "Mr", "M": "Mr", "MONSIEUR": "Mr", "H": "Mr", "HOMME": "Mr",
                      "MME": "Mme", "ME": "Mme", "MM": "Mme", "MADAME": "Mme",
                      "F": "Mme", "FEMME": "Mme",
                      "MLLE": "Mlle", "MLE": "Mlle", "MELLE": "Mlle", "MADEMOISELLE": "Mlle"}


def civilite_lisible(valeur: str) -> str:
    """'MR' -> 'Mr', 'Madame' -> 'Mme' ; vide si la civilité n'est pas renseignée."""
    return CIVILITES_LISIBLES.get((valeur or "").strip().upper().replace(".", ""), "")


def _largeur(texte: str) -> int:
    """Largeur d'affichage : les emojis comptent double en monospace."""
    return sum(2 if ord(c) > 0x1F000 else 1 for c in texte)


def _case(valeur: str) -> str:
    """⬜ si vide, ✅ + valeur sinon, complete a la largeur pour aligner les crochets."""
    v = (valeur or "").strip()
    if not v:
        return "⬜".ljust(LARGEUR_CASE)
    marque = "✅ "
    budget = LARGEUR_CASE - _largeur(marque)
    if len(v) > budget:
        v = v[:budget - 1] + "…"
    contenu = marque + v
    return contenu + " " * max(0, LARGEUR_CASE - _largeur(contenu))


def bloc_cases(d: dict) -> str:
    """Bloc monospace : chaque libelle suivi de sa case alignee.

    La civilite est affichee en clair (Mr / Mme / Mlle), jamais avec son code de stockage.
    """
    import html as _html
    lignes = []
    for champ, libelle in CHAMPS:
        valeur = civilite_lisible(d.get(champ)) if champ == "civilite" else d.get(champ)
        lignes.append(f"{libelle:<12}: [ {_case(valeur)} ]")
    return "<pre>" + _html.escape("\n".join(lignes)) + "</pre>"


def bloc_acces(fiche: dict, etiquette: str = "") -> str:
    """Hiérarchie d'affichage imposée : Wi-Fi, vendeur, tablette, mot de passe."""
    wifi = fiche.get("wifi") or etiquette or "—"
    lignes = [
        f"📶 Wi-Fi        : <b>{wifi}</b>",
        f"🏪 Vendeur      : <b>{fiche['nom']}</b> {fiche.get('prenom') or ''}".rstrip(),
        f"📱 Tablette     : <b>{fiche.get('tablette') or '—'}</b>",
        f"🔑 Mot de passe : <code>{fiche.get('mot_de_passe') or '—'}</code>",
    ]
    return "\n".join(lignes)


def texte_identifiants(fiche: dict, etiquette: str = "", lien_web: str = "",
                       lien_bot: str = "") -> str:
    """Message envoyé au vendeur : Wi-Fi, vendeur, tablette, mot de passe, plateforme.

    `lien_bot` est le lien profond du bot client (`t.me/<bot>?start=<code>`) : c'est lui
    qui rattache le chat du vendeur. Sans lui, le vendeur peut lire la plateforme web
    mais ne recoit jamais rien dans le bot — la file d'envoi reste pleine.
    """
    lignes = ["🔐 <b>Identifiants Wi-Fi</b>", "", bloc_acces(fiche, etiquette)]
    if fiche.get("mdp_illisible"):
        lignes += ["", "⚠️ Le mot de passe enregistré n'est plus lisible (clé de chiffrement "
                       "changée) : demande-le à ton fournisseur."]
    if lien_web:
        lignes += ["", "<b>Ma plateforme</b> (lecture seule, imprimable et PDF) :\n"
                       f"<code>{lien_web}</code>"]
    if lien_bot:
        lignes += ["", "<b>Mon bot Telegram</b> (ouvre ce lien une fois : tes ventes et ce "
                       "message y arrivent) :\n"
                       f"<code>{lien_bot}</code>"]
    lignes += ["", "Garde ce message : c'est là que ton mot de passe est écrit."]
    return "\n".join(lignes)


def bloc_suivi(suivi: dict) -> str:
    """Totaux exigés : vendu (période), avancé et manquant (soldes), codes par statut."""
    codes = suivi.get("codes") or {}
    periode = {"jour": "jour", "semaine": "7 jours", "mois": "30 jours"}.get(
        suivi.get("periode"), "30 jours")
    coupures = suivi.get("coupures") or []
    detail = ([f"• {c['coupure']} F — {c['tickets']} ticket(s) · vendu {c['vendu']:,.0f} F "
               f"· solde {c['solde']:,.0f} F" for c in coupures] or ["• aucun tarif en base"])
    return "\n".join([
        f"📊 <b>Suivi — {periode}</b>",
        f"• Total vendu    : <b>{suivi.get('vendu', 0):,.0f} F</b> "
        f"({suivi.get('tickets', 0)} ticket(s))",
        f"• Total avancé   : <b>{suivi.get('avance', 0):,.0f} F</b>",
        f"• Total manquant : <b>{suivi.get('manquant', 0):,.0f} F</b>",
        "<b>Par coupure</b> <i>(solde réparti au prorata des ventes)</i>",
        *detail,
        f"• Codes : {codes.get('disponible', 0)} disponible(s) · {codes.get('utilise', 0)} vendu(s) · "
        f"{codes.get('expire', 0)} expiré(s)",
    ])


def fiche_vendeur(nom: str, admin: bool = True) -> KB:
    if not admin:      # client : consultation + recapitulatif seulement
        return _kb([[B("📤 Récapitulatif client", f"v:recap:{nom}")]],
                   retour_data="v:list", retour_label="⬅️ Liste des vendeurs")
    return _kb([
        [B("➕ Attribuer un lot", f"v:lot:{nom}"), B("🎟 Créer des tickets", f"v:mk:{nom}")],
        [B("💵 Versement", f"p:new:{nom}"), B("📦 Stock", f"v:stock:{nom}")],
        [B("🔗 Lien client", f"cli:lien:{nom}"), B("📤 Récapitulatif client", f"v:recap:{nom}")],
        [B("🔐 Envoyer les identifiants", f"v:ident:{nom}")],
        [B("✏️ Modifier la fiche", f"f:open:{nom}"), B("🗑 Supprimer", f"f:del:{nom}")],
    ], retour_data="v:list", retour_label="⬅️ Liste des vendeurs")


def texte_lien(etiquette: str, lien: str, code: str, web: str = "") -> str:
    bloc_web = (f"\n<b>Espace web client</b> (lecture seule) :\n<code>{web}</code>\n" if web else "")
    return (f"🔗 <b>{etiquette}</b>\n\n"
            f"<b>Lien à envoyer au client</b> (WhatsApp, SMS, ou directement) :\n"
            f"<code>{lien}</code>\n"
            f"{bloc_web}\n"
            f"Code seul : <code>{code}</code>\n\n"
            "Au clic, Telegram ouvre le bot et le rattache <b>automatiquement</b> à son Wi-Fi. "
            "Aucune saisie, aucun identifiant à recopier. Le lien web, lui, n'affiche que son "
            "service, ses tickets et ses tarifs — rien d'autre.")


def texte_recap_client(fiche: dict, tarifs: list[dict], etiquette: str = "") -> str:
    lignes = [f"📄 <b>Récapitulatif — {fiche['nom']}</b>"]
    if etiquette:
        lignes += ["🏷 <code>" + etiquette + "</code>"]
    lignes += [bloc_cases(fiche), "", "<b>Forfaits</b>"]
    for t in tarifs:
        lignes.append(f"• {t['coupure']} F — {t['duree']}")
    lignes += ["",
               f"Contact : {fiche.get('telephone') or '—'}",
               f"Solde à verser : {fiche['dette']:.0f} F",
               "",
               "<i>Message prêt à transférer au client (Telegram ne permet pas d'écrire "
               "à un simple numéro de téléphone).</i>"]
    return "\n".join(lignes)


def texte_formulaire(d: dict, existant: bool) -> str:
    titre = "✏️ <b>MODIFIER LE VENDEUR</b>" if existant else "➕ <b>NOUVEAU VENDEUR</b>"
    aide = ("Touche « ✅ Enregistrer » pour appliquer, « ✏️ Modifier » pour corriger une case."
            if existant else
            "Envoie directement le nom, ou touche « ✏️ Modifier » pour choisir une autre case.")
    return (f"{titre}\n{bloc_cases(d)}\n"
            f"<i>{aide}</i>\n"
            "⬜ = vide · ✅ = renseigné · le nom est obligatoire")


def kb_formulaire(d: dict, existant: bool) -> KB:
    return KB([
        [B("✅ Enregistrer", "f:save"), B("✏️ Modifier", "f:edit")],
        [B("🔑 Nouveau mot de passe", "f:mdp")],
        [B("🗑 Supprimer", "f:del"), B("⬅️ Retour", "f:cancel")],
    ])


def kb_civilite() -> KB:
    """Mr / Mme / Mlle : la civilité se choisit, elle ne se tape pas.

    Les libelles sont ecrits ici (pas d'import de core dans ui) et la valeur envoyee est
    celle que core.normaliser_civilite attend : MR, MME, MLLE.
    """
    return KB([[B("Mr", "f:v:MR"), B("Mme", "f:v:MME"), B("Mlle", "f:v:MLLE")],
               [B("⬅️ Retour au formulaire", "f:back")]])


def kb_champs(d: dict) -> KB:
    """Selecteur de case : un bouton par champ, avec sa valeur courante."""
    lignes, ligne = [], []
    for champ, libelle in CHAMPS:
        valeur = (d.get(champ) or "").strip()
        etat = valeur[:12] if valeur else "⬜"
        ligne.append(B(f"{libelle} : {etat}", f"f:set:{champ}"))
        if len(ligne) == 2:
            lignes.append(ligne)
            ligne = []
    if ligne:
        lignes.append(ligne)
    lignes.append([B("⬅️ Retour au formulaire", "f:back")])
    return KB(lignes)


def kb_confirmation(d: dict) -> KB:
    return KB([
        [B("🗑 Oui, supprimer", "f:delok")],
        [B("↩️ Non, revenir", "f:back")],
    ])


def menu_tickets() -> KB:
    return _kb([
        [B("➕ Créer un ticket", "t:new")],
        [B("📦 Stock par vendeur", "t:stock")],
    ])


def choix_coupure(tarifs: list[dict], prefixe: str) -> KB:
    lignes, ligne = [], []
    for t in tarifs:
        ligne.append(B(f"{t['coupure']} F — {t['duree']}", f"{prefixe}:{t['coupure']}"))
        if len(ligne) == 2:
            lignes.append(ligne)
            ligne = []
    if ligne:
        lignes.append(ligne)
    return _kb(lignes, retour_data="menu", retour_label="⬅️ Annuler")


def choix_vendeur(noms: list[str], prefixe: str) -> KB:
    return liste_vendeurs(noms, prefixe)


def menu_couts() -> KB:
    return _kb([
        [B("✏️ Modifier un tarif", "c:edit")],
    ])


def kb_annuler() -> KB:
    return KB([[B("⬅️ Annuler", "v:menu")]])


def kb_recap() -> KB:
    return KB([
        [B("✅ Enregistrer", "v:save"), B("✏️ Recommencer", "v:new")],
        [B("⬅️ Annuler", "v:menu")],
    ])


def texte_recap(d: dict) -> str:
    return ("🧾 <b>Récapitulatif</b>\n\n"
            f"• Nom : <b>{d.get('nom', '')}</b>\n"
            f"• Téléphone : {d.get('telephone') or '—'}\n"
            f"• Zone : {d.get('zone') or '—'}\n\n"
            "« ✅ Enregistrer » sauvegarde et prévient la surveillance.\n"
            "« ✏️ Recommencer » repart de zéro.")


def menu_paiements() -> KB:
    return _kb([
        [B("➕ Enregistrer un versement", "p:new")],
        [B("📊 Dettes par vendeur", "p:dettes")],
    ])


def menu_bilan() -> KB:
    return _kb([
        [B("👥 Par vendeur", "b:vendeurs"), B("🌍 Global", "b:global")],
        [B("🕓 Historique", "b:hist")],
    ], retour_data="menu")


def ecran_texte(titre: str, corps: str) -> str:
    return f"{titre}\n\n{corps}" if corps else titre


def texte_menu(bot_label: str, nb_vendeurs: int) -> str:
    return (
        f"📶 <b>{bot_label}</b>\n"
        f"Gestion des licences prépayées\n\n"
        f"Vendeurs actifs : <b>{nb_vendeurs}</b>\n\n"
        "Choisis une rubrique : les boutons du bas guident chaque action.\n"
        "Les commandes /donner /couper /stock /verser /bilan marchent toujours."
    )


def texte_vendeur(fiche: dict) -> str:
    lignes = [f"👤 <b>VENDEUR {fiche['nom']}</b>", bloc_cases(fiche), ""]
    lignes += [
        f"• Ventes (coupées) : <b>{fiche['total_pris']:.0f} F</b>",
        f"• Versé : <b>{fiche['total_verse']:.0f} F</b>",
        f"• Dette : <b>{fiche['dette']:.0f} F</b>",
        f"• Tickets créés : {fiche['nb_tickets']}",
    ]
    if fiche["stock"]:
        lignes.append("")
        lignes.append("<b>Stock</b>")
        for s in fiche["stock"]:
            restant = s["quantite_donnee"] - s["quantite_coupee"]
            lignes.append(f"• {s['coupure']} F ({s['duree']}) : {restant} restant(s) "
                          f"— reçus {s['quantite_donnee']}, vendus {s['quantite_coupee']}")
    else:
        lignes.append("")
        lignes.append("Aucun lot reçu : utilise « ➕ Attribuer un lot ».")
    return "\n".join(lignes)


def texte_couts(tarifs: list[dict]) -> str:
    lignes = ["💰 <b>Coûts des tickets</b>", ""]
    for t in tarifs:
        lignes.append(f"• <b>{t['coupure']} F</b> → {t['duree']} (prix {t['prix']:.0f} F)")
    lignes.append("")
    lignes.append("Chaque ticket créé ajoute ce prix à la dette du vendeur.")
    return "\n".join(lignes)


def texte_bilan(rows: list[dict]) -> str:
    if not rows:
        return "📈 Aucun enregistrement financier pour l'instant."
    lignes, total = ["📈 <b>Bilan global</b>", ""], 0.0
    for r in rows:
        total += r["dette_actuelle"] or 0
        statut = f"doit {r['dette_actuelle']:.0f} F" if (r["dette_actuelle"] or 0) > 0 else "à jour"
        lignes.append(f"👤 <b>{r['vendeur']}</b> — ventes {(r['total_pris'] or 0):.0f} F, "
                      f"versé {(r['total_verse'] or 0):.0f} F → {statut}")
    lignes += ["", f"<b>Total des manques à encaisser : {total:.0f} F</b>"]
    return "\n".join(lignes)


def texte_historique(rows: list[dict]) -> str:
    if not rows:
        return "🕓 Historique vide."
    lignes = ["🕓 <b>Dernières opérations</b>", ""]
    for r in rows:
        montant = f" — {r['montant']:.0f} F" if r["montant"] else ""
        lignes.append(f"• {r['date_heure']} · {r['vendeur']} · {r['type_action']}{montant}")
    return "\n".join(lignes)


def texte_agents(agents: list[dict], zones: list[dict]) -> str:
    """Sante des agents + regroupement par zone."""
    icone = {"actif": "🟢", "inactif": "🔴", "erreur": "🟠"}
    lignes = ["🧩 <b>Santé des agents</b>", ""]
    if not agents:
        lignes.append("Aucun agent n'a encore émis de battement.")
    for a in agents:
        age = f"{a['age_s']} s" if a.get("age_s") is not None else "jamais"
        lignes.append(f"{icone.get(a.get('sante'), '⚪')} <b>{a.get('nom') or a['agent_id']}</b> — "
                      f"{a.get('sante', '?')} · dernier battement : {age}")
        if a.get("detail"):
            lignes.append(f"    <i>{a['detail']}</i>")
    lignes += ["", "📍 <b>Zones</b>", ""]
    if not zones:
        lignes.append("Aucune zone renseignée.")
    for z in zones:
        lignes.append(f"• <b>{z['zone']}</b> — {z['vendeurs']} vendeur(s) · "
                      f"{z['tickets_jour']} ticket(s) aujourd'hui ({z['montant_jour']:.0f} F)")
    return "\n".join(lignes)


def texte_approbations(liste: list[dict]) -> str:
    if not liste:
        return ("✅ <b>Aucune demande en attente</b>\n\nToute action sensible passerait ici "
                "avant d'être appliquée.")
    lignes = [f"⏳ <b>{len(liste)} demande(s) en attente</b>", ""]
    for a in liste:
        lignes.append(f"<b>#{a['id']} · {a['action']}</b>")
        lignes.append(f"    Cible : {a['cible']}")
        if a.get("detail"):
            lignes.append(f"    {a['detail']}")
        lignes.append(f"    Demandé le {a.get('cree_le')}")
        lignes.append("")
    lignes.append("Rien n'est appliqué avant ton <b>✅ Valider</b>.")
    return "\n".join(lignes)


def kb_approbations(liste: list[dict]) -> KB:
    lignes = [[B(f"✅ Valider #{a['id']}", f"ap:ok:{a['id']}"),
               B(f"❌ Refuser #{a['id']}", f"ap:no:{a['id']}")] for a in liste]
    lignes.append([B("⬅️ Retour", "refresh")])
    return KB(lignes)
