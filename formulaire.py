"""Formulaire vendeur partage : bot client ET bot de surveillance.

Les deux bots affichent la meme fiche en cases et ecrivent dans la meme base
(config.DB_CLIENT). La logique vit ici une seule fois ; chaque bot injecte son
magasin d'etats, sa fonction d'affichage et son emetteur d'evenements.
"""
from __future__ import annotations

import ui
import core
import config

QUESTIONS = {
    "civilite": "Choisis la <b>civilité</b> avec les boutons : Mr, Mme ou Mlle.",
    "nom": "Envoie le <b>nom</b> (2 à 24 caractères).",
    "prenom": "Envoie le <b>prénom</b>.",
    "telephone": "Envoie le <b>numéro</b> (chiffres, ex. 0707070707).",
    "email": "Envoie l'<b>e-mail</b> (ex. nom@exemple.com).",
    "zone": "Envoie la <b>zone</b> / le quartier (ex. SOUBRE).",
    "wifi": "Envoie le <b>nom du Wi-Fi</b> (ex. MILLION_WIFI). Majuscules, sans accents.",
    "tablette": "Envoie le <b>numéro de tablette</b> (ex. TAB-014). « - » pour effacer.",
    "mot_de_passe": "Envoie le <b>mot de passe</b> de la tablette (8 caractères minimum), "
                    "ou touche « 🔑 Nouveau mot de passe » pour en générer un.",
}


