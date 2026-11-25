"""Bus d'evenements unique vers le bot de surveillance.

Chaque brique publie ici, jamais ailleurs : le bot de surveillance lit le bus et pousse
aux abonnes. Un evenement perdu (service arrete) ne doit jamais casser l'appelant :
`publier` rend False et se tait.

`interroger(zone)` est l'autre sens : la brique DEMANDE l'etat d'une zone au service
(lecture seule) et recoit None si le service est arrete, sans jamais lever.
"""
from __future__ import annotations

import logging
import sys

import httpx

import config

journal_log = logging.getLogger("wifi.evts")

URL_AU_CHARGEMENT = config.MONITOR_URL


def _contexte_de_test() -> bool:
    """Vrai pour un script `tests/test_*.py` qui n'a pas choisi son propre service.

    Un test ecrit dans SES bases et SES journaux ; publier sur le bus REEL laisse de faux
    ACCES_AUTORISE / VENDEUR_CREE dans monitor.db, et le bot de surveillance les relaie
    aux abonnes. Un test qui eprouve vraiment le bus pointe `config.MONITOR_URL` vers son
    propre serveur : la valeur differe alors de celle chargee ici, et la publication passe.
    """
    chemin = (sys.argv[0] if sys.argv else "").replace("\\", "/").rstrip("/")
    morceaux = chemin.split("/")
    if not (len(morceaux) >= 2 and morceaux[-2] == "tests"
            and morceaux[-1].startswith("test_")):
        return False
    return config.MONITOR_URL == URL_AU_CHARGEMENT


CHOIX = ("ACCES_REFUSE", "ACCES_AUTORISE", "SESSION_OUVERTE", "SESSION_FERMEE",
         "CODE_GENERE", "CODE_VENDU", "COMPTE_ADMIN")


def _poster(action: str, vendeur: str = "", montant: float = 0.0, detail: str = "",
            bot_id: str | None = None) -> tuple[bool, int | None]:
    """Envoie au service et rend (accepte, identifiant d'evenement). Ne leve jamais.

    `accepte` dit que le service a enregistre ; `identifiant` est l'accuse de
    traitement qu'il attribue (`{"ok": true, "id": N}`). Un service arrete rend
    (False, None) : aucune brique ne doit en souffrir.
    """
    if _contexte_de_test():
        journal_log.debug("evenement %s non publie : contexte de test", action)
        return False, None
    try:
        reponse = httpx.post(f"{config.MONITOR_URL}/event",
                             json={"bot_id": bot_id or config.BOT_ID, "action": action,
                                   "vendeur": vendeur or "", "montant": float(montant or 0),
                                   "detail": (detail or "")[:180]}, timeout=3)
        if reponse.status_code != 200:
            journal_log.debug("evenement %s refuse : HTTP %s", action, reponse.status_code)
            return False, None
        try:
            charge = reponse.json()
        except ValueError:                   # 200 sans JSON : enregistre, sans accuse
            return True, None
        identifiant = charge.get("id") if isinstance(charge, dict) else None
        return True, identifiant if isinstance(identifiant, int) else None
    except Exception as exc:                 # surveillant arrete : on continue
        journal_log.debug("evenement %s non publie : %s", action, exc)
        return False, None


def publier(action: str, vendeur: str = "", montant: float = 0.0, detail: str = "",
            bot_id: str | None = None) -> bool:
    """Envoie un evenement au service de surveillance. Ne leve jamais."""
    return _poster(action, vendeur, montant, detail, bot_id)[0]


def publier_id(action: str, vendeur: str = "", montant: float = 0.0, detail: str = "",
               bot_id: str | None = None) -> int | None:
    """Comme `publier`, mais rend l'identifiant d'evenement (l'accuse de traitement).

    None = rien n'a ete enregistre (service arrete ou refus). Une brique peut donc
    verifier que son evenement existe au lieu d'emettre dans le vide, et le relier
    a un incident : `GET /events?since=<id-1>` le retrouve.
    """
    return _poster(action, vendeur, montant, detail, bot_id)[1]


def acces_refuse(origine: str, identifiant: str = "", motif: str = "") -> bool:
    """Tentative bloquee : on garde l'origine (portail, bot), l'identifiant et le motif."""
    detail = " | ".join(x for x in (f"origine={origine}", f"id={identifiant}", motif) if x)
    return publier("ACCES_REFUSE", "", 0, detail, bot_id=origine)


def interroger(zone: str = "", delai: float = 3.0) -> dict | None:
    """Demande l'etat d'une zone au service de surveillance (requete / reponse).

    Le pendant de `publier` : une brique peut enfin LIRE au lieu d'emettre dans le
    vide. `zone` vide rend tous les services.

    Rend None si le service est arrete, hors delai ou rend du non-JSON : l'appelant
    traite ce cas comme « etat inconnu », jamais comme une erreur fatale. Une base
    client illisible n'est pas None : c'est `{"ok": False, "erreur": ...}`.
    """
    params = {"zone": zone} if zone else {}
    try:
        reponse = httpx.get(f"{config.MONITOR_URL}/etat", params=params, timeout=delai)
        if reponse.status_code not in (200, 503):
            journal_log.debug("etat %s refuse : HTTP %s", zone, reponse.status_code)
            return None
        data = reponse.json()
        return data if isinstance(data, dict) and "ok" in data else None
    except Exception as exc:                 # surveillant arrete, delai depasse
        journal_log.debug("etat %s indisponible : %s", zone, exc)
        return None
