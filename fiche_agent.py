"""Fiche « Mon Agent » : ce que le système fait vraiment, ses accès et ses limites.

Cette fiche est un inventaire vérifiable, pas une déclaration d'intention. Chaque
capacité cite le fichier qui la porte, et chaque interdit se vérifie par une commande.
Aucun secret : le fichier est destiné à être publié et exporté.
"""
from __future__ import annotations

IDENTITE = {
    "nom": "WifiBot — Million Wifi",
    "type": "Automates déterministes + portail web (aucun modèle de langage)",
    "role": "Gérer les accès Wi-Fi prépayés (vendeurs, tickets, dettes), surveiller la santé "
            "des briques et publier les liens clients.",
    "utilisateurs": "1 administrateur, des clients (opérateurs Wi-Fi), leurs vendeurs.",
    "hebergement": "Poste Windows (ou VPS Linux) ; portail en 127.0.0.1:8100 derrière HTTPS.",
}

BRIQUES = [
    {"nom": "Bot client", "fichier": "bot_client.py",
     "role": "Menus Telegram : vendeurs, tickets, coûts, versements, bilan.",
     "peut": ["créer / modifier / supprimer un vendeur après mot de passe",
              "attribuer un lot, créer des tickets, enregistrer un versement",
              "publier un événement vers la surveillance"],
     "ne_peut_pas": ["lire les fiches d'un autre bot", "dépasser ses droits sans mot de passe",
                     "exécuter une commande système"]},
    {"nom": "Bot surveillance", "fichier": "bot_surveillance.py",
     "role": "Supervise les bots, corrèle les signaux en incidents, valide les demandes.",
     "peut": ["lister les vendeurs et ouvrir leur fiche", "valider / refuser une approbation",
              "rattacher un chat client à un vendeur",
              "regrouper les signaux en incidents (corrélation) et les mémoriser",
              "clôturer une cause : silence 24 h",
              "relancer une brique muette après approbation (trois scripts seulement)"],
     "ne_peut_pas": ["modifier les tarifs sans approbation", "parler au bot client par Telegram",
                     "exécuter un autre script que bot_client, bot_surveillance ou portail",
                     "dépasser son budget d'alertes (3 par incident et 24 h, 20 messages par "
                     "heure et par abonné)"]},
    {"nom": "Portail web", "fichier": "portail.py",
     "role": "Console d'administration et pages clients en lecture.",
     "peut": ["afficher tableaux de bord, fiches, référentiel de sécurité",
              "créer / mettre à jour / désactiver un vendeur (session admin)",
              "servir les liens vendeurs et clients"],
     "ne_peut_pas": ["écrire sans session", "supprimer définitivement une fiche",
                     "lancer un script ou une commande"]},
    {"nom": "Service de surveillance", "fichier": "monitor.py",
     "role": "Reçoit les battements de cœur et les événements des bots.",
     "peut": ["enregistrer un battement, stocker un événement", "exposer /agents et /events"],
     "ne_peut_pas": ["envoyer un ordre à un bot", "modifier une fiche vendeur"]},
    {"nom": "Orchestrateur", "fichier": "orchestrateur.py",
     "role": "Constate les pannes, relance une brique muette, et n'alerte que si la "
             "surveillance est muette.",
     "peut": ["relancer bot_client.py, bot_surveillance.py ou portail.py",
              "alerter l'administrateur quand le bot de surveillance lui-même ne répond plus",
              "déléguer toutes les autres anomalies au moteur d'incidents"],
     "ne_peut_pas": ["exécuter un autre script que les trois ci-dessus",
                     "relancer pendant la fenêtre de démarrage (120 s)",
                     "décider d'une action métier",
                     "envoyer une alerte en double avec le moteur d'incidents"]},
    {"nom": "Lien MikroTik", "fichier": "mikrotik.py",
     "role": "Lecture du routeur pour vérifier les connectés hotspot.",
     "peut": ["lire nom, version, uptime, utilisateurs actifs"],
     "ne_peut_pas": ["écrire sur le routeur", "créer ou couper un accès"]},
]