class Formulaire:
    def __init__(self, etats: dict, db_path, publier, ecran):
        self.etats = etats            # chat_id -> {"action","data"} (partage avec le bot)
        self._db = db_path            # chemin ou callable (les tests changent la base)
        self.publier = publier        # async (action, vendeur, montant=0, detail="")
        self.ecran = ecran            # async (update, texte, clavier)

    @property
    def db(self):
        return self._db() if callable(self._db) else self._db

    # ------------------------------------------------------------- affichage --
    async def montrer(self, update) -> None:
        etat = self.etats.get(update.effective_chat.id)
        if not etat:
            return await self.ecran(update, "Aucune fiche en cours.", None)
        d = etat["data"]
        return await self.ecran(update, ui.texte_formulaire(d["draft"], d["existant"]),
                                ui.kb_formulaire(d["draft"], d["existant"]))

    async def ouvrir(self, update) -> None:
        self.etats[update.effective_chat.id] = {
            "action": "form", "data": {"draft": {}, "existant": False, "original": ""}}
        return await self.montrer(update)

    # ---------------------------------------------------------------- routes --
    async def route(self, update, data: str) -> None:
        chat = update.effective_chat.id
        parts = data.split(":")

        # ouverture / suppression depuis une fiche existante
        if parts[1] == "open" and len(parts) > 2:
            fiche = core.fiche_vendeur(self.db, parts[2])
            self.etats[chat] = {"action": "form",
                                "data": {"draft": {c: fiche.get(c, "") for c, _ in ui.CHAMPS},
                                         "existant": True, "original": fiche["nom"]}}
            return await self.montrer(update)
        if parts[1] == "del" and len(parts) > 2:
            nom = parts[2].upper()
            self.etats[chat] = {"action": "form",
                                "data": {"draft": {}, "existant": True, "original": nom}}
            return await self.ecran(update, f"🗑 <b>Supprimer {nom} ?</b>\n\nLa fiche disparaît des listes ; "
                                            "l'historique financier est conservé.", ui.kb_confirmation({}))

        etat = self.etats.get(chat)
        if not etat:
            return await self.ecran(update, "Aucune fiche en cours : utilise « ➕ Créer un vendeur ».", None)
        d = etat["data"]

        if parts[1] == "edit":
            d.pop("pending", None)
            return await self.ecran(update, "✏️ <b>Quelle case veux-tu modifier ?</b>", ui.kb_champs(d))
        if parts[1] == "mdp":
            d["draft"]["mot_de_passe"] = core.generer_mot_de_passe()
            d.pop("pending", None)
            return await self.montrer(update)
        if parts[1] == "set":
            if parts[2] == "civilite":
                # la civilite se choisit : trois boutons, pas une saisie libre
                d["pending"] = "civilite"
                return await self.ecran(update, "✏️ <b>Civilité :</b> choisis Mr, Mme ou Mlle.",
                                        ui.kb_civilite())
            d["pending"] = parts[2]
            return await self.ecran(update, "✏️ " + QUESTIONS.get(parts[2], "Envoie la valeur."), None)
        if parts[1] == "v" and len(parts) > 2:
            valeur = core.normaliser_civilite(parts[2])
            if not valeur:
                return await self.afficher_erreur(update, "⚠️ Civilité invalide : Mr, Mme ou Mlle.",
                                                  ui.kb_civilite())
            d["draft"]["civilite"] = valeur
            d.pop("pending", None)
            return await self.montrer(update)
        if parts[1] == "back":
            d.pop("pending", None)
            return await self.montrer(update)
        if parts[1] == "cancel":
            self.etats.pop(chat, None)
            return await self.ecran(update, "Annulé.", ui.menu_vendeurs())
        if parts[1] == "del":
            if not d["existant"]:
                self.etats.pop(chat, None)
                return await self.ecran(update, "Brouillon abandonné.", ui.menu_vendeurs())
            return await self.ecran(update, f"🗑 <b>Supprimer {d['original']} ?</b>\n\nLa fiche disparaît des "
                                            "listes ; l'historique financier est conservé.", ui.kb_confirmation(d))
        if parts[1] == "delok":
            if not d["existant"]:
                self.etats.pop(chat, None)
                return await self.ecran(update, "Brouillon abandonné.", ui.menu_vendeurs())
            nom = d["original"]
            self.etats.pop(chat, None)
            ident = core.creer_approbation(
                self.db, "SUPPRIMER_VENDEUR", nom,
                f"Suppression de la fiche {nom} demandée par {chat}")
            await self.publier("SUPPRESSION_DEMANDEE", nom)
            restants = [v["nom"] for v in core.lister_vendeurs(self.db)]
            return await self.ecran(
                update,
                f"⏳ <b>Demande #{ident} envoyée</b>\n\nLa suppression de <b>{nom}</b> attend ta "
                "validation explicite (<b>✅ Valider</b>) dans le bot de surveillance.\n"
                "Rien n'est supprimé d'ici là.",
                ui.liste_vendeurs(restants) if restants else ui.menu_vendeurs())
        if parts[1] == "save":
            return await self.enregistrer(update)

        return await self.montrer(update)

    # ----------------------------------------------------------- enregistrer --
    async def enregistrer(self, update) -> None:
        chat = update.effective_chat.id
        d = self.etats[chat]["data"]
        draft = d["draft"]
        if not (draft.get("nom") or "").strip():
            return await self.ecran(update, "⚠️ Le nom est obligatoire : touche « ✏️ Modifier » → « Nom ».",
                                    ui.kb_formulaire(draft, d["existant"]))
        if d["existant"]:
            ok, msg = core.maj_vendeur(self.db, d["original"], draft)
            action = "VENDEUR_MODIFIE"
        else:
            ok, msg = core.creer_vendeur(self.db, draft["nom"], draft.get("telephone", ""),
                                         draft.get("zone", ""), draft.get("prenom", ""),
                                         draft.get("email", ""), draft.get("wifi", ""),
                                         draft.get("civilite", ""), draft.get("tablette", ""),
                                         draft.get("mot_de_passe", ""))
            action = "VENDEUR_CREE"
        if not ok:
            return await self.ecran(update, "⚠️ " + msg, ui.kb_formulaire(draft, d["existant"]))
        final = (draft.get("nom") or d["original"]).strip().upper()
        self.etats.pop(chat, None)
        debut = "✅ " + msg.split(".")[0] + "."
        etiquette = core.libelle(draft.get("wifi") or config.BOT_LABEL, draft.get("zone", ""),
                                 draft.get("nom") or d["original"], draft.get("prenom", ""))
        await self.publier(action, final,
                           detail=f"tel={draft.get('telephone') or '-'} zone={draft.get('zone') or '-'} "
                                  f"| {etiquette}")
        fiche = core.fiche_vendeur(self.db, final)
        corps = debut
        if action == "VENDEUR_CREE" or (draft.get("tablette") or draft.get("mot_de_passe")):
            # le vendeur recoit ce message automatiquement ; l'admin l'a sous les yeux
            corps += "\n\n" + ui.texte_identifiants(
                fiche, etiquette, f"{config.PORTAL_URL}/client/{fiche['code_acces']}",
                f"https://t.me/{config.CLIENT_BOT_USERNAME}?start={fiche['code_acces']}")
            corps += ("\n\n📤 Mise en file : le vendeur reçoit ce message sur Telegram "
                      "(maintenant s'il a déjà ouvert son lien, sinon à sa première connexion).")
        return await self.ecran(update, corps, ui.fiche_vendeur(final))

    # ------------------------------------------------------------ saisie texte -
    async def saisie(self, update, texte: str) -> None:
        chat = update.effective_chat.id
        d = self.etats[chat]["data"]
        champ = d.get("pending")

        if not champ:
            # Saisie directe : le premier texte envoye remplit le nom (cas le plus courant).
            valeur = texte.strip()
            if not valeur:
                return await self.montrer(update)
            if not (d["draft"].get("nom") or "").strip():
                champ = "nom"
            elif "@" in valeur:
                champ = "email"
            elif valeur.replace(" ", "").replace("+", "").isdigit():
                champ = "telephone"
            else:
                return await self.ecran(update, "✏️ Quelle case veux-tu remplir ?", ui.kb_champs(d["draft"]))

        valeur = texte.strip()
        if valeur == "-":
            valeur = ""
        if champ == "civilite":
            valeur = core.normaliser_civilite(valeur)
            if not valeur:
                return await self.afficher_erreur(update, "⚠️ Civilité invalide : Mr, Mme ou Mlle.")
        elif champ == "nom":
            valeur = core.normaliser(valeur)
            if not (2 <= len(valeur) <= 24):
                return await self.afficher_erreur(update, "⚠️ Nom invalide : 2 à 24 lettres/chiffres "
                                                          "(les espaces deviennent des _).")
        elif champ == "prenom":
            valeur = valeur.title()[:30]
        elif champ == "telephone":
            valeur = "".join(c for c in valeur if c.isdigit() or c == "+")
            if valeur and len(valeur) < 6:
                return await self.afficher_erreur(update, "⚠️ Numéro trop court (6 chiffres minimum).")
        elif champ == "email":
            if valeur and ("@" not in valeur or "." not in valeur.split("@")[-1]):
                return await self.afficher_erreur(update, "⚠️ E-mail invalide (ex. nom@exemple.com).")
            valeur = valeur.lower()
        elif champ == "zone":
            valeur = valeur.upper()
        elif champ == "wifi":
            valeur = core.normaliser(valeur, 24)
            if valeur and len(valeur) < 2:
                return await self.afficher_erreur(update, "⚠️ Nom de Wi-Fi trop court.")
        elif champ == "tablette":
            valeur = core.normaliser_tablette(valeur)
        elif champ == "mot_de_passe":
            valeur = valeur.strip()
            if valeur and len(valeur) < 8:
                return await self.afficher_erreur(update, "⚠️ Mot de passe trop court : 8 caractères minimum.")

        d["draft"][champ] = valeur
        d.pop("pending", None)
        return await self.montrer(update)

    async def afficher_erreur(self, update, message: str, clavier=None) -> None:
        d = self.etats[update.effective_chat.id]["data"]
        return await self.ecran(update, message,
                                clavier if clavier is not None
                                else ui.kb_formulaire(d["draft"], d["existant"]))
