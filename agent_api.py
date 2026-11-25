"""Appels du bot de surveillance a l'API du portail — jamais la base directement.

Chaque commande d'agent passe par un jeton nomme et borne :
  - `rang` et `zones` : lecture du perimetre ;
  - `reinitialiser`   : cree un lien a usage unique de 15 minutes.

Aucune fonction de ce module n'ouvre la session d'un client, n'affiche un mot de passe
ni n'en fabrique un. Le lien rendu est transmis par l'administrateur au client.
"""
from __future__ import annotations

import httpx

import config

DELAI = 8.0


class ErreurAgent(RuntimeError):
    """Portail injoignable, jeton refuse, droit absent ou reponse invalide."""


def _base() -> str:
    # PORTAL_API_URL (boucle locale par défaut), pas PORTAL_URL : ce dernier sert les
    # liens envoyés aux clients et peut pointer une IP LAN qui a changé.
    return (getattr(config, "PORTAL_API_URL", "") or "").rstrip("/")


def _jeton() -> str:
    # Lu a chaque appel : un test ou un rechargement de config peut le changer sans
    # redemarrer ; une modification du .env, elle, demande un redemarrage du bot.
    return (getattr(config, "AGENT_TOKEN", "") or "").strip()


def _appel(methode: str, chemin: str, charge: dict | None = None) -> dict:
    jeton = _jeton()
    if not jeton:
        raise ErreurAgent("jeton d'agent absent (WIFIBOT_AGENT_TOKEN)")
    try:
        reponse = httpx.request(methode, _base() + chemin, json=charge,
                                headers={"X-Api-Token": jeton}, timeout=DELAI)
    except Exception as exc:                 # portail arrete, DNS, timeout
        raise ErreurAgent(f"portail injoignable : {type(exc).__name__}") from exc
    if reponse.status_code == 401:
        raise ErreurAgent("jeton d'agent refuse (expire ou revoque)")
    if reponse.status_code == 403:
        raise ErreurAgent("droit absent pour ce jeton d'agent")
    try:
        donnees = reponse.json()
    except ValueError:
        raise ErreurAgent(f"reponse illisible (HTTP {reponse.status_code})") from None
    if reponse.status_code >= 400:
        message = donnees.get("erreur") if isinstance(donnees, dict) else ""
        raise ErreurAgent(str(message or f"HTTP {reponse.status_code}"))
    if not isinstance(donnees, dict):
        raise ErreurAgent("reponse inattendue")
    return donnees


def rang() -> dict:
    """Classement clients/vendeurs du perimetre du jeton."""
    return _appel("GET", "/api/rang")


def zones() -> dict:
    """Clients groupes par zone, dans le perimetre du jeton."""
    return _appel("GET", "/api/zones")


def reinitialiser(client: str, approbation: int) -> dict:
    """Demande un lien de reset pour une approbation DEJA validee par un humain.

    `approbation` est l'identifiant de la ligne `approbations` (action
    REINITIALISER_CLIENT) que l'administrateur vient de valider. Le portail refuse sans
    cet identifiant : le jeton seul n'ouvre aucun lien.
    """
    return _appel("POST", "/api/reinitialiser",
                  {"client": client, "approbation": int(approbation)})


def appliquer_reinitialisation(ligne: dict) -> tuple[bool, str]:
    """Applique une approbation REINITIALISER_CLIENT deja validee par un humain.

    Rend (ok, detail). Le detail porte le lien : il est affiche a l'administrateur,
    jamais envoye au client par ce module.
    """
    client = (ligne.get("cible") or "").strip()
    if not client:
        return False, "Cible vide : aucune réinitialisation."
    try:
        identifiant = int(ligne.get("id") or 0)
    except (TypeError, ValueError):
        identifiant = 0
    if not identifiant:
        return False, "Approbation sans identifiant : aucune réinitialisation."
    try:
        infos = reinitialiser(client, identifiant)
    except ErreurAgent as exc:
        return False, f"Réinitialisation refusée : {exc}"
    lien = str(infos.get("lien") or "").strip()
    if not lien:
        return False, "Le portail n'a pas rendu de lien."
    return True, (f"Client {infos.get('client') or client} — lien à usage unique "
                  f"(expire {infos.get('expire_le') or '?'}) :\n{lien}")
