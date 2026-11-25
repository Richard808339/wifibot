"""Service de surveillance (le "port") : HTTP sur config.PORT.

Endpoints
  GET  /health                     -> {"ok": true}
  GET  /bots                       -> liste des bots + etat en ligne/hors ligne
  GET  /etat?zone=...              -> etat d'une zone, lu dans la base client (lecture seule)
  POST /register  {bot_id, name}   -> enregistre un bot client
  POST /heartbeat {bot_id, ...}    -> battement de coeur (toutes les 60 s)
  GET  /                           -> tableau de bord HTML minimal

Lancement :  .venv\\Scripts\\python.exe monitor.py
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import config
import journal
import verrou

DB = config.DB_MONITOR

# Instant de demarrage du service. Un battement anterieur a cet instant a ete ecrit par
# la session precedente : il ne prouve rien sur l'etat actuel de la brique.
DEMARRE_A = time.time()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = connect()
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS bots (
            bot_id TEXT PRIMARY KEY, name TEXT, last_seen REAL DEFAULT 0,
            vendeurs INTEGER DEFAULT 0, tickets INTEGER DEFAULT 0,
            dette REAL DEFAULT 0, encaisse REAL DEFAULT 0)""")
        conn.execute("CREATE TABLE IF NOT EXISTS subscribers (chat_id INTEGER PRIMARY KEY)")
        conn.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, bot_id TEXT,
            action TEXT, vendeur TEXT, montant REAL, detail TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS agents (
            agent_id TEXT PRIMARY KEY, nom TEXT, etat TEXT DEFAULT 'actif',
            dernier_ts REAL DEFAULT 0, detail TEXT)""")
        # memoire des incidents : une ligne par cause + cible, jamais purgee
        conn.execute("""CREATE TABLE IF NOT EXISTS incidents (
            cle TEXT PRIMARY KEY, cause TEXT, severite TEXT, cible TEXT, preuve TEXT,
            premiere_ts REAL, derniere_ts REAL, occurrences INTEGER DEFAULT 1,
            statut TEXT DEFAULT 'ouvert', ferme_ts REAL, cloture_ts REAL,
            notifies INTEGER DEFAULT 0)""")
        # budget d'actions : compteur glissant par cle (alerte, chat, agent...)
        conn.execute("""CREATE TABLE IF NOT EXISTS budget (
            cle TEXT PRIMARY KEY, compte INTEGER DEFAULT 0, debut_ts REAL, maj_ts REAL)""")
    conn.close()


# ------------------------------------------------------------- incidents ---
DUREE_SILENCE = 86400      # une cloture manuelle fait taire la cause pendant 24 h
_RANGS = {"haute": 0, "moyenne": 1, "basse": 2}


def incident_upsert(cle: str, cause: str, severite: str, cible: str, preuve: str,
                    maintenant: float | None = None) -> dict:
    """Fusionne un incident : nouvelle occurrence, reouverture ou silence.

    Renvoie {nouveau, escalade, occurrences, statut, premiere_ts} pour decider s'il
    faut prevenir -- c'est la memoire qui evite le doublon d'alerte.
    """
    now = time.time() if maintenant is None else maintenant
    conn = connect()
    try:
        ligne = conn.execute("SELECT * FROM incidents WHERE cle = ?", (cle,)).fetchone()
        if not ligne:
            with conn:
                conn.execute("INSERT INTO incidents (cle, cause, severite, cible, preuve, "
                             "premiere_ts, derniere_ts, occurrences, statut) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'ouvert')",
                             (cle, cause, severite, cible, preuve, now, now))
            return {"cle": cle, "nouveau": True, "escalade": False, "occurrences": 1,
                    "statut": "ouvert", "premiere_ts": now}
        ancien = dict(ligne)
        silence = (ancien["statut"] == "clos"
                   and (now - (ancien["derniere_ts"] or 0)) > DUREE_SILENCE)
        rouvrir = ancien["statut"] == "ferme" or silence
        escalade = (_RANGS.get(severite, 9) < _RANGS.get(ancien.get("severite") or "", 9)
                    and ancien["statut"] == "ouvert")
        with conn:
            conn.execute("UPDATE incidents SET cause = ?, severite = ?, cible = ?, preuve = ?, "
                         "derniere_ts = ?, occurrences = occurrences + 1, "
                         "statut = CASE WHEN ? THEN 'ouvert' ELSE statut END, "
                         "ferme_ts = CASE WHEN ? THEN NULL ELSE ferme_ts END "
                         "WHERE cle = ?",
                         (cause, severite, cible, preuve, now, rouvrir, rouvrir, cle))
        return {"cle": cle, "nouveau": rouvrir, "escalade": escalade,
                "occurrences": int(ancien["occurrences"]) + 1,
                "statut": "ouvert" if rouvrir else ancien["statut"],
                "premiere_ts": ancien["premiere_ts"]}
    finally:
        conn.close()


def incidents(statut: str = "ouvert", limite: int = 20) -> list[dict]:
    conn = connect()
    try:
        if statut == "tout":
            rows = conn.execute("SELECT * FROM incidents ORDER BY derniere_ts DESC LIMIT ?",
                                (limite,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM incidents WHERE statut = ? "
                                "ORDER BY derniere_ts DESC LIMIT ?", (statut, limite)).fetchall()
    finally:
        conn.close()
    now = time.time()
    out = []
    for r in rows:
        d = dict(r)
        d["age_s"] = int(now - (d["derniere_ts"] or now))
        out.append(d)
    return out


def incident(cle: str) -> dict | None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM incidents WHERE cle = ?", (cle,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    d = dict(row)
    d["age_s"] = int(time.time() - (d["derniere_ts"] or time.time()))
    return d


def incidents_historique(limite: int = 10) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM incidents WHERE statut IN ('ferme', 'clos') "
                            "ORDER BY derniere_ts DESC LIMIT ?", (limite,)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def incident_cloturer(cle: str, par: str = "") -> bool:
    conn = connect()
    try:
        with conn:
            cur = conn.execute("UPDATE incidents SET statut = 'clos', cloture_ts = ? "
                               "WHERE cle = ? AND statut = 'ouvert'", (time.time(), cle))
        return cur.rowcount > 0
    finally:
        conn.close()


def incidents_fermer_absents(cles_actives: list[str], delai: float = 180,
                             maintenant: float | None = None) -> int:
    """Un incident plus observe depuis `delai` passe en 'ferme' (il reste en memoire)."""
    now = time.time() if maintenant is None else maintenant
    conn = connect()
    try:
        with conn:
            if cles_actives:
                marques = ",".join("?" * len(cles_actives))
                cur = conn.execute(
                    "UPDATE incidents SET statut = 'ferme', ferme_ts = ? "  # nosec B608
                    f"WHERE statut = 'ouvert' AND derniere_ts < ? AND cle NOT IN ({marques})",
                    (now, now - delai, *cles_actives))
            else:
                cur = conn.execute(
                    "UPDATE incidents SET statut = 'ferme', ferme_ts = ? "
                    "WHERE statut = 'ouvert' AND derniere_ts < ?", (now, now - delai))
        return cur.rowcount
    finally:
        conn.close()


# ---------------------------------------------------------------- budget ---
def budget_autoriser(cle: str, maximum: int = 3, fenetre: float = 86400,
                     maintenant: float | None = None) -> bool:
    """Compteur glissant par cle : au-dela de `maximum` actions par `fenetre`, refus.

    Sert a plafonner les alertes d'un incident et le nombre de messages par abonne,
    pour qu'une panne longue ne transforme pas la surveillance en robinet a spam.
    """
    now = time.time() if maintenant is None else maintenant
    conn = connect()
    try:
        with conn:
            ligne = conn.execute("SELECT compte, debut_ts FROM budget WHERE cle = ?",
                                 (cle,)).fetchone()
            if not ligne or not ligne["debut_ts"] or (now - ligne["debut_ts"]) > fenetre:
                conn.execute("INSERT INTO budget (cle, compte, debut_ts, maj_ts) "
                             "VALUES (?, 1, ?, ?) ON CONFLICT(cle) DO UPDATE SET "
                             "compte = 1, debut_ts = ?, maj_ts = ?",
                             (cle, now, now, now, now))
                return True
            if int(ligne["compte"]) >= maximum:
                conn.execute("UPDATE budget SET maj_ts = ? WHERE cle = ?", (now, cle))
                return False
            conn.execute("UPDATE budget SET compte = compte + 1, maj_ts = ? WHERE cle = ?",
                         (now, cle))
            return True
    finally:
        conn.close()


def budget_etat() -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM budget ORDER BY maj_ts DESC").fetchall()
    finally:
        conn.close()
    now = time.time()
    return [{**dict(r), "age_s": int(now - (r["maj_ts"] or now))} for r in rows]



def upsert_agent(agent_id: str, nom: str = "", etat: str = "actif", detail: str = "") -> None:
    """Battement d'un agent (client, tarifs, mikrotik, localisation, orchestrateur...)."""
    conn = connect()
    with conn:
        conn.execute("INSERT OR IGNORE INTO agents (agent_id, nom) VALUES (?, ?)",
                     (agent_id, nom or agent_id))
        conn.execute("UPDATE agents SET nom = COALESCE(NULLIF(?, ''), nom), etat = ?, "
                     "dernier_ts = ?, detail = ? WHERE agent_id = ?",
                     (nom or "", etat, time.time(), detail or "", agent_id))
    conn.close()


