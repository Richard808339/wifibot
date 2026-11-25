"""Rapport des agents : une seule source, deux boutons, un verrou humain.

Un clic sur « 📄 Rapports » ne produit AUCUN envoi : il crée une demande dans la table
`approbations`. Le tableau n'est construit et envoyé qu'après un ✅ dans ⏳ Validations,
et il est calcule a ce moment-la (pas au clic) pour ne pas livrer des chiffres perimes.
"""
from __future__ import annotations

import time
from datetime import datetime

import core

COLONNES = ("AGENT", "ÉTAT", "INTRUS", "RÔLES", "RÉSEAU", "AUTRES")
LARGEURS = (19, 13, 6, 12, 12, 20)
LIMITE_MSG = 3900          # Telegram coupe a 4096 : on garde de la marge
ETATS_COURTS = {"demarrage": "démar.", "actif": "actif", "inactif": "inactif",
                "erreur": "erreur", "muet": "muet"}


def _cellule(texte: str, largeur: int) -> str:
    texte = " ".join(str(texte or "-").split())
    if len(texte) > largeur:
        coupe = texte[:largeur - 1]
        if " " in coupe:
            coupe = coupe.rsplit(" ", 1)[0]
        texte = coupe + "…"
    return texte.ljust(largeur)


def _etat(agent: dict) -> str:
    sante = str(agent.get("sante") or agent.get("etat") or "?").lower()
    court = ETATS_COURTS.get(sante, sante)
    try:
        age = int(float(agent.get("age_s") or 0))
    except (TypeError, ValueError):
        age = 0
    return f"{court} {age}s" if age else court


def _refus(events: list[dict]) -> dict[str, int]:
    """Refus d'acces sur 24 h, par origine (bot_client, portail, autre)."""
    depuis = time.time() - 86400
    comptes: dict[str, int] = {}
    for e in events or []:
        if e.get("action") != "ACCES_REFUSE" or float(e.get("ts") or 0) < depuis:
            continue
        detail = e.get("detail") or ""
        origine = ("portail" if "origine=portail" in detail
                   else "bot_client" if "origine=bot_client" in detail
                   else (e.get("bot_id") or "autre"))
        comptes[origine] = comptes.get(origine, 0) + 1
    return comptes


def _compte(db_path, table: str) -> int:
    conn = core.connect(db_path)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # nosec B608
    except Exception:
        return 0
    finally:
        conn.close()


def _codes(db_path) -> str:
    solde = core.solde_codes(db_path) or {}
    return f"d{solde.get('disponible', 0)}/v{solde.get('utilise', 0)}/x{solde.get('expire', 0)}"


def construire(db_path, moniteur) -> dict:
    """Rend {lignes, texte, genere_le} — les memes chiffres pour les deux bots."""
    agents = moniteur.agents()
    incidents = moniteur.incidents("ouvert", 20)
    try:
        abonnes = len(moniteur.subscribers())
    except Exception:
        abonnes = 0
    refus = _refus(moniteur.derniers_evenements(500))
    sessions = len(core.sessions_ouvertes(db_path))
    admin = _compte(db_path, "admins")
    vendeurs_chats = _compte(db_path, "acces_client")
    fiches = len(core.fiches_tous(db_path))
    mikrotik = next((a for a in agents if a.get("agent_id") == "mikrotik"), None)
    orchestrateur = next((a for a in agents if a.get("agent_id") == "orchestrateur"), None)

    lignes = []
    for a in agents:
        ident = a.get("agent_id") or "?"
        etat = _etat(a)
        intrus = roles = reseau = autres = "-"
        if ident == "client":
            intrus = refus.get("bot_client", 0)
            roles = f"vendeurs {vendeurs_chats}"
            autres = f"codes {_codes(db_path)}"
        elif ident == "portail":
            intrus = refus.get("portail", 0)
            roles = f"admins {admin}"
            autres = f"{fiches} fiche" + ("s" if fiches > 1 else "")
        elif ident == "surveillance":
            roles = f"abonnes {abonnes}"
            autres = f"{len(incidents)} incident" + ("s" if len(incidents) > 1 else "")
        elif ident == "mikrotik":
            # « connecte » seulement si la brique repond ; sinon on ne pretend rien.
            reseau = "connecte" if str(a.get("sante") or "").lower() == "actif" else "absent"
            autres = f"{sessions} session" + ("s" if sessions > 1 else "")
        elif ident == "orchestrateur":
            autres = ((a.get("detail") or "-").replace("(s)", "")
                      .replace(" en cours", "").strip() or "-")
        lignes.append({"agent": a.get("nom") or ident, "etat": etat, "intrus": intrus,
                       "roles": roles, "reseau": reseau, "autres": autres})

    entete = " ".join(_cellule(c, l) for c, l in zip(COLONNES, LARGEURS)).rstrip()
    corps = [entete]
    for ligne in lignes:
        corps.append(" ".join(_cellule(ligne[k], l) for k, l in
                              zip(("agent", "etat", "intrus", "roles", "reseau", "autres"),
                                  LARGEURS)).rstrip())
    texte = ("<b>📄 Rapport des agents</b>\n<pre>" + "\n".join(corps) + "</pre>\n"
             f"<i>{datetime.now().strftime('%d/%m/%Y %H:%M')} · "
             f"intrus = refus d'accès 24 h · d/v/x = codes disponibles/vendus/expirés</i>")
    if len(texte) > LIMITE_MSG:
        texte = texte[:LIMITE_MSG - 20] + "…\n</pre>"
    return {"lignes": lignes, "texte": texte,
            "genere_le": datetime.now().strftime("%d/%m/%Y %H:%M:%S")}


def demander(db_path, chat: int, origine: str, est_admin: bool) -> tuple[bool, str, int | None]:
    """Un clic = une demande. Aucun envoi, aucun calcul de rapport a ce stade."""
    if not est_admin:
        return False, "🔐 Le rapport est réservé à l'administrateur.", None
    deja = [a for a in core.approbations(db_path)
            if a.get("action") == "RAPPORT_AGENTS" and str(a.get("cible")) == str(chat)]
    if deja:
        return (False, f"⏳ Demande #{deja[0]['id']} déjà en attente : valide-la dans "
                        "⏳ Validations.", deja[0]["id"])
    ident = core.creer_approbation(db_path, "RAPPORT_AGENTS", str(chat),
                                   f"Tableau des agents demandé depuis {origine}")
    return True, (f"⏳ Demande #{ident} créée.\nRien n'est envoyé avant ton ✅ dans "
                  "⏳ Validations."), ident


def pret(db_path, ident: int) -> dict | None:
    """La demande est-elle validee et pas encore livree ? (porte du rapport)"""
    try:
        ident = int(ident)
    except (TypeError, ValueError):
        return None
    for ligne in core.approbations(db_path, "valide"):
        if ligne["id"] == ident and ligne.get("action") == "RAPPORT_AGENTS":
            if "rapport envoye" in (ligne.get("detail") or ""):
                return None
            return ligne
    return None


def livre(db_path, ident: int) -> None:
    core.marquer_rapport_livre(db_path, ident)
