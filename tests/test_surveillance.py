"""Formulaire vendeur dans le bot de SURVEILLANCE (memes cases, meme base).

    .venv\\Scripts\\python.exe tests\\test_surveillance.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ["WIFIBOT_LOG_DIR"] = str(Path(__file__).resolve().parent / "_journaux_tests")

import config      # noqa: E402
import core        # noqa: E402
import monitor     # noqa: E402
import bot_surveillance as surv  # noqa: E402

DB_CLIENT = RACINE / "test_surv_client.db"
DB_MONITOR = RACINE / "test_surv_monitor.db"
config.DB_CLIENT = DB_CLIENT
config.DB_MONITOR = DB_MONITOR
config.AUTH_REQUISE = False      # l authentification a sa propre suite : test_auth.py
monitor.DB = DB_MONITOR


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
        self.dernier_texte, self.dernier_clavier = None, None

    async def reply_text(self, texte, reply_markup=None, parse_mode=None):
        self.dernier_texte, self.dernier_clavier = texte, reply_markup


class Update:
    def __init__(self, data=None, texte=None):
        self.callback_query = Query(data) if data else None
        self.message = Message(texte)
        self.effective_chat = type("C", (), {"id": 7})()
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

    for f in (DB_CLIENT, DB_MONITOR):
        f.unlink(missing_ok=True)
    core.init_db(DB_CLIENT)
    monitor.init_db()

    print("== menu surveillance ==")
    u = Update()
    await surv.cmd_start(u, None)
    verifie("bouton Nouveau vendeur present", "v:new" in boutons(u.message.dernier_clavier), str(boutons(u.message.dernier_clavier)))

    print("== formulaire cote surveillance ==")
    u = Update(data="v:new")
    await surv.on_bouton(u, None)
    q = u.callback_query
    verifie("formulaire en cases", "NOUVEAU VENDEUR" in q.dernier_texte and "⬜" in q.dernier_texte, q.dernier_texte)
    verifie("trois actions", {"f:save", "f:edit", "f:del"} <= set(boutons(q.dernier_clavier)), str(boutons(q.dernier_clavier)))

    u = Update(data="f:edit")
    await surv.on_bouton(u, None)
    verifie("selecteur de cases", "f:set:nom" in boutons(u.callback_query.dernier_clavier))

    # saisie directe du nom (sans passer par le selecteur)
    u = Update(texte="kouassi")
    await surv.on_texte(u, None)
    verifie("nom saisi directement", "KOUASSI" in u.message.dernier_texte and "✅" in u.message.dernier_texte,
            u.message.dernier_texte)

    for champ, valeur in (("prenom", "alain"), ("telephone", "0707 070 707"),
                          ("email", "kouassi@exemple.com"), ("zone", "cocody")):
        u = Update(data=f"f:set:{champ}")
        await surv.on_bouton(u, None)
        u = Update(texte=valeur)
        await surv.on_texte(u, None)
        if champ == "zone":
            verifie("case Zone remplie", "COCODY" in u.message.dernier_texte, u.message.dernier_texte)

    u = Update(data="f:save")
    await surv.on_bouton(u, None)
    q = u.callback_query
    verifie("enregistrement cote surveillance", "KOUASSI" in (q.dernier_texte or "")
            and "enregistre" in (q.dernier_texte or ""), q.dernier_texte)

    fiche = core.fiche_vendeur(DB_CLIENT, "KOUASSI")
    verifie("vendeur present dans la base du bot client",
            fiche["prenom"] == "ALAIN" and fiche["telephone"] == "0707070707"
            and fiche["email"] == "kouassi@exemple.com" and fiche["zone"] == "COCODY", str(fiche))

    evts = monitor.evenements(0)
    verifie("evenement ecrit par la surveillance",
            any(e["action"] == "VENDEUR_CREE" and e["vendeur"] == "KOUASSI" for e in evts), str(evts))
    verifie("evenement avec telephone",
            any("tel=0707070707" in (e["detail"] or "") for e in evts), str(evts))

    print("== liste et fiche ==")
    u = Update(data="v:list")
    await surv.on_bouton(u, None)
    verifie("liste des vendeurs", "v:card:KOUASSI" in boutons(u.callback_query.dernier_clavier),
            str(boutons(u.callback_query.dernier_clavier)))

    u = Update(data="v:card:KOUASSI")
    await surv.on_bouton(u, None)
    fiche_txt = u.callback_query.dernier_texte or ""
    verifie("fiche surveillance : client + bot + IP",
            "CLIENT :" in fiche_txt and "@" in fiche_txt and "IP :" in fiche_txt, fiche_txt[:160])
    verifie("fiche : tickets et pertes par periode",
            "Tickets vendus" in fiche_txt and "Pertes" in fiche_txt, fiche_txt[:160])
    verifie("fiche : horodatage en fin", fiche_txt.strip().splitlines()[-1].startswith("🕓"), fiche_txt[-60:])

    print("== delegation metier (menus du bot client) ==")
    u = Update(data="v:menu")
    await surv.on_bouton(u, None)
    verifie("menu Vendeurs delegue", "Vendeurs" in (u.callback_query.dernier_texte or ""),
            u.callback_query.dernier_texte)
    u = Update(data="b:global")
    await surv.on_bouton(u, None)
    verifie("bilan delegue", "Bilan" in (u.callback_query.dernier_texte or ""),
            (u.callback_query.dernier_texte or "")[:80])
    u = Update(data="c:menu")
    await surv.on_bouton(u, None)
    verifie("tarifs delegues", "Coûts des tickets" in (u.callback_query.dernier_texte or ""),
            (u.callback_query.dernier_texte or "")[:80])

    print("== listes et fiches vendeurs : administrateur seulement ==")
    anciens = (config.AUTH_REQUISE, config.ADMIN_IDS)
    config.AUTH_REQUISE, config.ADMIN_IDS = True, []
    try:
        u = Update(data="v:list")
        await surv.on_bouton(u, None)
        q = u.callback_query
        texte = (q.dernier_texte if q else "") or ""
        verifie("liste refusee sans admin", "administrateur" in texte
                and not any(b and b.startswith("v:card:") for b in boutons(q.dernier_clavier if q else None)),
                texte[:120])
        u = Update(data="v:card:KOUASSI")
        await surv.on_bouton(u, None)
        q = u.callback_query
        texte = (q.dernier_texte if q else "") or ""
        verifie("fiche refusee sans admin", "administrateur" in texte and "Tickets vendus" not in texte,
                texte[:160])
    finally:
        config.AUTH_REQUISE, config.ADMIN_IDS = anciens

    for f in (DB_CLIENT, DB_MONITOR):
        f.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if echecs == 0 else f"{echecs} echec(s)")
    return 0 if echecs == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