def agents() -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM agents ORDER BY nom").fetchall()
    conn.close()
    maintenant = time.time()
    resultat = []
    for ligne in rows:
        d = dict(ligne)
        age = maintenant - (d["dernier_ts"] or 0)
        d["age_s"] = int(age) if d["dernier_ts"] else None
        d["en_ligne"] = bool(d["dernier_ts"]) and age < config.OFFLINE_AFTER_SECONDS
        # battement herite de la session precedente : la brique n'a pas encore eu la
        # parole depuis le demarrage, on attend la fin de la grace avant de conclure.
        d["demarrage"] = (bool(d["dernier_ts"]) and d["dernier_ts"] < DEMARRE_A
                          and (maintenant - DEMARRE_A) < config.GRACE_DEMARRAGE)
        if d["demarrage"]:
            d["sante"] = "demarrage"
        elif not d["en_ligne"]:
            d["sante"] = "inactif"
        else:
            d["sante"] = d["etat"] if d["etat"] in ("actif", "inactif", "erreur") else "actif"
        resultat.append(d)
    return resultat


def upsert_bot(bot_id: str, name: str, **stats) -> None:
    conn = connect()
    with conn:
        conn.execute("INSERT OR IGNORE INTO bots (bot_id, name) VALUES (?, ?)", (bot_id, name or bot_id))
        # un battement sans nom ne doit pas effacer le nom deja connu
        conn.execute("UPDATE bots SET name = COALESCE(NULLIF(?, ''), name), last_seen = ?, vendeurs = ?, "
                     "tickets = ?, dette = ?, encaisse = ? WHERE bot_id = ?",
                     (name or "", time.time(), int(stats.get("vendeurs", 0)), int(stats.get("tickets", 0)),
                      float(stats.get("dette", 0)), float(stats.get("encaisse", 0)), bot_id))
    conn.close()


