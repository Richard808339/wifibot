"""Matrice de sécurité : les 34 vulnérabilités du référentiel, confrontées au code.

Source de la liste : tableau « HACKTUALIZ — ACADEMY-CÔTE D'IVOIRE » (34 lignes).
Chaque ligne porte ici un statut vérifiable pour WifiBot :

    couvert     la défense existe et un test ou une commande la vérifie
    partiel     la défense existe mais reste incomplète (dit pourquoi)
    sans_objet  WifiBot n'a pas la brique visée (aucun modèle, aucun RAG, ...)

Aucun secret dans ce fichier : il est rendu en HTML, donc public par construction.
"""
from __future__ import annotations

STATUTS = {"couvert": "✅ couvert", "partiel": "⚠️ partiel", "sans_objet": "➖ sans objet"}

FAMILLES = {
    "prompt": "Prompt et contexte",
    "outils": "Outils et privilèges",
    "identite": "Identité et accès",
    "agents": "Réseau d'agents et RAG",
    "execution": "Exécution et sorties",
    "exploitation": "Exploitation et chaîne logicielle",
}

RISQUES: list[dict] = [
    {"n": 1, "nom": "Prompt Injection", "famille": "prompt",
     "pourquoi": "L'application donne trop de pouvoir aux instructions de l'utilisateur.",
     "defense": "Séparer instructions et données, valider les entrées, limiter les actions.",
     "statut": "sans_objet",
     "chez_nous": "Aucun modèle de langage : il n'y a pas de prompt à détourner. Les seules "
                  "entrées libres (nom, téléphone, e-mail) sont normalisées avant écriture.",
     "verifier": "core.normaliser() sur chaque champ ; tests\\test_core.py"},
    {"n": 2, "nom": "Indirect Prompt Injection", "famille": "prompt",
     "pourquoi": "Un document ou une page est lu comme une instruction.",
     "defense": "Marquer les données externes comme non fiables, isoler, contrôler les outils.",
     "statut": "sans_objet",
     "chez_nous": "Aucun document, page web ou e-mail n'est lu par le programme comme une "
                  "instruction. Les e-mails sont des champs de texte affichés échappés.",
     "verifier": "monitor.py : /health, /bots, /agents, /etat, /events, /incidents, /register, "
                 "/heartbeat, /agent, /event — aucune n'exécute un contenu reçu ; portail : pages "
                 "publiques limitées, /api sous jeton"},
    {"n": 3, "nom": "Prompt Extraction", "famille": "prompt",
     "pourquoi": "Des secrets ou des règles internes sont dans le prompt.",
     "defense": "Aucun secret dans le prompt, minimiser les instructions.",
     "statut": "sans_objet",
     "chez_nous": "Pas de prompt. Les secrets sont hors du code (.env à ACL restreinte) et le "
                  "mot de passe admin n'existe qu'en PBKDF2-SHA256, 240 000 itérations.",
     "verifier": "grep -rn 'TOKEN' *.py : aucune valeur en dur ; .env hors dépôt (.gitignore)"},
    {"n": 4, "nom": "Context Poisoning", "famille": "prompt",
     "pourquoi": "Toutes les informations du contexte ont la même fiabilité.",
     "defense": "Provenance, niveaux de confiance, validation.",
     "statut": "sans_objet",
     "chez_nous": "Pas de contexte assemblé. Les données affichées viennent toutes de la base "
                  "locale, écrite uniquement par les formulaires validés.",
     "verifier": "une seule source : core.fiche_vendeur()"},
    {"n": 5, "nom": "Excessive Context Exposure", "famille": "prompt",
     "pourquoi": "Trop de données sont envoyées au modèle.",
     "defense": "Minimisation et filtrage des données.",
     "statut": "sans_objet",
     "chez_nous": "Le principe est appliqué : la page d'un vendeur ne charge que sa fiche. "
                  "Aucun export global n'est proposé aux liens clients.",
     "verifier": "tests\\test_espace_client.py : la page de A ne cite ni B, ni son e-mail"},
    {"n": 6, "nom": "Memory Poisoning", "famille": "prompt",
     "pourquoi": "La mémoire accepte des informations sans validation.",
     "defense": "Validation avant écriture, politique de mémoire.",
     "statut": "sans_objet",
     "chez_nous": "Pas de mémoire conversationnelle. Les seules écritures sont des fiches, "
                  "validées champ par champ avant INSERT/UPDATE.",
     "verifier": "core.creer_vendeur / core.maj_vendeur : rejet si le champ est invalide"},
    {"n": 7, "nom": "Cross-User Memory Leakage", "famille": "prompt",
     "pourquoi": "La mémoire n'est pas isolée par utilisateur.",
     "defense": "Mémoire liée à l'identité, ACL.",
     "statut": "sans_objet",
     "chez_nous": "Équivalent traité : chaque lien vendeur ne lit que sa propre fiche, et un "
                  "service ne touche que ses vendeurs (voir #13).",
     "verifier": "tests\\test_arborescence.py : action sur un vendeur d'un autre service refusée"},

    {"n": 8, "nom": "Excessive Tool Privilege", "famille": "outils",
     "pourquoi": "L'agent dispose d'outils inutiles (read + write + delete).",
     "defense": "Moindre privilège, outils spécialisés.",
     "statut": "couvert",
     "chez_nous": "Aucun agent outillé. Les actions web se limitent à trois gestes sur les "
                  "fiches vendeur (créer, mettre à jour, désactiver) et exigent la session.",
     "verifier": "portail.py : actions autorisees = enregistrer, sauvegarder, supprimer, retablir"},
    {"n": 9, "nom": "Unauthorized Tool Invocation", "famille": "outils",
     "pourquoi": "L'appel d'outil part sans validation.",
     "defense": "Politique d'autorisation, confirmation humaine pour le sensible.",
     "statut": "couvert",
     "chez_nous": "Suppression et changement de tarif passent par la table `approbations` "
                  "(✅ Valider / ❌ Refuser) ; les écritures web exigent une session admin. "
                  "Nuance : depuis le web, la suppression est immédiate (session requise) et "
                  "réversible par « Rétablir » ; côté bot, la validation préalable reste la règle.",
     "verifier": "tests\\test_approbations.py ; tests\\test_arborescence.py (POST sans session = refus)"},
    {"n": 10, "nom": "Tool Parameter Injection", "famille": "outils",
     "pourquoi": "Les paramètres sont utilisés tels quels.",
     "defense": "Validation de schéma, liste d'autorisation.",
     "statut": "couvert",
     "chez_nous": "Valeurs toujours liées en paramètres SQL (jamais concaténées) ; les noms de "
                  "colonnes passent par une liste blanche (`autorises`) ; longueur et alphabet "
                  "vérifiés.",
     "verifier": "core.maj_vendeur : `autorises = {...}` ; conn.execute(... ?, ?)"},
    {"n": 11, "nom": "Command Injection / RCE", "famille": "outils",
     "pourquoi": "Le modèle peut influencer une commande système.",
     "defense": "Pas de shell, arguments structurés, sandbox.",
     "statut": "couvert",
     "chez_nous": "Aucun shell=True, aucun os.system. Le seul subprocess (relance par "
                  "l'orchestrateur) utilise une liste d'arguments avec des noms de scripts fixes.",
     "verifier": "grep -rn 'shell=True\\|os.system' *.py : aucun résultat"},
    {"n": 12, "nom": "Path Traversal", "famille": "outils",
     "pourquoi": "Un chemin fourni n'est pas contrôlé.",
     "defense": "Canonicalisation, sandbox, liste d'autorisation.",
     "statut": "couvert",
     "chez_nous": "Aucun chemin de fichier ne vient de l'utilisateur : le PDF est construit en "
                  "mémoire, et les URL ne servent qu'à choisir un code de la base.",
     "verifier": "/client/../../etc/passwd et /service/../x renvoient 404 (tests de routes)"},

    {"n": 13, "nom": "Broken Access Control", "famille": "identite",
     "pourquoi": "L'API fait confiance à l'identifiant fourni par le client.",
     "defense": "Autorisation côté serveur, vérification de la propriété.",
     "statut": "couvert",
     "chez_nous": "Le code du lien ne sert qu'à retrouver SA fiche (12 caractères, HMAC) ; la "
                  "page service vérifie que le vendeur visé lui appartient ; 10 codes faux "
                  "bloquent l'adresse 15 minutes.",
     "verifier": "tests\\test_espace_client.py (cloisonnement + 429) ; core.vendeur_dans_service"},
    {"n": 14, "nom": "Confused Deputy", "famille": "identite",
     "pourquoi": "L'agent agit avec plus de droits que l'utilisateur.",
     "defense": "Délégation, propagation d'identité, scopes.",
     "statut": "couvert",
     "chez_nous": "Le bot n'agit pas avec les droits de l'administrateur : son jeton est "
                  "borné (rang, zones, réinitialiser), il n'ouvre aucune page admin, et une "
                  "réinitialisation exige l'approbation d'un administrateur connecté. Un seul "
                  "rôle humain aujourd'hui ; à revérifier le jour où des comptes vendeurs "
                  "auront leurs propres droits.",
     "verifier": "tests\\test_bot_agents.py (refus non-admin) ; tests\\test_agents_api.py "
                 "(403 hors droits, 428 sans approbation)"},
    {"n": 15, "nom": "Token Abuse", "famille": "identite",
     "pourquoi": "Un jeton trop puissant donne accès à tout.",
     "defense": "Jetons courts, scopes minimaux, rotation.",
     "statut": "couvert",
     "chez_nous": "Les jetons nommés portent un périmètre (tous / WIFI:<NOM> / ZONE:<ZONE>), "
                  "des droits explicites et une échéance ; ils sont hachés en PBKDF2 et "
                  "révocables. Le jeton du .env est en LECTURE seule. Une réinitialisation "
                  "exige en plus une approbation humaine (428 sans, 409 si invalide/rejouée).",
     "verifier": "tests\\test_agents_api.py ; python jetons_api.py lister (périmètre + droits)"},
    {"n": 16, "nom": "Identity Spoofing", "famille": "identite",
     "pourquoi": "L'identité est déclarée par le client lui-même.",
     "defense": "Identité cryptographique, mTLS.",
     "statut": "couvert",
     "chez_nous": "Le cookie de session est signé HMAC-SHA256 (HttpOnly, SameSite=Strict) : le "
                  "client ne peut pas fabriquer une session admin.",
     "verifier": "tests\\test_auth.py ; modifier un caractère du cookie = refus"},
    {"n": 17, "nom": "Rogue Agent Registration", "famille": "identite",
     "pourquoi": "N'importe quel agent peut s'enregistrer.",
     "defense": "Authentification, liste d'autorisation, attestation.",
     "statut": "couvert",
     "chez_nous": "Aucun endpoint d'enregistrement. Les cinq briques (monitor, portail, les "
                  "deux bots, orchestrateur) posent un verrou .lock avec leur pid : une "
                  "seconde instance refuse de démarrer. Un moniteur en double écouterait le "
                  "même port (SO_REUSEADDR l'autorise sous Windows).",
     "verifier": "lancer monitor.py deux fois : « Une autre instance tourne deja », code 2 ; "
                 "tests\\test_durcissement.py"},
    {"n": 18, "nom": "Capability Spoofing", "famille": "agents",
     "pourquoi": "L'orchestrateur croit les capacités déclarées.",
     "defense": "Capacités déterminées côté serveur.",
     "statut": "sans_objet",
     "chez_nous": "Pas de capabilities. Les scripts relançables sont une liste fixe dans le code "
                  "(client, surveillance, portail).",
     "verifier": "orchestrateur.py : SURVEILLES = {…} en dur"},

    {"n": 19, "nom": "Agent-to-Agent Injection", "famille": "agents",
     "pourquoi": "Les messages entre agents ne sont pas validés.",
     "defense": "Frontières de confiance, validation des messages.",
     "statut": "sans_objet",
     "chez_nous": "Aucun agent ne parle à un autre agent. Le flux est à sens unique : les bots "
                  "postent des événements, la surveillance les lit.",
     "verifier": "monitor.py : POST /event et GET /events, aucun retour vers le bot"},
    {"n": 20, "nom": "Privilege Chaining", "famille": "agents",
     "pourquoi": "Une permission est vérifiée au premier agent seulement.",
     "defense": "Autorisation à chaque étape.",
     "statut": "couvert",
     "chez_nous": "Aucune chaîne d'agents : chaque appel HTTP est réauthentifié (session ou "
                  "jeton) et chaque route vérifie son droit. Le seul pouvoir croisé est la "
                  "relance d'un script dont le nom vient d'une liste fixe ; aucun agent ne "
                  "peut élargir les droits d'un autre.",
     "verifier": "orchestrateur.SURVEILLES (liste fixe) ; tests\\test_agents_api.py (droit par route)"},
    {"n": 21, "nom": "Privilege Composition", "famille": "agents",
     "pourquoi": "Des capacités sûres séparément deviennent dangereuses combinées.",
     "defense": "Politique de flux de données, isolation.",
     "statut": "sans_objet",
     "chez_nous": "Lire une fiche et envoyer un message ne sont pas composables : l'envoi passe "
                  "par Telegram, avec un texte construit à partir d'une seule fiche.",
     "verifier": "ui.py : un message = une fiche, jamais un lot"},
    {"n": 22, "nom": "Rogue RAG Document", "famille": "agents",
     "pourquoi": "N'importe quel document entre dans la base de connaissances.",
     "defense": "Provenance, classification, validation.",
     "statut": "sans_objet",
     "chez_nous": "Aucun RAG, aucune base vectorielle, aucun import de document.",
     "verifier": "dépendances : python-telegram-bot, httpx — rien d'autre"},
    {"n": 23, "nom": "Cross-Tenant RAG Leakage", "famille": "agents",
     "pourquoi": "La recherche ne filtre pas par client.",
     "defense": "ACL avant retrieval.",
     "statut": "sans_objet",
     "chez_nous": "Pas de retrieval. L'équivalent multi-clients est traité : chaque client n'a "
                  "que ses services, chaque vendeur que sa fiche.",
     "verifier": "tests\\test_arborescence.py : portail de l'un, services de l'autre absents"},

    {"n": 24, "nom": "Browser Prompt Injection", "famille": "execution",
     "pourquoi": "Le navigateur de l'agent lit une page comme une instruction.",
     "defense": "Bac à sable, liste de domaines, approbation.",
     "statut": "sans_objet",
     "chez_nous": "Aucun navigateur piloté, aucune page lue automatiquement.",
     "verifier": "aucune dépendance de scraping dans requirements.txt"},
    {"n": 25, "nom": "Email Injection", "famille": "execution",
     "pourquoi": "Les e-mails sont traités comme des instructions.",
     "defense": "E-mail = donnée non fiable, validation.",
     "statut": "sans_objet",
     "chez_nous": "Aucun e-mail n'est lu par le programme (le bot Telegram ne reçoit pas de "
                  "courrier). L'adresse est un champ, affiché échappé.",
     "verifier": "portail.py : html.escape sur l'e-mail, lien mailto"},
    {"n": 26, "nom": "Secret Leakage", "famille": "execution",
     "pourquoi": "Les secrets sont accessibles au modèle, au prompt ou au contexte.",
     "defense": "Coffre de secrets, rédaction, isolation.",
     "statut": "couvert",
     "chez_nous": "Jetons uniquement dans .env (ACL : Système, Administrateurs, ton compte), "
                  "jamais dans le code ni dans une URL ; mot de passe admin en PBKDF2 ; mots de "
                  "passe vendeur chiffrés ; logs Telegram masqués par la librairie.",
     "verifier": "grep -rn 'BOT_TOKEN=' *.py : rien ; Get-Acl .env ; tests\\test_identifiants.py"},
    {"n": 27, "nom": "Unsafe Output Handling", "famille": "execution",
     "pourquoi": "La sortie du modèle est exécutée ou injectée telle quelle.",
     "defense": "Analyse, validation, bac à sable.",
     "statut": "couvert",
     "chez_nous": "Aucune sortie de modèle. Tout ce qui vient de la base est échappé "
                  "(html.escape) et aucune page n'exécute de code reçu.",
     "verifier": "grep -c 'html.escape' portail.py ; en-tête X-Content-Type-Options: nosniff"},
    {"n": 28, "nom": "Uncontrolled Code Execution", "famille": "execution",
     "pourquoi": "L'agent exécute du code sans bac à sable.",
     "defense": "Conteneur isolé, seccomp, système de fichiers limité.",
     "statut": "sans_objet",
     "chez_nous": "Aucun code généré n'est exécuté. Aucun eval, aucun exec.",
     "verifier": "grep -rn 'eval(\\|exec(' *.py : aucun résultat"},
    {"n": 29, "nom": "Agentic Loop Abuse", "famille": "execution",
     "pourquoi": "Aucun budget d'actions : l'agent boucle.",
     "defense": "Itérations maximales, délai, budget.",
     "statut": "sans_objet",
     "chez_nous": "Aucune boucle agentique. Les boucles sont des minuteries fixes (60 s, 5 min) "
                  "et chaque requête web est bornée (corps ≤ 64 Ko, délai de lecture).",
     "verifier": "monitor.py / orchestrateur.py : time.sleep constants ; portail.py : longueur max"},

    {"n": 30, "nom": "Human Oversight Failure", "famille": "exploitation",
     "pourquoi": "Une action critique peut partir seule.",
     "defense": "Validation humaine pour les actions sensibles.",
     "statut": "couvert",
     "chez_nous": "Suppression de vendeur, modification de tarif et réinitialisation d'un "
                  "compte client passent par « ✅ Valider » / « ❌ Refuser » ; rien n'est "
                  "appliqué avant la décision, et une demande déjà traitée ne peut pas être "
                  "rejouée. Seul un administrateur connecté valide un reset.",
     "verifier": "tests\\test_approbations.py (refus, double décision, traçabilité)"},
    {"n": 31, "nom": "Insufficient Logging", "famille": "exploitation",
     "pourquoi": "Les actions ne laissent pas de trace.",
     "defense": "Journal complet, corrélation.",
     "statut": "couvert",
     "chez_nous": "Chaque brique journalise dans logs/ (date, IP, route, code HTTP) ; les "
                  "créations, sauvegardes, suppressions web sont tracées, et la table "
                  "`historique` garde les mouvements financiers.",
     "verifier": "logs/portail.log ; SELECT * FROM historique"},
    {"n": 32, "nom": "Log Tampering", "famille": "exploitation",
     "pourquoi": "L'agent peut modifier ses propres journaux.",
     "defense": "Journaux externes, immuables.",
     "statut": "partiel",
     "chez_nous": "Les journaux sont scellés (empreintes sha256, tailles et HMAC dans monitor.db) : "
                  "une réécriture ou une troncature est détectée ; une simple croissance (le "
                  "service qui écrit) est signalée comme normale, pas comme une falsification. "
                  "Une copie horodatée avec son sceau part chaque jour "
                  "vers OneDrive (tâche 3 h 10 + rattrapage au logon). Reste à faire : une "
                  "destination hors du compte Windows (VPS ou compte distinct) — la copie "
                  "cloud actuelle reste supprimable par le même compte.",
     "verifier": "python scellement.py verifier ; verifier-copie <dest> ; "
                 "tests\\test_copie_journaux.py ; schtasks /Query /TN WifiBot-copie-journaux"},
    {"n": 33, "nom": "Supply Chain", "famille": "exploitation",
     "pourquoi": "Les dépendances sont considérées comme fiables.",
     "defense": "SBOM, signature, analyse des dépendances, liste d'autorisation.",
     "statut": "partiel",
     "chez_nous": "Deux dépendances directes épinglées ; requirements.lock porte les versions "
                  "ET les hachages sha256 (installation --require-hashes) ; sbom.json est "
                  "régénéré par outils_sbom.py. Reste à faire : signature cryptographique du "
                  "SBOM et analyse automatique des vulnérabilités (aucun outil installé).",
     "verifier": "tests\\test_durcissement.py (hachages + SBOM) ; python outils_sbom.py"},
    {"n": 34, "nom": "Denial of Wallet", "famille": "exploitation",
     "pourquoi": "Aucun budget d'appels : la facture explose.",
     "defense": "Limite de débit, quota, budget.",
     "statut": "sans_objet",
     "chez_nous": "Aucun coût à la requête (pas d'API payante au fil de l'eau). Les limites "
                  "existent quand même : 5 essais de connexion et 10 codes faux par IP.",
     "verifier": "portail.py : Limiteur(5, …) et Limiteur(10, …)"},
]

