"""Fiche « Mon Agent » : contenu, export markdown, et cohérence avec le code réel."""
from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import httpx  # noqa: E402

import auth  # noqa: E402
import core  # noqa: E402
import fiche_agent  # noqa: E402
import orchestrateur  # noqa: E402
import portail  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "test_fiche_agent.db"
MOT_DE_PASSE = "Fiche@Test2026"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    print("== contenu de la fiche ==")
    verifie("identité complète",
            all(fiche_agent.IDENTITE.get(c) for c in
                ("nom", "type", "role", "utilisateurs", "hebergement")))
    verifie("aucun LLM annoncé", "aucun modèle" in fiche_agent.IDENTITE["type"].lower())
    verifie("6 briques décrites", len(fiche_agent.BRIQUES) == 6, str(len(fiche_agent.BRIQUES)))
    verifie("chaque brique a un fichier existant",
            all((RACINE / b["fichier"]).exists() for b in fiche_agent.BRIQUES),
            str([b["fichier"] for b in fiche_agent.BRIQUES
                 if not (RACINE / b["fichier"]).exists()]))
    verifie("chaque brique dit ce qu'elle ne peut pas",
            all(b["ne_peut_pas"] for b in fiche_agent.BRIQUES))
    verifie("connecteurs listés", len(fiche_agent.CONNECTEURS) >= 5)
    verifie("le LLM est déclaré absent", any(c["nom"] == "Modèle de langage"
                                             and c["sens"] == "aucun"
                                             for c in fiche_agent.CONNECTEURS))
    verifie("4 rôles décrits", len(fiche_agent.ACCES) == 4, str(len(fiche_agent.ACCES)))
    verifie("règles non vides", len(fiche_agent.REGLES) >= 8)
    verifie("interdits non vides", len(fiche_agent.JAMAIS) >= 5)
    verifie("5 tests de conformité", len(fiche_agent.TESTS) == 5)
    verifie("4 archétypes positionnés", len(fiche_agent.POSITIONNEMENT) == 4)

    print("== cohérence avec le code ==")
    verifie("l'orchestrateur ne relance que 3 scripts",
            sorted(orchestrateur.SURVEILLES.values()) == ["bot_client.py", "bot_surveillance.py",
                                                          "portail.py"],
            str(orchestrateur.SURVEILLES))
    sources = ["core.py", "portail.py", "ui.py", "formulaire.py", "config.py", "monitor.py",
               "orchestrateur.py", "bot_client.py", "bot_surveillance.py", "mikrotik.py",
               "journal.py", "auth.py", "pdf_fiche.py", "agents_sante.py", "verrou.py"]
    interdits = {"shell=True": [], "os.system": [], "eval(": [], "exec(": []}
    for nom in sources:
        texte = (RACINE / nom).read_text(encoding="utf-8", errors="ignore")
        for motif in interdits:
            if motif in texte:
                interdits[motif].append(nom)
    verifie("aucun shell, aucun eval/exec dans le code",
            all(v == [] for v in interdits.values()), str(interdits))
    verifie("mikrotik est en lecture seule",
            "write" not in (RACINE / "mikrotik.py").read_text(encoding="utf-8").lower()
            or "/ip/hotspot/active/print" in (RACINE / "mikrotik.py").read_text(encoding="utf-8"))

    print("== export markdown ==")
    md = fiche_agent.en_markdown()
    verifie("commence par un titre", md.startswith("# "))
    verifie("toutes les sections", all(x in md for x in
            ("## Briques", "## Connecteurs", "## Accès par rôle", "## Règles",
             "## Ce que l'agent ne fait jamais", "## Tests de conformité",
             "## Positionnement")))
    balises = re.findall(r"</?(?:div|span|p|table|tr|td|th|ul|ol|li|a|br|b|i|em|strong|h[1-6]|"
                         r"code|pre|img|form|input|button)\b[^>]*>", md)
    verifie("aucune balise HTML", balises == [], str(balises[:3]))
    verifie("aucun secret", all(v not in md for v in
            (os.environ.get("BOT_TOKEN"), os.environ.get("PORTAL_SECRET")) if v and len(v) > 8))

    print("== pages ==")
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    portail.DB_CLIENT = DB
    portail.ADMIN_PASSWORD_HASH = auth.hacher(MOT_DE_PASSE)
    serveur = portail.servir(port=0, bind="127.0.0.1")
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{serveur.server_address[1]}"
    client = httpx.Client(base_url=base, follow_redirects=False, timeout=8)

    verifie("fiche protégée sans session", client.get("/agent").status_code == 302)
    verifie("markdown protégé sans session", client.get("/agent.md").status_code == 302)

    r = client.post("/login", data={"mot_de_passe": MOT_DE_PASSE})
    client.cookies.set("sess", r.headers.get("set-cookie", "").split("sess=")[1].split(";")[0])

    r = client.get("/agent")
    page = r.text
    verifie("fiche servie", r.status_code == 200, str(r.status_code))
    verifie("sections affichées", all(x in page for x in
            ("Briques et pouvoirs", "Connecteurs", "Accès par rôle",
             "Ce que l'agent ne fait jamais", "Positionnement")))
    verifie("lien de téléchargement", 'href="/agent.md"' in page)
    verifie("verdicts honnêtes", "non" in page and "partiel" in page)
    verifie("aucun secret dans la page", all(v not in page for v in
            (os.environ.get("BOT_TOKEN"), os.environ.get("SURVEILLANCE_TOKEN")) if v and len(v) > 8))

    r = client.get("/agent.md")
    verifie("markdown téléchargeable", r.status_code == 200
            and "markdown" in r.headers.get("content-type", ""), str(r.status_code))
    verifie("pièce jointe nommée", "fiche-agent.md" in r.headers.get("content-disposition", ""))
    verifie("contenu identique à l'export", r.text.strip() == md.strip())

    serveur.shutdown()
    DB.unlink(missing_ok=True)
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