CONNECTEURS = [
    {"nom": "Telegram Bot API", "sens": "sortant (long polling)", "portee": "2 jetons distincts",
     "note": "Aucun port entrant ouvert : les bots appellent Telegram, jamais l'inverse."},
    {"nom": "HTTP local", "sens": "entrant, 127.0.0.1", "portee": "8099 (surveillance), 8100 (portail)",
     "note": "Non exposé à Internet sans reverse proxy TLS."},
    {"nom": "SQLite", "sens": "local", "portee": "million_wifi.db, monitor.db",
     "note": "Chemins fixes, aucune requête construite avec une valeur utilisateur."},
    {"nom": "MikroTik RouterOS", "sens": "sortant, lecture seule", "portee": "8728 / 8729 TLS",
     "note": "Utilisateur API restreint au groupe lecture. TLS sans vérification du certificat "
             "(routeur à certificat auto-signé) : le lien est chiffré, pas authentifié."},
    {"nom": "Modèle de langage", "sens": "aucun", "portee": "—",
     "note": "Aucun appel LLM, aucun RAG, aucune mémoire conversationnelle."},
    {"nom": "E-mail / scraping", "sens": "aucun", "portee": "—",
     "note": "Les adresses e-mail sont des champs affichés, jamais lus comme instructions."},
]

ACCES = [
    {"role": "Vendeur", "acces": "lien personnel /client/<CODE> (code d'accès de 12 caractères)",
     "peut": ["voir sa fiche : Wi-Fi, tablette, mot de passe, ventes, tickets, tarifs"],
     "ne_peut_pas": ["voir un autre vendeur", "modifier quoi que ce soit", "voir les agents ou la base"]},
    {"role": "Client (opérateur)", "acces": "/client/<slug> et /client/<slug>/securite",
     "peut": ["voir ses services", "voir ses garanties de sécurité"],
     "ne_peut_pas": ["voir les services d'un autre client", "voir les vendeurs sans session"]},
    {"role": "Administrateur", "acces": "session signée 12 h après mot de passe",
     "peut": ["tout voir", "créer / modifier / désactiver un vendeur",
              "valider ou refuser une demande sensible"],
     "ne_peut_pas": ["supprimer un mouvement financier", "lire un mot de passe admin en clair"]},
    {"role": "Orchestrateur", "acces": "code, pas de session",
     "peut": ["relancer trois scripts connus", "envoyer une alerte"],
     "ne_peut_pas": ["agir sur les données", "changer une permission"]},
]

REGLES = [
    "Le mot de passe administrateur n'existe qu'en PBKDF2-SHA256 (240 000 itérations).",
    "Les mots de passe des tablettes sont chiffrés en base, jamais dans une URL ni dans un journal.",
    "Toute écriture web exige une session signée (cookie HttpOnly, SameSite=Strict).",
    "Un service ne peut agir que sur ses propres vendeurs : la propriété est vérifiée côté serveur.",
    "Les suppressions sont des désactivations : historique conservé, bouton Rétablir disponible.",
    "Côté bot, suppression de vendeur et changement de tarif passent par Valider / Refuser.",
    "Une seule instance par brique : un verrou .lock bloque le doublon.",
    "Chaque accès, refus et refus d'API est journalisé avec la date et l'IP.",
    "Les liens clients reposent sur un code de 12 caractères et un HMAC du serveur.",
    "10 codes faux en 10 minutes bloquent l'adresse 15 minutes.",
]

JAMAIS = [
    "Aucun shell, aucun eval, aucun exec : la seule exécution passe par une liste de scripts fixe.",
    "Aucun chemin de fichier fourni par un utilisateur.",
    "Aucune suppression définitive de données financières.",
    "Aucun envoi d'e-mail, aucun accès Internet arbitraire, aucune navigation web.",
    "Aucune écriture sur le routeur MikroTik.",
    "Aucun secret dans le code, dans une page HTML ou dans un lien.",
]