def bots() -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM bots ORDER BY name").fetchall()
    conn.close()
    now = time.time()
    out = []
    for r in rows:
        d = dict(r)
        age = now - (d["last_seen"] or 0)
        d["age_s"] = int(age) if d["last_seen"] else None
        d["online"] = bool(d["last_seen"]) and age < config.OFFLINE_AFTER_SECONDS
        d["demarrage"] = (bool(d["last_seen"]) and d["last_seen"] < DEMARRE_A
                          and (now - DEMARRE_A) < config.GRACE_DEMARRAGE)
        out.append(d)
    return out


def subscribers() -> list[int]:
    conn = connect()
    rows = conn.execute("SELECT chat_id FROM subscribers").fetchall()
    conn.close()
    return [r["chat_id"] for r in rows]


def abonner(chat_id: int) -> None:
    conn = connect()
    with conn:
        conn.execute("INSERT OR IGNORE INTO subscribers (chat_id) VALUES (?)", (chat_id,))
    conn.close()


def ajouter_evenement(bot_id: str, action: str, vendeur: str = "", montant: float = 0.0,
                      detail: str = "") -> int:
    conn = connect()
    with conn:
        cur = conn.execute("INSERT INTO events (ts, bot_id, action, vendeur, montant, detail) "
                           "VALUES (?, ?, ?, ?, ?, ?)",
                           (time.time(), bot_id, action, vendeur, float(montant or 0), detail))
        identifiant = cur.lastrowid
    conn.close()
    return int(identifiant)


