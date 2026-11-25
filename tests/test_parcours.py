"""Parcours complet des boutons, sans Telegram : on simule update/query.

    .venv\\Scripts\\python.exe tests\\test_parcours.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import config  # noqa: E402
import core     # noqa: E402
import bot_client  # noqa: E402

EVENEMENTS: list[tuple] = []


async def _publier(action, vendeur="", montant=0.0, detail=""):
    EVENEMENTS.append((action, vendeur, montant, detail))


bot_client.publier = _publier
bot_client.FORM.publier = _publier      # le formulaire partage garde sa propre reference

DB = RACINE / "test_parcours.db"
config.DB_CLIENT = DB
config.AUTH_REQUISE = False      # l authentification a sa propre suite : test_auth.py
bot_client.DB = DB


class Bouton:
    def __init__(self, texte: str, data: str):
        self.texte, self.data = texte, data


class Message:
    def __init__(self):
        self.text = None
        self.dernier_texte = None
        self.dernier_clavier = None

    async def reply_text(self, texte, reply_markup=None, parse_mode=None):
        self.dernier_texte, self.dernier_clavier = texte, reply_markup


class Query:
    def __init__(self):
        self.dernier_texte, self.dernier_clavier = None, None

    async def answer(self):
        pass

    async def edit_message_text(self, texte, reply_markup=None, parse_mode=None):
        self.dernier_texte, self.dernier_clavier = texte, reply_markup


class Utilisateur:
    id = 42


class Chat:
    id = 42


class Update:
    def __init__(self, texte=None, data=None):
        self.message = Message()
        if texte is not None:
            self.message.text = texte
        self.callback_query = None
        if data is not None:
            self.callback_query = Query()
            self.callback_query.data = data
        self.effective_user = Utilisateur()
        self.effective_chat = Chat()


async def clic(data: str) -> Query:
    u = Update(data=data)
    await bot_client.on_bouton(u, None)
    return u.callback_query


async def saisie(texte: str) -> Message:
    u = Update(texte=texte)
    await bot_client.on_texte(u, None)
    return u.message


def boutons(clavier) -> list[str]:
    if clavier is None:
        return []
    return [b.callback_data for row in clavier.inline_keyboard for b in row]


async def main() -> int:
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    echecs = 0

    def verifie(nom, cond, detail=""):
        nonlocal echecs
        print(("  OK   " if cond else "  ECHEC ") + nom + ("" if cond else f"  {detail}"))
        if not cond:
            echecs += 1

    q = await clic("menu")
    verifie("menu principal s'affiche",
            "Vendeurs" in q.dernier_texte and len(boutons(q.dernier_clavier)) == 10
            and "rep:demander" in boutons(q.dernier_clavier)
            and "reset:demander" in boutons(q.dernier_clavier))

    q = await clic("v:menu")
    verifie("menu vendeurs", "v:new" in boutons(q.dernier_clavier))

    q = await clic("v:new")
    verifie("formulaire en cases", "NOUVEAU VENDEUR" in q.dernier_texte and "⬜" in q.dernier_texte,
            q.dernier_texte)
    verifie("cases en monospace alignees", "<pre>" in q.dernier_texte and "Nom" in q.dernier_texte,
            q.dernier_texte)
    verifie("trois actions sous les cases",
            {"f:save", "f:edit", "f:del"} <= set(boutons(q.dernier_clavier)), str(boutons(q.dernier_clavier)))

    q = await clic("f:edit")
    verifie("selecteur des 6 cases (dont Wi-Fi)",
            {"f:set:nom", "f:set:prenom", "f:set:telephone", "f:set:email", "f:set:zone",
             "f:set:wifi"} <= set(boutons(q.dernier_clavier)),
            str(boutons(q.dernier_clavier)))

    q = await clic("f:set:nom")
    verifie("question sur le nom", "nom" in q.dernier_texte.lower(), q.dernier_texte)
    m = await saisie("koffi")
    verifie("case Nom remplie dans le meme message",
            "KOFFI" in m.dernier_texte and "<pre>" in m.dernier_texte, m.dernier_texte)

    q = await clic("f:set:prenom")
    m = await saisie("alain")
    verifie("prenom enregistre en brouillon", "Alain" in m.dernier_texte, m.dernier_texte)

    q = await clic("f:set:telephone")
    m = await saisie("0707 070 707")
    verifie("numero nettoye", "0707070707" in m.dernier_texte, m.dernier_texte)

    q = await clic("f:set:email")
    m = await saisie("pas-un-email")
    verifie("e-mail invalide refuse", "invalide" in m.dernier_texte.lower(), m.dernier_texte)
    m = await saisie("koffi@exemple.com")
    verifie("e-mail accepte", "koffi@exemple.com" in m.dernier_texte, m.dernier_texte)

    q = await clic("f:set:zone")
    m = await saisie("cocody")
    verifie("zone en majuscules", "COCODY" in m.dernier_texte, m.dernier_texte)

    q = await clic("f:save")
    verifie("enregistrement confirme", "KOFFI" in q.dernier_texte and "enregistre" in q.dernier_texte,
            q.dernier_texte)
    verifie("evenement VENDEUR_CREE publie",
            any(e[0] == "VENDEUR_CREE" and e[1] == "KOFFI" for e in EVENEMENTS), str(EVENEMENTS))
    verifie("evenement avec telephone",
            any(e[0] == "VENDEUR_CREE" and "tel=0707070707" in (e[3] or "") for e in EVENEMENTS), str(EVENEMENTS))

    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("fiche complete en base",
            f["prenom"] == "ALAIN" and f["telephone"] == "0707070707"
            and f["email"] == "koffi@exemple.com" and f["zone"] == "COCODY", str(f))

    # --- modification depuis la fiche existante
    q = await clic("f:open:KOFFI")
    verifie("formulaire pre-rempli", "KOFFI" in q.dernier_texte and "0707070707" in q.dernier_texte,
            q.dernier_texte)
    q = await clic("f:set:telephone")
    m = await saisie("0102030405")
    q = await clic("f:save")
    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("numero modifie", f["telephone"] == "0102030405", str(f))
    verifie("evenement VENDEUR_MODIFIE publie",
            any(e[0] == "VENDEUR_MODIFIE" and e[1] == "KOFFI" for e in EVENEMENTS), str(EVENEMENTS))

    q = await clic("v:recap:KOFFI")
    verifie("recapitulatif client", "Récapitulatif" in q.dernier_texte and "Forfaits" in q.dernier_texte
            and "0102030405" in q.dernier_texte, q.dernier_texte[:200])

    q = await clic("v:list")
    verifie("liste contient KOFFI", "v:card:KOFFI" in boutons(q.dernier_clavier), str(boutons(q.dernier_clavier)))

    q = await clic("v:card:KOFFI")
    verifie("fiche vendeur", "Dette" in q.dernier_texte)
    verifie("fiche: boutons lot/tickets/versement/stock",
            {"v:lot:KOFFI", "v:mk:KOFFI", "p:new:KOFFI", "v:stock:KOFFI"} <= set(boutons(q.dernier_clavier)))

    q = await clic("v:lot:KOFFI")
    verifie("choix coupure pour le lot", "v:lotc:KOFFI:500" in boutons(q.dernier_clavier))

    q = await clic("v:lotc:KOFFI:500")
    m = await saisie("10")
    verifie("lot attribue", "attribues" in m.dernier_texte, m.dernier_texte)

    q = await clic("v:mk:KOFFI")
    q = await clic("v:mkc:KOFFI:500")
    m = await saisie("3")
    verifie("3 tickets crees", "MW500-" in m.dernier_texte, m.dernier_texte)

    f = core.fiche_vendeur(DB, "KOFFI")
    verifie("stock decremente", f["stock"][0]["quantite_coupee"] == 3, str(f["stock"]))
    verifie("dette 1500 F", abs(f["dette"] - 1500) < 1e-6, str(f["dette"]))
    verifie("evenement TICKETS_CREES publie",
            ("TICKETS_CREES", "KOFFI", 1500.0, "3x500F") in EVENEMENTS, str(EVENEMENTS))

    q = await clic("t:new")
    verifie("creation ticket par le menu Tickets", "t:newc:500" in boutons(q.dernier_clavier))
    q = await clic("t:newc:1000")
    verifie("avertissement stock vide", "aucun forfait" in q.dernier_texte.lower() or "t:vend:1000:KOFFI" in boutons(q.dernier_clavier),
            q.dernier_texte)

    q = await clic("p:new:KOFFI")
    m = await saisie("1000")
    verifie("versement enregistre", "Versement" in m.dernier_texte, m.dernier_texte)
    verifie("evenement VERSEMENT publie", ("VERSEMENT", "KOFFI", 1000.0, "") in EVENEMENTS, str(EVENEMENTS))

    q = await clic("c:menu")
    verifie("ecran couts", "Coûts des tickets" in q.dernier_texte and "c:edit" in boutons(q.dernier_clavier))

    q = await clic("c:edit")
    q = await clic("c:edc:500")
    m = await saisie("600")
    verifie("tarif modifie", core.prix_de(DB, 500) == 600.0, m.dernier_texte)

    q = await clic("b:global")
    verifie("bilan global", "KOFFI" in q.dernier_texte and "500 F" in q.dernier_texte, q.dernier_texte)

    q = await clic("b:hist")
    verifie("historique", "TICKETS" in q.dernier_texte or "VERSER" in q.dernier_texte)

    q = await clic("s:status")
    verifie("statut bot", "Surveillance" in q.dernier_texte)

    q = await clic("v:search")
    m = await saisie("zzz")
    verifie("recherche vide", "Aucun vendeur" in m.dernier_texte)

    q = await clic("v:search")
    m = await saisie("cocody")
    verifie("recherche par zone dans le bot",
            "1 résultat" in m.dernier_texte and "v:card:KOFFI" in boutons(m.dernier_clavier),
            m.dernier_texte + " " + str(boutons(m.dernier_clavier)))

    q = await clic("f:del:KOFFI")
    verifie("confirmation de suppression", "Supprimer KOFFI" in q.dernier_texte, q.dernier_texte)
    q = await clic("f:delok")
    verifie("suppression mise en attente, pas executee",
            "attend ta" in q.dernier_texte and core.vendeur_existe(DB, "KOFFI"), q.dernier_texte)
    verifie("evenement SUPPRESSION_DEMANDEE publie",
            any(e[0] == "SUPPRESSION_DEMANDEE" for e in EVENEMENTS), str(EVENEMENTS))
    attente = core.approbations(DB)
    verifie("demande visible cote surveillance", len(attente) == 1 and attente[0]["cible"] == "KOFFI",
            str(attente))
    ok, _, ligne = core.decider_approbation(DB, attente[0]["id"], valider=True, par=1)
    core.appliquer_approbation(DB, ligne)
    verifie("vendeur retire des listes apres validation", core.lister_vendeurs(DB) == [],
            str(core.lister_vendeurs(DB)))

    # --- saisie DIRECTE du nom, sans passer par le selecteur de case
    q = await clic("v:new")
    m = await saisie("kouassi")
    verifie("nom saisi directement dans la case",
            "KOUASSI" in m.dernier_texte and "✅" in m.dernier_texte, m.dernier_texte)
    q = await clic("f:save")
    verifie("saisie directe enregistree", core.fiche_vendeur(DB, "KOUASSI")["nom"] == "KOUASSI")

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if echecs == 0 else f"{echecs} echec(s)")
    return 0 if echecs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
