"""Authentification admin : hachage, connexion, refus des actions reservees.

    .venv\\Scripts\\python.exe tests\\test_auth.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import auth        # noqa: E402
import config      # noqa: E402
import core        # noqa: E402
import bot_client  # noqa: E402

DB = RACINE / "test_auth.db"
config.DB_CLIENT = DB
bot_client.DB = DB
bot_client.FORM._db = lambda: DB
config.AUTH_REQUISE = True
config.ADMIN_IDS = []
config.ADMIN_PASSWORD_HASH = auth.hacher("Abrico@852!")

MDP = "Abrico@852!"


class Query:
    def __init__(self, data):
        self.data = data
        self.dernier_texte, self.dernier_clavier = None, None

    async def answer(self):
        pass

    async def edit_message_text(self, texte, reply_markup=None, parse_mode=None):
        self.dernier_texte, self.dernier_clavier = texte, reply_markup


class Message:
    def __init__(self, texte=None):
        self.text = texte
        self.dernier_texte = self.dernier_clavier = None
        self.supprime = False

    async def reply_text(self, texte, reply_markup=None, parse_mode=None):
        self.dernier_texte, self.dernier_clavier = texte, reply_markup

    async def delete(self):
        self.supprime = True


class Update:
    def __init__(self, data=None, texte=None, chat=1):
        self.callback_query = Query(data) if data else None
        self.message = Message(texte)
        self.effective_chat = type("C", (), {"id": chat})()
        self.effective_user = type("U", (), {"id": 999})()


def boutons(clavier):
    return [b.callback_data for r in clavier.inline_keyboard for b in r] if clavier else []


async def main() -> int:
    echecs = 0

    def verifie(nom, cond, detail=""):
        nonlocal echecs
        print(("  OK   " if cond else "  ECHEC ") + nom + ("" if cond else f"  {detail}"))
        if not cond:
            echecs += 1

    DB.unlink(missing_ok=True)
    core.init_db(DB)
    auth.init_table(DB)

    print("== hachage ==")
    empreinte = auth.hacher(MDP)
    verifie("empreinte au bon format", empreinte.startswith("pbkdf2$240000$"))
    verifie("mot de passe correct accepte", auth.verifier(MDP, empreinte))
    verifie("mauvais mot de passe refuse", not auth.verifier("Abrico@852", empreinte))
    verifie("empreinte vide refusee", not auth.verifier(MDP, ""))
    verifie("mot de passe absent de l'empreinte", MDP not in empreinte)

    print("== premiere visite (non connecte) ==")
    u = Update()
    await bot_client.cmd_start(u, None)
    verifie("ecran de connexion", "Accès réservé" in u.message.dernier_texte, u.message.dernier_texte)
    verifie("pas de bouton Vendeurs", "v:menu" not in boutons(u.message.dernier_clavier),
            str(boutons(u.message.dernier_clavier)))
    verifie("bouton de connexion present", "auth:login" in boutons(u.message.dernier_clavier))

    print("== actions reservees refusees ==")
    u = Update(data="v:new")
    await bot_client.on_bouton(u, None)
    verifie("creation de vendeur refusee", "non rattaché" in u.callback_query.dernier_texte.lower(),
            u.callback_query.dernier_texte)
    u = Update(data="f:save")
    await bot_client.on_bouton(u, None)
    verifie("enregistrement de fiche refuse", "non rattaché" in u.callback_query.dernier_texte.lower())

    print("== mauvais mot de passe ==")
    u = Update(data="auth:login")
    await bot_client.on_bouton(u, None)
    u = Update(texte="faux-mot-de-passe")
    await bot_client.on_texte(u, None)
    verifie("refus + essais restants", "incorrect" in u.message.dernier_texte.lower()
            and "2 essai" in u.message.dernier_texte, u.message.dernier_texte)
    verifie("message du mot de passe supprime", u.message.supprime)

    print("== connexion admin ==")
    u = Update(texte=MDP)
    await bot_client.on_texte(u, None)
    verifie("connexion acceptee", "Connecté en administrateur" in u.message.dernier_texte,
            u.message.dernier_texte)
    verifie("menu complet rendu", "v:menu" in boutons(u.message.dernier_clavier),
            str(boutons(u.message.dernier_clavier)))
    verifie("admin persiste en base", auth.est_admin(DB, 1))

    print("== apres connexion ==")
    u = Update(data="v:new")
    await bot_client.on_bouton(u, None)
    verifie("creation de vendeur autorisee", "NOUVEAU VENDEUR" in u.callback_query.dernier_texte,
            u.callback_query.dernier_texte)
    u = Update(data="menu")
    await bot_client.on_bouton(u, None)
    verifie("menu admin conserve", "v:menu" in boutons(u.callback_query.dernier_clavier))

    print("== espace client (scope strict) ==")
    core.creer_vendeur(DB, "kouassi", "0707070707", "cocody", "aristide", "k@ex.com")
    ok, msg = core.lier_client(DB, 77, "KOUASSI")
    verifie("rattachement d'un chat", ok, msg)
    u = Update(chat=77)
    await bot_client.cmd_start(u, None)
    verifie("menu client sans liste de vendeurs", "v:menu" not in boutons(u.message.dernier_clavier)
            and "b:menu" not in boutons(u.message.dernier_clavier), str(boutons(u.message.dernier_clavier)))
    verifie("acces a son espace propose", "cli:espace" in boutons(u.message.dernier_clavier))
    u = Update(data="cli:espace", chat=77)
    await bot_client.on_bouton(u, None)
    texte_client = u.callback_query.dernier_texte or ""
    verifie("son wi-fi et son nom affiches", "MILLION_WIFI" in texte_client and "KOUASSI" in texte_client,
            texte_client[:120])
    verifie("donnees de son compte", "Solde à verser" in texte_client)
    u = Update(data="v:new", chat=77)
    await bot_client.on_bouton(u, None)
    verifie("action admin indisponible pour lui", "indisponible" in (u.callback_query.dernier_texte or ""),
            u.callback_query.dernier_texte)

    print("== lien direct (?start=) ==")
    code = core.code_acces(DB, "KOUASSI")
    verifie("code genere pour le vendeur", len(code) >= 6, code)
    verifie("code retrouve le vendeur", core.vendeur_par_code(DB, code.lower()) == "KOUASSI",
            str(core.vendeur_par_code(DB, code)))
    contexte = type("Ctx", (), {"args": [code]})()
    u = Update(chat=99)
    await bot_client.cmd_start(u, contexte)
    verifie("le clic rattache le chat automatiquement",
            core.vendeur_du_chat(DB, 99) == "KOUASSI", str(core.vendeur_du_chat(DB, 99)))
    verifie("il voit son espace sans rien saisir",
            "KOUASSI" in (u.message.dernier_texte or ""), (u.message.dernier_texte or "")[:100])
    contexte = type("Ctx", (), {"args": ["MAUVAIS"]})()
    u = Update(chat=98)
    await bot_client.cmd_start(u, contexte)
    verifie("code inconnu refuse", "Lien inconnu" in (u.message.dernier_texte or ""),
            (u.message.dernier_texte or "")[:80])
    verifie("aucun rattachement sur code faux", core.vendeur_du_chat(DB, 98) is None)

    print("== anti-bruteforce ==")
    autre = 42
    for _ in range(3):
        u = Update(data="auth:login", chat=autre)
        await bot_client.on_bouton(u, None)
        u = Update(texte="mauvais", chat=autre)
        await bot_client.on_texte(u, None)
    u = Update(texte=MDP, chat=autre)
    await bot_client.on_texte(u, None)
    verifie("blocage apres 3 echecs", "Trop d'essais" in (u.message.dernier_texte or "") or not auth.est_admin(DB, autre),
            str(u.message.dernier_texte))

    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if echecs == 0 else f"{echecs} echec(s)")
    return 0 if echecs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