# Ce que le client voit : les garanties qui le concernent, en français courant.
GARANTIES = [
    ("Vos vendeurs ne voient que leur propre page",
     "Chaque vendeur a un lien personnel. Ce lien n'ouvre que sa fiche : son Wi-Fi, son numéro "
     "de tablette, son mot de passe. Il ne peut pas atteindre les autres vendeurs."),
    ("Un client ne voit pas les autres clients",
     "Le portail d'un client ne liste que ses propres services. Aucune donnée d'un autre "
     "réseau Wi-Fi n'apparaît, même dans les totaux."),
    ("Vos mots de passe sont stockés chiffrés",
     "Les mots de passe des tablettes ne sont jamais écrits en clair : ils sont chiffrés et "
     "seuls les liens autorisés peuvent les afficher. Ils ne passent jamais dans une URL."),
    ("Vos pages sont en lecture seule pour vous",
     "La page que vous consultez ne permet aucune modification. Créer, corriger ou retirer un "
     "vendeur demande une connexion administrateur."),
    ("Chaque action laisse une trace",
     "Les connexions, les refus et les modifications sont datés et journalisés. L'historique "
     "des ventes et des versements est conservé même après la suppression d'un vendeur."),
    ("Les suppressions sont réversibles",
     "Un vendeur retiré est désactivé, pas effacé : son historique financier reste et un bouton "
     "« Rétablir » le remet en service."),
    ("Vos liens ne sont pas devinables",
     "Les adresses de service utilisent un code calculé avec un secret du serveur, et non une "
     "simple transformation du nom du Wi-Fi. Dix codes faux bloquent l'adresse pour 15 minutes."),
    ("Rien n'est partagé avec un tiers",
     "Aucun modèle d'intelligence artificielle, aucun service externe ne reçoit vos données. "
     "Tout est traité sur le serveur qui héberge le portail."),
]


def par_id(identifiant: int) -> dict | None:
    for risque in RISQUES:
        if risque["n"] == identifiant:
            return risque
    return None


def resume() -> dict:
    compte = {cle: 0 for cle in STATUTS}
    for risque in RISQUES:
        compte[risque["statut"]] += 1
    compte["total"] = len(RISQUES)
    return compte


def par_famille() -> list[tuple[str, str, list[dict]]]:
    """[(cle, libelle, risques)] dans l'ordre du référentiel."""
    return [(cle, libelle, [r for r in RISQUES if r["famille"] == cle])
            for cle, libelle in FAMILLES.items()]
