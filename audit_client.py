"""Audit de non-fuite côté client — lecture seule, aucun correctif automatique.

But : rejouer, sur les VRAIES pages client, les contrôles déjà couverts par les tests, et
produire un rapport lisible. Le module ne modifie rien : il rend les pages en mémoire et
cherche des marqueurs internes (V/A/M, agents, liens d'administration) ou les données d'un
autre client.

Le module de portail est INJECTÉ (`portail`) : ce fichier n'importe rien de lourd, donc il
peut être utilisé par le portail, par le bot ou par un test sans demarrer de serveur.
"""
from __future__ import annotations

import unicodedata

import core

# Ce qui ne doit JAMAIS apparaître sur une page client (comparaison sans accents ni casse).
# Attention aux faux positifs : « numéro de tablette » figure dans la phrase qui explique
# justement qu'il n'apparaît pas — on ne le cherche donc pas comme marqueur.
MARQUEURS_INTERDITS = (
    "v/a/m",
    "total manquant",
    "total vendu (",
    "total avancé (",
    "orchestrateur",
    "agent_id",
    "agent portail",
    "agent mikrotik",
    "href=\"/dashboard\"",
    "href=\"/comptes\"",
    "href=\"/conformite\"",
    "href=\"/service/",
    "href=\"/audit\"",
)


def _plat(texte: str) -> str:
    """Forme comparable : minuscules, sans accents (un marqueur ne doit pas passer en Unicode)."""
    sans = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    return sans.lower()


def pages_client(portail, service: dict, wifi: str) -> dict[str, str]:
    """Les quatre pages que voit un client, rendues en mémoire (aucune requête réseau)."""
    pages = {}
    try:
        pages["lien du client (/s/<code>)"] = portail.page_service(service).decode()
    except Exception as exc:                      # une page cassée est une anomalie, pas un crash
        pages["lien du client (/s/<code>)"] = f"__ERREUR__ {type(exc).__name__}"
    try:
        pages["annuaire des vendeurs"] = portail.page_vendeurs_service(
            service, f"/s/{service['code']}").decode()
    except Exception as exc:
        pages["annuaire des vendeurs"] = f"__ERREUR__ {type(exc).__name__}"
    try:
        pages["ma plateforme (/mon-espace)"] = portail.page_mon_espace(
            portail.resume_client(wifi)).decode()
    except Exception as exc:
        pages["ma plateforme (/mon-espace)"] = f"__ERREUR__ {type(exc).__name__}"
    try:
        pages["mes tickets (/mes-tickets)"] = portail.page_mes_tickets(
            wifi, core.tickets_du_client(portail.DB_CLIENT, wifi),
            core.compte_tickets_client(portail.DB_CLIENT, wifi)).decode()
    except Exception as exc:
        pages["mes tickets (/mes-tickets)"] = f"__ERREUR__ {type(exc).__name__}"
    return pages


def analyser_page(nom: str, html: str, interdits=MARQUEURS_INTERDITS,
                  fuites: list[str] | None = None) -> list[dict]:
    """Cherche les marqueurs internes et les données d'autres clients dans une page."""
    anomalies = []
    plat = _plat(html)
    if plat.startswith("__erreur__"):
        return [{"page": nom, "type": "page_en_erreur", "detail": html.replace("__ERREUR__ ", "")}]
    for marqueur in interdits:
        if _plat(marqueur) in plat:
            anomalies.append({"page": nom, "type": "marqueur_interne", "detail": marqueur})
    for fuite in fuites or []:
        if _plat(fuite) and _plat(fuite) in plat:
            anomalies.append({"page": nom, "type": "donnee_autre_client", "detail": fuite})
    return anomalies


