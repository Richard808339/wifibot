"""Corrélation d'alertes : regrouper les signaux par cause au lieu de les lister.

Regles pures : elles prennent des donnees (evenements, agents, bots, fiches vendeur)
et rendent des incidents {cle, cause, severite, cible, preuve}. Aucune base, aucun
reseau : c'est testable hors ligne et reproductible.

Une cle stable par cause + cible permet ensuite de fusionner (memoriser) l'incident
au lieu d'envoyer un message par signal.
"""
from __future__ import annotations

import time

SEUIL_RAFALE = 5                 # 5 fois la meme action sur le meme vendeur...
FENETRE_RAFALE = 600             # ...en 10 minutes
SEUIL_SUPPRESSIONS = 2           # 2 demandes de suppression...
FENETRE_SUPPRESSIONS = 3600      # ...dans l'heure
SEUIL_DETTE = 5000.0             # dette consideree comme un impaye a suivre
FENETRE_IMPAYE = 7 * 86400       # sans versement depuis 7 jours
SEUIL_AGENTS_MUETS = 2           # 2 agents muets = panne commune probable
SEUIL_ALERTE_AGENT = 300         # on alerte apres le reparateur (180 s), pas en meme temps

SEVERITES = {"haute": 0, "moyenne": 1, "basse": 2}


def _incident(cle: str, cause: str, severite: str, cible: str, preuve: str) -> dict:
    return {"cle": cle[:50], "cause": cause, "severite": severite,
            "cible": cible[:60], "preuve": preuve[:180]}


def _minutes(secondes: float) -> str:
    if secondes < 120:
        return f"{max(1, int(secondes))} s"
    if secondes < 5400:
        return f"{int(secondes / 60)} min"
    if secondes < 172800:
        return f"{int(secondes / 3600)} h"
    return f"{int(secondes / 86400)} j"


def correler(evenements: list[dict], agents: list[dict], bots: list[dict],
             vendeurs: list[dict] | None = None, maintenant: float | None = None,
             seuil_muet: float = SEUIL_ALERTE_AGENT) -> list[dict]:
    """Rend les incidents en cours, du plus grave au moins grave.

    `seuil_muet` est volontairement plus haut que le seuil du reparateur (180 s) :
    l'orchestrateur remet une brique debout avant qu'on alerte. On n'alerte donc
    que si la reparation n'a pas suffi -- sinon on crierait pour rien.
    """
    now = time.time() if maintenant is None else maintenant
    trouves: list[dict] = []

    # --- sante des agents : un seul muet = incident local, plusieurs = cause commune
    muets, en_erreur = [], []
    for a in agents or []:
        if a.get("demarrage"):
            continue                    # battement d'avant demarrage : rien a conclure
        detail = (a.get("detail") or "").lower()
        if "non configur" in detail:
            continue                    # MikroTik absent : ce n'est pas une panne
        age = float(a.get("age_s") or 0)
        if a.get("sante") == "inactif" and age >= seuil_muet:
            muets.append(a)
        elif a.get("sante") == "erreur":
            en_erreur.append(a)

    if len(muets) >= SEUIL_AGENTS_MUETS:
        noms = [a.get("nom") or a.get("agent_id") for a in muets]
        ages = [a.get("age_s") or 0 for a in muets]
        trouves.append(_incident(
            "panne_commune", "Panne commune probable", "haute", ", ".join(noms),
            f"{len(muets)} agents muets en même temps : {', '.join(noms)} (dernier battement "
            f"{_minutes(min(ages))} à {_minutes(max(ages))}) — cause partagée : service, "
            f"machine ou réseau"))
    else:
        for a in muets:
            nom = a.get("nom") or a.get("agent_id")
            trouves.append(_incident(f"agent_muet:{a.get('agent_id')}", "Agent muet", "moyenne",
                                     str(nom),
                                     f"aucun battement depuis {_minutes(a.get('age_s') or 0)}"))

    for a in en_erreur:
        nom = a.get("nom") or a.get("agent_id")
        trouves.append(_incident(f"agent_erreur:{a.get('agent_id')}", "Agent en erreur", "haute",
                                 str(nom), str(a.get("detail") or "erreur sans détail")[:120]))

    # --- bots clients hors ligne
    for b in bots or []:
        if b.get("demarrage"):
            continue                    # contact d'avant demarrage : rien a conclure
        if not b.get("online"):
            age = b.get("age_s")
            trouves.append(_incident(f"bot_hors_ligne:{b.get('bot_id')}", "Bot hors ligne", "haute",
                                     str(b.get("name") or b.get("bot_id")),
                                     "dernier contact : " + (_minutes(age) if age is not None
                                                             else "jamais")))

    # --- rafales d'actions sur un meme vendeur (erreur de saisie ou activite anormale)
    par_couple: dict[tuple[str, str], list[dict]] = {}
    for e in evenements or []:
        if (now - float(e.get("ts") or 0)) > FENETRE_RAFALE or not e.get("vendeur"):
            continue
        par_couple.setdefault((e.get("action") or "?", e["vendeur"]), []).append(e)
    for (action, vendeur), liste in par_couple.items():
        if len(liste) >= SEUIL_RAFALE:
            plus_ancien = min(float(x.get("ts") or now) for x in liste)
            trouves.append(_incident(
                f"rafale:{action}:{vendeur}", "Rafale d'actions", "moyenne", vendeur,
                f"{len(liste)} × {action} en {_minutes(now - plus_ancien)}"))

    # --- demandes de suppression repetees : conflit ou double saisie
    suppressions: dict[str, list[dict]] = {}
    for e in evenements or []:
        if e.get("action") == "SUPPRESSION_DEMANDEE" and (now - float(e.get("ts") or 0)) <= FENETRE_SUPPRESSIONS:
            suppressions.setdefault(e.get("vendeur") or "—", []).append(e)
    for vendeur, liste in suppressions.items():
        if len(liste) >= SEUIL_SUPPRESSIONS:
            trouves.append(_incident(
                f"suppressions:{vendeur}", "Suppressions répétées", "moyenne", vendeur,
                f"{len(liste)} demandes en {_minutes(FENETRE_SUPPRESSIONS)} — vérifier s'il "
                f"s'agit d'une erreur de saisie"))

    # --- dette qui ne se solde pas
    dernier_versement: dict[str, float] = {}
    for e in evenements or []:
        if e.get("action") == "VERSEMENT" and e.get("vendeur"):
            dernier_versement[e["vendeur"]] = max(dernier_versement.get(e["vendeur"], 0),
                                                  float(e.get("ts") or 0))
    for v in vendeurs or []:
        dette = float(v.get("dette") or 0)
        if dette < SEUIL_DETTE:
            continue
        quand = dernier_versement.get(v.get("nom") or "")
        if quand and (now - quand) <= FENETRE_IMPAYE:
            continue
        trouves.append(_incident(
            f"impaye:{v.get('nom')}", "Dette sans versement", "moyenne", str(v.get("nom")),
            f"{dette:,.0f} F dus, " + (f"dernier versement il y a {_minutes(now - quand)}"
                                       if quand else "aucun versement enregistré")))

    trouves.sort(key=lambda x: (SEVERITES.get(x["severite"], 9), x["cle"]))
    return trouves


def resume(incidents_liste: list[dict]) -> dict:
    compte = {"haute": 0, "moyenne": 0, "basse": 0, "total": 0}
    for incident in incidents_liste:
        compte[incident.get("severite", "basse")] = compte.get(incident.get("severite", "basse"), 0) + 1
        compte["total"] += 1
    return compte