def evenements(depuis: int = 0, limite: int = 50) -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT id, ts, bot_id, action, vendeur, montant, detail FROM events "
                        "WHERE id > ? ORDER BY id LIMIT ?", (depuis, limite)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def derniers_evenements(limite: int = 500) -> list[dict]:
    """Les plus recents, rendus du plus ancien au plus recent (pour la correlation)."""
    conn = connect()
    rows = conn.execute("SELECT id, ts, bot_id, action, vendeur, montant, detail FROM events "
                        "ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


# ------------------------------------------- lecture d'etat (briques) ---
# Les briques publient sur le bus sans jamais pouvoir DEMANDER : /event est un
# sens unique. /etat apporte la reponse manquante -- l'etat d'une zone, calcule
# au moment de l'appel dans la base client, sans cache ni table nouvelle.
# Lecture seule : aucune brique n'y gagne de droit d'ecriture.
FENETRES_ETAT = (2, 5, 30)


def _core():
    """Import tardif : /health et /events repondent encore si core.py ou la base
    client est casse. Une brique doit voir « etat indisponible », pas un service muet."""
    import core
    return core


def etat_mikrotik() -> dict:
    """Etat du routeur, lu sur le dernier battement de l'agent mikrotik.

    MikroTik est un routeur GLOBAL (une seule adresse) : cet etat vaut pour toutes
    les zones, il n'est donc pas repete par service.
    """
    if not config.MIKROTIK_HOST:
        return {"etat": "NON CONFIGURE", "age_s": None, "dernier_ts": None}
    for ligne in agents():
        if ligne["agent_id"] == "mikrotik":
            if ligne["sante"] == "demarrage":
                etat = "DEMARRAGE"
            elif ligne["en_ligne"]:
                etat = "ACTIF"
            else:
                etat = "HORS-LIGNE"
            return {"etat": etat, "age_s": ligne["age_s"], "dernier_ts": ligne["dernier_ts"]}
    return {"etat": "INCONNU", "age_s": None, "dernier_ts": None}


def _fenetres(core, db_path, noms: list[str]) -> dict:
    """2/5/30 jours pour ces vendeurs. Sans vendeur : des zeros, jamais le total global.

    `totaux_fenetre` sans liste de noms additionne TOUS les vendeurs : sur un service
    declare mais encore vide, cela afficherait le chiffre d'une autre zone.
    """
    if not noms:
        return {str(j): {"jours": j, "vendu": 0.0, "tickets": 0, "avance": 0.0,
                         "manquant": 0.0} for j in FENETRES_ETAT}
    return {str(j): core.totaux_fenetre(db_path, j, noms) for j in FENETRES_ETAT}


def _totaux_services(services: list[dict]) -> dict:
    """Addition des fenetres ; le manquant est recalcule APRES addition (meme fenetre)."""
    total = {}
    for j in FENETRES_ETAT:
        cle = str(j)
        vendu = sum(s["fenetres"][cle]["vendu"] for s in services)
        avance = sum(s["fenetres"][cle]["avance"] for s in services)
        tickets = sum(s["fenetres"][cle]["tickets"] for s in services)
        total[cle] = {"jours": j, "vendu": vendu, "avance": avance, "tickets": tickets,
                      "manquant": max(0.0, vendu - avance)}
    return total


def etat_zone(zone: str = "", db_path=None) -> dict:
    """Etat d'une zone (ou de toutes si `zone` est vide), lisible par les briques.

    La correspondance est celle de `core.clients_par_zone` : forme neutralisee, donc
    « Soubre », « Soubré » et « SOUBRE » se ressemblent. Une zone inconnue rend
    `trouve: False` avec des zeros -- ce n'est pas une erreur.

    `ok: False` signifie « base client illisible » (fichier absent, table manquante,
    base verrouillee) : la reponse le dit au lieu de lever.
    """
    core = _core()
    base = db_path or config.DB_CLIENT
    motif = core.slugifier(zone or "", 40)
    try:
        services = core.services(base)
    except Exception as exc:          # base absente, table manquante, base verrouillee
        return {"ok": False, "ts": int(time.time()), "zone": zone or "",
                "erreur": f"lecture base client impossible : {type(exc).__name__}: {exc}"}
    if motif:
        services = [s for s in services
                    if motif in core.slugifier(s.get("zone") or "", 40)
                    or motif in core.slugifier(s.get("wifi") or "", 40)
                    or motif in core.slugifier(s.get("libelle") or "", 60)]
    rendus = []
    for service in services:
        noms = [v["nom"] for v in service.get("vendeurs") or []]
        rendus.append({"wifi": service.get("wifi") or "",
                       "zone": service.get("zone") or "",
                       "code": service.get("code") or "",
                       "slug": service.get("slug") or "",
                       "declare": bool(service.get("declare")),
                       "vendeurs": noms,
                       "fenetres": _fenetres(core, base, noms)})
    return {"ok": True, "ts": int(time.time()), "zone": zone or "",
            "trouve": bool(rendus), "fenetres": list(FENETRES_ETAT),
            "services": rendus, "totaux": _totaux_services(rendus),
            "mikrotik": etat_mikrotik()}


class Handler(BaseHTTPRequestHandler):
    server_version = "WifiMonitor/1.0"

    def _json(self, code: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _corps(self) -> dict:
        taille = int(self.headers.get("Content-Length") or 0)
        if not taille:
            return {}
        try:
            return json.loads(self.rfile.read(taille).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self) -> None:
        if self.path.startswith("/events"):
            depuis = 0
            if "since=" in self.path:
                try:
                    depuis = int(self.path.split("since=")[1].split("&")[0])
                except ValueError:
                    depuis = 0
            return self._json(200, {"events": evenements(depuis)})
        if self.path.startswith("/etat"):
            query = parse_qs(urlparse(self.path).query)
            zone = (query.get("zone") or [""])[0]
            payload = etat_zone(zone)
            return self._json(200 if payload.get("ok") else 503, payload)
        if self.path.startswith("/incidents"):
            statut = "ouvert"
            if "statut=" in self.path:
                statut = self.path.split("statut=")[1].split("&")[0]
            return self._json(200, {"incidents": incidents(statut),
                                    "budget": budget_etat()})
        if self.path == "/health":
            return self._json(200, {"ok": True, "bots": len(bots())})
        if self.path == "/bots":
            return self._json(200, {"bots": bots()})
        if self.path == "/agents":
            return self._json(200, {"agents": agents()})
        if self.path == "/":
            lignes = "".join(
                f"<tr><td>{b['name']}</td><td>{'🟢 en ligne' if b['online'] else '🔴 hors ligne'}</td>"
                f"<td>{b['vendeurs']}</td><td>{b['tickets']}</td><td>{b['dette']:.0f} F</td>"
                f"<td>{(str(b['age_s']) + ' s') if b['age_s'] is not None else 'jamais'}</td></tr>"
                for b in bots())
            html = f"""<!doctype html><meta charset="utf-8"><title>Surveillance bots</title>
<style>body{{font-family:system-ui;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #ccc;padding:.4rem .8rem}}</style>
<h1>Surveillance des bots clients</h1>
<table><tr><th>Bot</th><th>Etat</th><th>Vendeurs</th><th>Tickets</th><th>Dette</th><th>Dernier contact</th></tr>
{lignes or '<tr><td colspan=6>Aucun bot enregistré</td></tr>'}</table>"""
            body = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        self._json(404, {"error": "inconnu"})

    def do_POST(self) -> None:
        data = self._corps()
        if self.path == "/register":
            bot_id = str(data.get("bot_id") or "").strip()
            if not bot_id:
                return self._json(400, {"error": "bot_id manquant"})
            upsert_bot(bot_id, str(data.get("name") or bot_id))
            return self._json(200, {"ok": True})
        if self.path == "/heartbeat":
            bot_id = str(data.get("bot_id") or "").strip()
            if not bot_id:
                return self._json(400, {"error": "bot_id manquant"})
            upsert_bot(bot_id, str(data.get("name") or ""),
                       vendeurs=data.get("vendeurs", 0), tickets=data.get("tickets", 0),
                       dette=data.get("dette", 0), encaisse=data.get("encaisse", 0))
            return self._json(200, {"ok": True})
        if self.path == "/agent":
            agent_id = str(data.get("agent_id") or "").strip()
            if not agent_id:
                return self._json(400, {"error": "agent_id manquant"})
            upsert_agent(agent_id, str(data.get("nom") or ""), str(data.get("etat") or "actif"),
                         str(data.get("detail") or ""))
            return self._json(200, {"ok": True})
        if self.path == "/event":
            bot_id = str(data.get("bot_id") or "").strip()
            action = str(data.get("action") or "").strip()
            if not (bot_id and action):
                return self._json(400, {"error": "bot_id et action requis"})
            identifiant = ajouter_evenement(bot_id, action, str(data.get("vendeur") or ""),
                                            data.get("montant", 0), str(data.get("detail") or ""))
            return self._json(200, {"ok": True, "id": identifiant})
        self._json(404, {"error": "inconnu"})

    def log_message(self, fmt: str, *args) -> None:
        pass


def main() -> None:
    journal.configurer("monitor")      # sans cela, une panne du service ne laisse aucune trace
    init_db()
    # Une seule instance : deux moniteurs ecouteraient le meme port (SO_REUSEADDR le
    # permet sous Windows) et ecriraient dans la meme base en concurrence.
    cadenas = verrou.prendre_verrou(config.BASE / "monitor.lock")
    try:
        serveur = ThreadingHTTPServer((config.BIND, config.PORT), Handler)
        logging.getLogger("wifi.monitor").info(
            "service de surveillance en écoute sur http://%s:%s/", config.BIND, config.PORT)
        serveur.serve_forever()
    finally:
        verrou.liberer(cadenas)


if __name__ == "__main__":
    main()