def auditer_pages(portail, db_path) -> dict:
    """Audit complet : chaque client, ses quatre pages, ses marqueurs et les fuites croisées."""
    portail.DB_CLIENT = db_path
    services = core.services(db_path)
    clients = [c["wifi"] for c in core.clients(db_path)]
    rapport = {"clients": [], "anomalies": [], "pages_verifiees": 0, "clients_verifies": 0}
    for service in services:
        wifi = service["wifi"]
        if not wifi:
            continue
        # les données qui ne doivent jamais apparaître : les autres clients
        fuites = [autre for autre in clients if autre and autre != wifi]
        fuites += [s["code"] for s in services if s["wifi"] != wifi]
        pages = pages_client(portail, service, wifi)
        anomalies = []
        for nom_page, html in pages.items():
            rapport["pages_verifiees"] += 1
            anomalies += analyser_page(f"{wifi} · {nom_page}", html, fuites=fuites)
        rapport["clients_verifies"] += 1
        rapport["clients"].append({"nom_wifi": wifi, "pages": len(pages),
                                   "statut": "ok" if not anomalies else "anomalie",
                                   "anomalies": anomalies})
        rapport["anomalies"] += anomalies
    return rapport


def auditer_isolation(db_path) -> list[dict]:
    """Invariants de données : rien qui rattache un élément au mauvais client."""
    anomalies = []
    conn = core.connect(db_path)
    try:
        connus = {r["nom_wifi"] for r in conn.execute("SELECT nom_wifi FROM clients_wifi")}
        for r in conn.execute("SELECT nom, wifi FROM vendeurs WHERE TRIM(COALESCE(wifi, '')) <> ''"):
            if r["wifi"] not in connus:
                anomalies.append({"type": "vendeur_wifi_inconnu",
                                  "detail": f"{r['nom']} → {r['wifi']}"})
        for r in conn.execute("SELECT code, client_wifi FROM tickets "
                              "WHERE TRIM(COALESCE(client_wifi, '')) <> ''"):
            if r["client_wifi"] not in connus:
                anomalies.append({"type": "ticket_client_inconnu",
                                  "detail": f"{r['code']} → {r['client_wifi']}"})
        for r in conn.execute("SELECT nom_wifi FROM comptes_client"):
            if r["nom_wifi"] not in connus:
                anomalies.append({"type": "compte_sans_client", "detail": r["nom_wifi"]})
        codes = {}
        for service in core.services(db_path):
            codes.setdefault(service["code"], []).append(service["wifi"])
        for code, wifis in codes.items():
            if len(set(wifis)) > 1:
                anomalies.append({"type": "code_service_partage",
                                  "detail": f"{code} → {', '.join(sorted(set(wifis)))}"})
    finally:
        conn.close()
    return anomalies


def auditer_acces(services, port: int, delai: float = 3.0,
                  chemins: list[str] | None = None) -> list[dict] | None:
    """Sans session client, chaque page client doit répondre 302 — jamais 200.

    Requête sur la boucle locale, uniquement des GET. Renvoie None si le portail ne répond
    pas : « non vérifié » est une information, un faux « propre » ne l'est pas.
    """
    import httpx
    base = f"http://127.0.0.1:{int(port)}"
    anomalies = []
    for service in services:
        for chemin in (chemins or (f"/s/{service['code']}", f"/s/{service['code']}/vendeurs",
                                   "/mes-tickets")):
            try:
                r = httpx.get(base + chemin, timeout=delai, follow_redirects=False)
            except Exception:
                return None
            if r.status_code not in (301, 302, 303, 307, 401, 403):
                anomalies.append({"type": "acces_non_protege",
                                  "detail": f"{chemin} → {r.status_code}"})
    return anomalies


def resume(rapport: dict, isolation: list[dict] | None = None,
           acces: list[dict] | None = None) -> dict:
    """Chiffres du rapport, pour l'affichage (page portail et message du bot).

    `acces=None` signifie « sonde impossible » : le statut devient `partiel`, jamais `ok`.
    """
    anomalies = rapport.get("anomalies", []) + list(isolation or []) + list(acces or [])
    if anomalies:
        statut = "anomalie"
    elif acces is None:
        statut = "partiel"
    else:
        statut = "ok"
    return {"clients": rapport.get("clients_verifies", 0),
            "pages": rapport.get("pages_verifiees", 0),
            "anomalies": len(anomalies),
            "statut": statut,
            "detail": anomalies}