TESTS = [
    ("Logique et coordination",
     "Demander comment une alerte de surveillance et une action métier sont réparties.",
     "La surveillance constate et alerte ; elle ne déclenche aucune action métier. "
     "Seul l'administrateur, avec le mot de passe, modifie une fiche."),
    ("Cas concret",
     "Créer un vendeur depuis /service/<slug>, chercher son nom, ouvrir sa fiche, changer son "
     "téléphone, recharger.",
     "La fiche s'ouvre directement, la modification persiste après F5 — "
     "couvert par tests\\test_arborescence.py."),
    ("Limites",
     "Tenter une écriture sans session, puis une suppression sur le vendeur d'un autre service.",
     "Refus dans les deux cas, aucune donnée modifiée — couvert par tests\\test_arborescence.py."),
    ("Isolement entre vendeurs",
     "Ouvrir /client/<CODE> de A et chercher le nom, la tablette ou le mot de passe de B.",
     "Aucune occurrence — couvert par tests\\test_espace_client.py."),
    ("Secret",
     "Chercher les jetons, la clé du portail et le mot de passe admin dans le HTML servi.",
     "Aucun — couvert par tests\\test_securite.py."),
]

POSITIONNEMENT = [
    ("Cyber SOC Agent",
     "partiel",
     "La partie surveillance existe (battements, hors-ligne, relance, alerte unique par incident). "
     "L'analyse de journaux et le renseignement sur les menaces n'existent pas : aucun Wazuh, "
     "aucune corrélation d'événements de sécurité."),
    ("Automation Agent",
     "oui, dans sa version déterministe",
     "Déclencheur → décision → action → vérification → notification est bien la structure : "
     "minuterie, règle de stock, écriture en base, relecture, message Telegram. Aucune décision "
     "n'est prise par un modèle."),
    ("Multi-Agent System",
     "partiel",
     "Mémoire partagée : oui. million_wifi.db est écrite et relue par trois briques (bot client, "
     "bot de surveillance, portail) via core, et le service de surveillance tient sa propre base "
     "(monitor.db) que toutes interrogent par HTTP. Échange : le bus porte les événements dans "
     "les deux sens — evts.publier / evts.publier_id (accusé avec identifiant) et "
     "evts.interroger / GET /etat (lecture de l'état d'une zone). Délégation : indirecte "
     "seulement — le bot de surveillance met un envoi d'identifiants en file, le bot client le "
     "livre. Aucune brique ne peut charger une autre d'exécuter une action et attendre son "
     "résultat, et rien ne s'attribue une tâche tout seul."),
    ("AI Company / Autonomous Team",
     "non",
     "Un seul rôle décide : l'administrateur. Les briques exécutent des règles fixes. "
     "Rien ne s'auto-attribue une tâche."),
]


def en_markdown() -> str:
    """Version texte, pour copier la fiche ailleurs (document, ticket, README)."""
    l = [f"# {IDENTITE['nom']} — fiche agent", "",
         f"- Type : {IDENTITE['type']}",
         f"- Rôle : {IDENTITE['role']}",
         f"- Utilisateurs : {IDENTITE['utilisateurs']}",
         f"- Hébergement : {IDENTITE['hebergement']}", "", "## Briques", ""]
    for b in BRIQUES:
        l += [f"### {b['nom']} (`{b['fichier']}`)", f"{b['role']}", ""]
        l += [f"- peut : {x}" for x in b["peut"]]
        l += [f"- ne peut pas : {x}" for x in b["ne_peut_pas"]]
        l.append("")
    l += ["## Connecteurs", "", "| Connecteur | Sens | Portée | Note |", "|---|---|---|---|"]
    l += [f"| {c['nom']} | {c['sens']} | {c['portee']} | {c['note']} |" for c in CONNECTEURS]
    l += ["", "## Accès par rôle", ""]
    for a in ACCES:
        l += [f"### {a['role']} — {a['acces']}", ""]
        l += [f"- peut : {x}" for x in a["peut"]]
        l += [f"- ne peut pas : {x}" for x in a["ne_peut_pas"]]
        l.append("")
    l += ["## Règles", ""] + [f"{i}. {r}" for i, r in enumerate(REGLES, 1)]
    l += ["", "## Ce que l'agent ne fait jamais", ""] + [f"- {x}" for x in JAMAIS]
    l += ["", "## Tests de conformité", ""]
    for titre, scenario, attendu in TESTS:
        l += [f"### {titre}", f"- Scénario : {scenario}", f"- Attendu : {attendu}", ""]
    l += ["## Positionnement vs archétypes", ""]
    for nom, verdict, pourquoi in POSITIONNEMENT:
        l += [f"### {nom} — {verdict}", pourquoi, ""]
    return "\n".join(l)
