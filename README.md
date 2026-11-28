# WifiBot — bots Telegram « licences prépayées » + surveillance

Deux bots, un service :

| Brique | Rôle | Fichier |
|---|---|---|
| Service de surveillance | écoute sur `http://127.0.0.1:8099/`, reçoit les battements de cœur | `monitor.py` |
| Bot client @MILLION_WIFI_bot | menus cliquables : vendeurs, tickets, coûts, versements, bilan | `bot_client.py` |
| Bot surveillance @SURVEILLANCE_WIFI_bot | liste l'état de tous les bots clients, alerte hors ligne | `bot_surveillance.py` |

## Démarrage

    demarrer_tout.vbs            (sans fenêtre, comme les autres outils du poste)

ou, à la main, un terminal par brique :

    1_monitor.bat
    2_bot_client.bat
    3_bot_surveillance.bat

Journal de chaque brique : `logs\*.log`. Les jetons Telegram sont masqués à l'écriture
(`<jeton>`) : httpx les fait passer dans l'URL de chaque appel, sans filtre ils finissaient
en clair dans les journaux.

## Menus du bot client

    /start
    ├── 👤 Vendeurs        ➕ Créer · 🔎 Rechercher (nom / prénom / téléphone / zone / e-mail) · 📋 Lister
    │                        Créer / Modifier = fiche en cases monospace alignées :
    │                          Nom     : [ ✅ KOUASSI              ]   ⬜ = vide
    │                          Prénom  : [ ✅ Alain                ]   ✅ = renseigné
    │                          Numéro  : [ ⬜                     ]   crochets alignés
    │                        Boutons sous les cases : ✅ Enregistrer · ✏️ Modifier · 🗑 Supprimer · ⬅️ Retour
    │                        « ✏️ Modifier » ouvre le sélecteur de case (un bouton par champ)
    │                        fiche : ➕ lot · 🎟 tickets · 💵 versement · 📦 stock · ✏️ Modifier · 🗑 Supprimer
    │                                · 📤 Récapitulatif client (texte prêt à transférer)
    ├── 🎟 Tickets         ➕ Créer un ticket (500/1000/3500 → vendeur → quantité)
    ├── 💰 Coûts           grille 500 = 1 jour, 1000 = 7 jours, 3500 = 30 jours (✏️ modifiable)
    ├── 🧾 Versements      ➕ Enregistrer · 📊 Dettes
    ├── 📈 Bilan           par vendeur · global · historique
    └── 🩺 Statut          compteurs + dernier battement vers la surveillance

Les commandes historiques marchent toujours : `/donner /couper /stock /verser /bilan`.

Règles métier : créer un ticket décrémente le stock et ajoute `prix × quantité` à la dette du
vendeur ; un versement réduit la dette (trop-perçu signalé) ; `/monid` donne ton identifiant
Telegram à mettre dans `config.ADMIN_IDS` pour restreindre l'accès.

## Surveillance

Le bot de surveillance propose les mêmes cases : `/start` → **➕ Nouveau vendeur** ouvre le
formulaire ci-dessus, **👥 Vendeurs** liste les fiches existantes. Les deux bots partagent
`formulaire.py` et écrivent dans la même base (`config.DB_CLIENT`), donc un vendeur créé depuis
la surveillance est immédiatement visible dans le bot client.

Deux liaisons distinctes, aucune ne passe par Telegram d'un bot à l'autre (l'API l'interdit) :

- **battement de cœur** toutes les 60 s : `POST /heartbeat` (vendeurs, tickets, dette, encaissé) ;
- **bus d'événements** : chaque action réussie publie `POST /event` (`VENDEUR_CREE`,
  `LOT_ATTRIBUE`, `TICKETS_CREES`, `VERSEMENT`) avec vendeur, montant et détail ;
- le bot de surveillance lit ces événements toutes les 15 s et les pousse aux abonnés
  (bouton « 🕓 Dernières actions », alerte quand un bot passe hors ligne après 180 s).

Endpoints : `GET /bots`, `GET /events?since=<id>`, `GET /etat?zone=<zone>`, `GET /agents`,
`GET /health`, `GET /` (tableau de bord HTML).

## Tests (hors ligne, aucun appel Telegram)

    .venv\Scripts\python.exe tests\test_core.py            # base + règles métier + claviers
    .venv\Scripts\python.exe tests\test_parcours.py        # parcours complet des boutons
    .venv\Scripts\python.exe tests\test_identifiants.py    # tablette, mdp chiffré, codes de lien
    .venv\Scripts\python.exe tests\test_espace_client.py   # cloisonnement + temps réel + 429
    .venv\Scripts\python.exe tests\test_arborescence.py    # client → service → vendeur, CRUD
    .venv\Scripts\python.exe tests\test_securite.py        # 34 risques, statuts, page client
    .venv\Scripts\python.exe tests\test_incidents.py       # corrélation, mémoire, budget, anti-doublon
    .venv\Scripts\python.exe tests\test_suivi.py           # suivi, codes par client, compte admin
    .venv\Scripts\python.exe tests\test_evts.py            # bus d'événements, sessions, migration

Chaque fichier de `tests\` est autonome (code 0 = tout vert) :

    for f in tests\test_*.py; do .venv\Scripts\python.exe $f || break; done

### Vérifications « aucun modèle de langage » (référentiel, points 1 à 7)

    grep -rn "TOKEN" --include="*.py" . | grep -v ".venv"   # des noms lus depuis .env, aucune valeur
    grep -rEn "[0-9]{8,10}:[A-Za-z0-9_-]{30,}" --include="*.py" .   # aucun jeton en dur (vide)
    .venv\Scripts\python.exe tests\test_core.py
    .venv\Scripts\python.exe tests\test_espace_client.py
    .venv\Scripts\python.exe tests\test_arborescence.py

`.env` est ignoré par Git (`.gitignore`) et absent de l'index : les secrets ne sont pas
versionnés. Les trois tests prouvent la normalisation des champs, le rejet des écritures
invalides et l'isolation par vendeur/service. **pytest n'est pas utilisé** : chaque test est un
script autonome, lancé avec le python du venv (code 0 = vert).

## Audit des failles (outil, lecture seule)

    .venv\Scripts\python.exe audit_failles.py          # constats, code 1 si au moins un
    .venv\Scripts\python.exe audit_failles.py --json

Trois constats, tous prouvables : secret en clair dans le code (motif de jeton ; la valeur n'est
jamais recopiée dans le rapport), ACL Windows trop large sur `.env` / `*.db` (via `icacls`, pas via
le mode POSIX), socket en écoute hors boucle locale sur un port du projet. **Aucune correction
automatique** : sous Windows, `os.chmod(0o600)` ne touche pas l'ACL — le mode reste `0o666` — donc
un correcteur qui l'applique annonce « résolu » sans rien changer. Journal : `logs/audit-securite.log`
et événement `AUDIT_SECURITE` sur le bus. Couvert par `tests\test_audit_failles.py`.

## Points de vigilance

1. **Un seul process par jeton Telegram.** Deux instances qui font `getUpdates` se renvoient des
   `409 Conflict` et des messages se perdent. `verrou.py` bloque la deuxième instance locale
   (fichier `.lock` + pid vivant) ; un poller distant, lui, ne peut pas être bloqué : il faut
   l'arrêter ou régénérer le jeton dans @BotFather.
2. **`config.py` lit les jetons depuis `.env`** (aucune valeur en dur dans le code) : ne pas
   versionner `.env`, ne pas le copier sur un dépôt ; ACL restreinte (voir « Durcissement »).
   Pour restreindre l'usage, remplir `ADMIN_IDS`.
3. Le service de surveillance n'écoute que sur la machine (`127.0.0.1:8099` par défaut ; `WIFIBOT_BIND` pour ouvrir explicitement, à ne faire que derrière un reverse proxy TLS).
4. Un bot client = une base `*.db` ; pour un autre client, dupliquer le dossier et changer
   `BOT_ID`, `BOT_LABEL`, `TOKEN_CLIENT` et `DB_CLIENT`.

## Jetons et configuration

Aucun jeton n'est écrit dans le code. `config.py` lit, dans cet ordre :

    1. l'environnement du processus (VPS : EnvironmentFile systemd)
    2. le fichier .env du dossier du projet (Windows / lancement manuel)
    3. sinon -> RuntimeError explicite qui dit où mettre la valeur

Fichiers :

    .env                 secrets réels, jamais commité (ACL Windows : HP seul)
    .env.example         modèle à copier
    .gitignore           exclut .env, *.db, logs/, .venv/

Variables : `BOT_TOKEN`, `SURVEILLANCE_TOKEN`, `BOT_ID`, `BOT_LABEL`, `ADMIN_IDS`,
`WIFIBOT_BIND` (127.0.0.1 par défaut), `WIFIBOT_PORT`, `WIFIBOT_MONITOR_URL`,
`WIFIBOT_HEARTBEAT`, `WIFIBOT_OFFLINE_AFTER`.

## Fonctionner « partout dans le monde »

- **Les bots n'ont besoin d'aucun port entrant** : ils utilisent le *long polling* Telegram
  (connexion sortante HTTPS). Dès qu'ils tournent sur un VPS joignable, n'importe qui dans le
  monde les utilise depuis Telegram, sans ouvrir de port ni de domaine.
- **Le service de surveillance (8099) reste local** (`127.0.0.1`). Pour consulter le tableau de
  bord à distance, ne pas l'exposer en clair : reverse proxy TLS (Caddy/nginx) ou tunnel
  Cloudflare, comme le reste du SOC.
- **Un seul emplacement actif par jeton** : PC ou VPS, jamais les deux (409 Conflict). Le verrou
  `.lock` empêche le doublon local, pas le doublon distant.

## Application sur le téléphone du client (PWA)

Le portail est une application installable : depuis Chrome (Android) ou Safari (iOS), le client
ouvre son lien puis « Ajouter à l'écran d'accueil ». Il obtient une icône **Million Wifi**
(`WIFIBOT_APP_CLIENT`) qui s'ouvre en plein écran, sans barre d'adresse.

L'application **ne demande jamais l'adresse IP d'un routeur ni des identifiants Mikhmon** : le
serveur, c'est l'adresse par laquelle la page a été ouverte. Faire saisir l'IP du MikroTik et un
compte administrateur donnerait à chaque client les droits admin de son routeur (et ferait
transiter ces identifiants par le navigateur, cf. #26). L'identification se fait par le lien
`/s/<code>` ou par le nom du Wi-Fi + mot de passe, et cinq échecs bloquent le compte.

- Trois routes **publiques** (le navigateur les demande hors session, elles ne portent aucune
  donnée) : `GET /manifest.webmanifest`, `GET /sw.js`, `GET /icone-192.png` / `GET /icone-512.png`
  (fichiers dans `static/`). `portail.manifeste(demarrer)` construit le manifeste.
- `?demarrer=/s/<code>` (ou `/client/<...>`) fait ouvrir directement la page du client par
  l'icône. Toute autre valeur retombe sur `/` : une page protégée n'entre jamais dans le
  manifeste (`portail.DEMARRAGE_CLIENT`).
- Le service worker `sw.js` **ne met rien en cache** : il relaie chaque requête au réseau et rend
  « Hors connexion » (503) s'il n'y arrive pas. Un cache de page figerait des chiffres de ventes.
- HTTPS obligatoire pour l'installation réelle (ou `localhost`). Sur `http://<ip-lan>:8100` le
  navigateur crée seulement un raccourci : c'est le tunnel public qui rend l'application
  installable depuis n'importe quelle ville.
- Le client n'installe ni Tailscale ni VPN : l'adresse publique est fournie par le tunnel côté
  serveur (Cloudflare Tunnel / Tailscale Funnel / ngrok), le téléphone ne fait qu'ouvrir une URL.

## IP réelle derrière un tunnel (Cloudflare, Funnel, ngrok)

Derrière un tunnel, toutes les requêtes arrivent au portail depuis `127.0.0.1` : le journal ne
disait plus qui venait, et le limiteur d'essais (5 mot de passe ratés / 15 min) devenait **global**
— cinq erreurs depuis n'importe où bloquaient tout le monde, l'administrateur compris.

`portail.ip_du_client(pair, entetes)` tranche, et `_ip()` est le point unique que lisent le
journal, les deux limiteurs et le bus d'événements :

- l'en-tête `CF-Connecting-IP`, puis `X-Real-IP`, puis `X-Forwarded-For` (première IP de la liste)
  est lu **uniquement si le pair est la boucle locale** (`127.0.0.0/8`, `::1`) ;
- tout autre pair (poste du réseau local, accès direct) est cru sur parole : un en-tête distant
  serait un moyen trivial de choisir son IP et d'échapper au limiteur ;
- une valeur qui n'est pas une IP (`abc`, `1.2.3.4<script>`, liste vide) est ignorée et le pair
  reste la réponse — l'en-tête finit dans le journal et dans `ACCES_REFUSE`, donc il est validé.

Preuve en une commande (tunnel ouvert) : lancer `GET /` sur l'URL publique puis lire
`logs/portail.log` ; la ligne doit porter l'IP publique du visiteur, pas `127.0.0.1`.

## Annuaire des vendeurs d'un service (bouton « 👥 Mes vendeurs »)

Le client a un bouton qui ouvre l'annuaire de son service : un tableau **N° · Identifiant · Nom ·
Prénom · Civilité · Téléphone · E-mail · Ajouté le**, trié par nom, numéroté de 1 à N, une ligne
par vendeur actif. Téléphone et e-mail sont cliquables (`tel:` / `mailto:`), une coordonnée
absente affiche `—`.

- Deux entrées, un seul rendu (`portail.page_vendeurs_service`) : `/s/<code>/vendeurs` par le
  lien jeton du client, `/service/<slug>/vendeurs` par session (sans session → retour à `/`).
- Le bouton est dans la barre de la page `/s/<code>` et sous « Vendeurs du service » dans
  `/service/<slug>`.
- La date d'ajout vient de `vendeurs.cree_le` (exposé par `core.fiche_vendeur`), pas d'une date
  recalculée.
- **Ni mot de passe ni numéro de tablette** sur cette page : ils restent sur la fiche personnelle
  de chaque vendeur (`/client/<code>`). Un service inconnu rend 404, jamais une page vide.

## Bouton « 🖨️ Imprimer » (y compris dans Telegram)

`href="javascript:window.print()"` ne fait **rien** dans le navigateur intégré de Telegram : les
URL `javascript:` y sont bloquées et `window.print` n'y existe pas. Le bouton paraissait mort côté
client. Toutes les pages passent maintenant par `portail.bouton_imprimer(pdf)` :

- le bouton est un vrai `<button>` (même style que les autres), il appelle `imprimer_page(this)` ;
- `imprimer_page()` détecte le navigateur intégré (`window.TelegramWebviewProxy` présent, ou
  `window.print` absent) et ouvre alors le **PDF de la même page** (`data-pdf`), seule sortie qui
  fonctionne partout ; hors navigateur intégré, il appelle `window.print()` ;
- le repli est branché sur les deux pages client : `/s/<code>/pdf` et `/client/<code>/pdf`
  (vérifiés : 200 `application/pdf`). Les fiches agent / vendeur et les rapports n'ont pas de PDF :
  un message explicite s'affiche au lieu d'un bouton muet.

Même règle pour le presse-papiers : `copier()` retombe sur une sélection + `execCommand` et, si la
copie échoue, affiche « ✂️ Sélectionné — copie manuelle » au lieu de mentir avec « Copié ».

## Plateforme du client : mot de passe, connexion, cloisonnement

Le client qui ouvre son lien arrive sur **sa** plateforme, jamais sur l'administration :
`/client/login?wifi=<NOM>` puis `/mon-espace`. Son cookie de session (`sesscli`) est un jeton
signé préfixé `client:` qui porte aussi l'étiquette de session du compte
(`client:<NOM>:<tag>`, voir plus bas) — il n'ouvre ni `/dashboard`, ni `/comptes`, ni la
moindre page admin.

Première visite, deux choix (`portail.page_client_login`) :

1. **garder le mot de passe de son routeur MikroTik** — quand l'administrateur a enregistré le
   routeur du client (`/comptes/routeurs`), son mot de passe est proposé masqué et coché en
   premier ; à défaut, **le mot de passe de son Wi-Fi** (tablettes de ses vendeurs,
   `core.mot_de_passe_wifi`) est proposé, également masqué. Sans l'un ni l'autre, l'option est
   désactivée avec le motif ;
2. **créer un nouveau mot de passe** — 8 caractères minimum, confirmation identique exigée.

Connexion : bon mot de passe → `/mon-espace` ; mauvais → « Mot de passe incorrect (n/5) », et au
5e essai l'adresse est bloquée 15 minutes (même limiteur que l'admin). Depuis le verrou par
compte (`tentatives_client`), cinq échecs bloquent aussi **le compte lui-même** 15 minutes : le
blocage ne se contourne pas en changeant de réseau, et le bon mot de passe est refusé pendant le
blocage. Un succès remet le compteur à zéro.

`/mon-espace` ne rend que SES données (`portail.resume_client`) : ses vendeurs, groupés par zone,
leurs tickets 30 j, leur vendu, leur solde. Aucun vendeur, aucun chiffre d'un autre Wi-Fi.
`/client/logout` efface le cookie.

### Réinitialisation sans ouvrir la session du client

Le client qui a oublié son mot de passe n'a plus besoin de l'administrateur pour entrer dans
son compte, et l'administrateur n'a plus besoin de « se connecter à sa place ». Trois étapes,
aucune ne donne de privilège au navigateur du client :

1. **Demande** — sur l'écran de connexion, « Mot de passe oublié ? » mène à
   `GET /client/reinit?wifi=<NOM>` ; le bouton `POST /client/reinit` crée une demande
   `en_attente` et **ne change aucun mot de passe**. La page reste joignable même quand le
   limiteur a bloqué l'adresse après cinq mauvais mots de passe (sinon le client bloqué ne
   pourrait pas demander d'aide) ; la demande a ses propres limites, par Wi-Fi
   (`core.MAX_DEMANDES_HEURE`) et par IP (`core.MAX_DEMANDES_IP_HEURE`), et une demande en
   attente n'est jamais dupliquée.
2. **Approbation** — `GET /comptes` affiche les demandes en attente en tête de page.
   « ✅ Approuver » (`core.approuver_demande_reinit`) rend un lien `/client/reinit/<jeton>`
   affiché **une seule fois** (seule l'empreinte SHA-256 est stockée), valable 15 minutes ;
   approuver de nouveau annule l'ancien lien. « ✕ Refuser » ne change rien. Chaque demande
   publie `DEMANDE_REINIT` sur le bus : le bot de surveillance prévient ses abonnés.
3. **Nouveau mot de passe** — le lien ouvre un formulaire (8 caractères minimum,
   confirmation identique). Le jeton est consommé **atomiquement** (`core.consommer_jeton_reinit`,
   `UPDATE ... WHERE statut = 'approuvee'`) avant l'écriture : un lien ne sert qu'une fois,
   deux clics simultanés n'en laissent passer qu'un. L'ancien mot de passe est refusé
   immédiatement et les autres clients ne bougent pas.

Un jeton expiré, déjà utilisé, refusé ou inventé rend la **même** page 410 : rien à deviner.

La réinitialisation **coupe aussi la session ouverte** : `comptes_client.session_tag` est
renouvelée à chaque écriture de mot de passe (réinitialisation, « 🔁 Nouveau » de
l'administrateur, suppression), et le cookie `sesscli` porte cette étiquette
(`client:<NOM>:<tag>`). Un cookie émis avant le changement reste signé mais son étiquette ne
correspond plus : `/mon-espace` et les liens `/s/<code>` renvoient vers la connexion. Les
comptes créés avant l'ajout de la colonne ont une étiquette vide ; leur session reste valable
jusqu'au prochain changement de mot de passe.

Tous les bandeaux `_flash` échappent désormais leur texte : `err=` dans l'URL ne peut plus
injecter de HTML (`/client/login?...&err=<script>` était réfléchi tel quel).

**Le lien du client (`/s/<code>`) exige ce mot de passe.** Sans session client valide pour ce
Wi-Fi, `/s/<code>`, `/s/<code>/vendeurs` et `/s/<code>/pdf` renvoient vers
`/client/login?wifi=<NOM>&suite=<page>` ; après création ou saisie du bon mot de passe, le client
retombe exactement sur la page demandée (`?suite=` n'accepte qu'un chemin `/s/...`, sinon
`/mon-espace` — pas de redirection ouverte). Un jeton administrateur n'ouvre pas le lien client, et
la session d'un client n'ouvre pas le lien d'un autre Wi-Fi. Conséquence : les liens déjà envoyés
aux clients ne s'ouvrent plus tant qu'ils n'ont pas créé leur mot de passe — c'est voulu.

Côté administration, `GET /comptes` (bouton « 🔑 Mots de passe clients » sur le tableau de bord)
liste **tous** les mots de passe, groupés par zone, avec un filtre par zone, « 🔁 Nouveau »
(génère et affiche un mot de passe neuf) et « 🗑 » (le retire, le client en recréera un).

`GET /comptes/routeurs` (bouton « 📡 Routeurs des clients ») fait de même pour les routeurs
MikroTik **par client** : hôte, compte API et mot de passe, une ligne par client, groupées par
zone, avec filtre par zone, « 💾 Enregistrer » et « 🗑 ». Les colonnes sont
`clients_wifi.mikrotik_hote`, `mikrotik_utilisateur` et `mikrotik_mdp` (chiffré) : sans elles,
tout passait par le routeur global `MIKROTIK_HOST` du `.env`. Un mot de passe laissé vide
conserve celui déjà enregistré (on peut corriger l'hôte sans connaître le mot de passe) ;
`core.routeur_client` / `core.mot_de_passe_mikrotik` les relisent, `core.clients_routeurs` les
rend par zone.

- Stockage : `comptes_client` garde l'empreinte PBKDF2 (vérification) **et** une copie chiffrée
  (`core.chiffrer`) que seule cette page déchiffre. C'est ce qui permet de redonner un mot de
  passe oublié — contrepartie assumée : qui a la machine et la clé peut les lire.
- La clé est celle des identifiants vendeur (`PORTAL_SECRET` / `ADMIN_PASSWORD_HASH`) : la changer
  rend les copies illisibles (l'admin regénère alors un mot de passe).

## Mes tickets (espace client)

`GET /mes-tickets` — page « 🎟 Mes tickets » de la plateforme client, derrière le même mot de passe
(sans session `sesscli` → retour à `/client/login`). Boutons depuis `/mon-espace` et depuis la barre
du lien `/s/<code>`.

- Tableau **N° · Ticket · Coupure · Durée · Vendeur · Émis le · Utilisé le · État** (🟢 disponible,
  ✅ utilisé/vendu, ⚠️ expiré), les plus récents d'abord ; compteurs Disponibles / Utilisés /
  Expirés / Total en tête.
- `core.tickets_du_client(db, wifi)` filtre `tickets.client_wifi = <WIFI>` **et** rattache les
  anciennes lignes sans `client_wifi` par le vendeur, à condition qu'il appartienne à ce Wi-Fi :
  un ticket d'un autre client ne peut pas apparaître (testé dans les deux sens).
- `core.compte_tickets_client(db, wifi)` donne les comptes par état.
- La page n'affiche **que** ces tickets : aucun tableau V/A/M, aucun agent interne, aucun lien
  vers l'administration (vérifié par test).

## Contrat client et synchronisation globale (bot de surveillance)

Il n'y a **pas** de fichier maître à maintenir : le contrat commun vit dans le code
(`core.CONTRAT_CLIENT`), donc la règle et sa version ne peuvent pas diverger. Son empreinte
(`core.empreinte_contrat()`, 12 caractères) change dès qu'une règle change.

Ce que le contrat exige de chaque client : civilité renseignée (MR/MME/MLLE), nom du client,
ville/zone, accès à sa plateforme (mot de passe défini).

- `core.ecart_client(db, wifi)` → `au_niveau` ou `en_retard` + motifs lisibles.
- `core.tableau_conformite(db)` → tous les clients + compteurs.
- Portail : `GET /conformite` (session) — une ligne par client, groupée par zone, avec le statut
  et les motifs ; bouton « ✅ Conformité des clients » sur le tableau de bord.
- Bot de surveillance : `✅ Conformité` (lecture) et `🔄 Synchroniser les clients`, tous deux dans
  `clavier_bots`. Le second **ne modifie rien** : il crée une approbation `SYNCHRO_CLIENTS`.
  Le contrat n'est appliqué que dans la branche `ap:ok`, une seule fois, puis le compte-rendu part
  au chat demandeur (`Client : OK` / `Client : en retard (motif)`).
- Corrections appliquées, **sûres uniquement** : une civilité libre déjà présente est ramenée à
  MR/MME/MLLE (« Monsieur » → MR, « M » → MR), le téléphone est normalisé, le pays vide reçoit la
  valeur par défaut. Une civilité **vide reste vide** (jamais devinée), un nom n'est jamais
  réécrit, aucun mot de passe n'est créé par la synchronisation : ces décisions restent humaines,
  et le client concerné apparaît « en retard » avec son motif.

## Audit de non-fuite côté client (`/audit`)

Rapport **en lecture seule** qui rejoue, sur les vraies pages client, les contrôles des tests :
`audit_client.py` rend en mémoire les quatre pages d'un client (lien `/s/<code>`, annuaire des
vendeurs, `/mon-espace`, `/mes-tickets`) et y cherche :

- des **marqueurs internes** : `V/A/M`, totaux d'administration (`Total manquant`, `Total vendu (`),
  noms d'agents (`Orchestrateur`, `agent_id`), liens vers `/dashboard`, `/comptes`, `/conformite`,
  `/service/`, `/audit` ;
- les **données d'un autre client** : son nom Wi-Fi, le code de service d'un autre ;
- l'**accès non protégé** : sans session client, `/s/<code>`, `/s/<code>/vendeurs` et `/mes-tickets`
  doivent répondre 302 — un 200 est signalé (`acces_non_protege`) ;
- les **invariants de données** : vendeur rattaché à un Wi-Fi inconnu, ticket d'un client inconnu,
  compte de plateforme sans client, code de service partagé entre deux clients.

Page `GET /audit` (session admin, bouton « 🔍 Audit côté client » sur le tableau de bord) :
compteurs `clients · pages rendues · anomalies`, une ligne par client, puis la liste des anomalies.
Si la sonde d'accès n'arrive pas à joindre le portail, le statut affiché devient
« accès non vérifié » (`partiel`) : le rapport ne prétend jamais être propre sans avoir vérifié.

Le module **ne corrige rien** : c'est un constat. Un test le prouve en comparant l'empreinte du
fichier de base et le nombre de lignes de chaque table avant/après (`tests/test_audit_client.py`).

## Accès administrateur (mot de passe)

Un seul rôle peut modifier ou supprimer : **l'administrateur**. Tout le reste est en lecture
(tickets, versements, bilan, récapitulatif client).

    /start                      -> écran « Accès réservé » + bouton « 🔑 Se connecter »
    envoie le mot de passe      -> session admin mémorisée (table admins), message supprimé

Ce qui est réservé à l'admin : créer / modifier / supprimer un vendeur, attribuer un lot,
modifier les tarifs, et les commandes `/donner`, `/couper`, `/verser`.

Le mot de passe n'est stocké nulle part en clair : `ADMIN_PASSWORD_HASH` contient une empreinte
PBKDF2-SHA256 (240 000 itérations, sel de 16 octets). Trois essais par 5 minutes et par chat.

Changer le mot de passe :

    .venv\Scripts\python.exe deploy\mot_de_passe.py
    -> coller ADMIN_PASSWORD_HASH=... dans .env (ou /etc/wifibot/wifibot.env), redémarrer

Révoquer une session admin :

    python -c "import sqlite3; c=sqlite3.connect('million_wifi.db'); c.execute('DELETE FROM admins WHERE chat_id=?', (ID,)); c.commit()"

## Convention de nommage (Wi-Fi d'abord, puis le vendeur)

Les identifiants sont normalisés à l'écriture : MAJUSCULES, alphanumérique et `_`,
sans accents ni caractères spéciaux (espaces et symboles deviennent `_`).

    "Kouamé Jean"        -> KOUAME_JEAN
    "Wi-fi /  Alino!!"   -> WI_FI_ALINO

Libellé complet produit par `core.libelle(nom_wifi, zone, nom, prenom)` — ordre
**Wi-Fi → Zone → Vendeur**, séparateur ` - ` :

    MILLION_WIFI - SOUBRE - KOUAME_JEAN
    WIFI_ALINO - ABIDJAN - YAO_MARIE
    MILLION_WIFI - SALIOU                  (zone absente : le segment disparaît)

Forme sans tiret équivalente (si un jour le client la demande) :
`MILLION_WIFI_SOUBRE_KOUAME_JEAN` — même `normaliser()`, même ordre, `_` au lieu de ` - `.

Il est utilisé dans les alertes de surveillance (champ `detail` des événements), en tête du
récapitulatif client et du bloc unifié du portail, pour que les mêmes noms se retrouvent dans
la base, les journaux, Telegram et le web.

## Envoi automatique des identifiants

Le vendeur reçoit ses identifiants **sans que personne ne les recopie** : Wi-Fi, nom du vendeur,
numéro de tablette, mot de passe, l'adresse de sa plateforme en lecture seule **et le lien de son
bot Telegram** (`https://t.me/<CLIENT_BOT_USERNAME>?start=<code_acces>`).

Sans ce dernier lien, le vendeur pouvait consulter la plateforme web mais son chat n'était jamais
rattaché : le bot client n'avait personne à qui livrer et la file `envois` restait pleine. Le lien
du bot ouvre `cmd_start` avec le code, rattache le chat (`core.lier_client`) et déclenche
immédiatement la livraison des envois en attente. Le code du lien est le même que celui de la
plateforme — `core.vendeur_par_code` le vérifie, un code périmé est refusé.

Quand un envoi est mis en file (table `envois` de la base client) :

    création d'un vendeur
    régénération du mot de passe (« 🔑 Régénérer »)
    modification de la tablette ou du mot de passe dans la fiche
    rétablissement d'une fiche supprimée

Qui livre : **le bot client**, et lui seul — c'est le seul que le vendeur a ouvert (son lien
`t.me/...?start=CODE`). Une création faite depuis le bot de surveillance est donc déposée en
file et part au tour suivant du bot client (60 s), ou dès que le vendeur ouvre son lien s'il ne
l'avait pas encore fait. Aucun chat rattaché = l'envoi attend, il n'est pas perdu.

Garde-fous :

- une seule ligne en attente par vendeur (pas de doublon si on modifie deux fois de suite) ;
- le mot de passe n'est stocké qu'en clair dans le message envoyé : en base il reste chiffré, et
  la file ne contient aucun secret ;
- trois échecs Telegram = on abandonne la ligne (pas de boucle infinie) ;
- suppression du vendeur = ses envois en attente sont annulés.

Renvoi manuel : « 🔐 Envoyer les identifiants » sur la fiche vendeur affiche le bloc à
transmettre et le remet en file. Si le vendeur n'a pas de chat rattaché, le message le dit
franchement au lieu d'annoncer un envoi qui n'aura pas lieu.

## Vitrine publique (générée par le réseau d'agents)

Le portail sert les pages marketing produites par le projet voisin `C:\Users\HP\Bureau\SEOAgents`,
sans rien générer lui-même :

    GET /vitrine/<slug du service>    la page publique (HTML autonome, CSS inclus)
    GET /vitrine/llms.txt             le résumé du site pour les modèles

Le slug est celui du service (`core.services` : Wi-Fi + zone) — donc la page service affiche un
bouton « 🌐 Voir la vitrine » dès qu'un fichier existe. Les fichiers sont lus à chaque requête :
republier une vitrine ne demande aucun redémarrage.

    .venv\Scripts\python.exe ..\SEOAgents\run_wifibot.py      # (re)génère les pages

Dossier source : `VITRINE_DIR` (par défaut `..\SEOAgents\sorties\wifibot`). Le slug est validé
(`[a-z0-9-]`) et le fichier doit exister : `/vitrine/../config` renvoie 404, pas un fichier du
projet. Aucun accès en écriture, aucune traversée de dossier.

## Créer un client depuis le portail

Sur le tableau de bord, le bouton **➕ Nouveau client** (au-dessus de l'arborescence) mène à
`/client/nouveau` : **civilité** (`Monsieur`, `Madame`, `Mademoiselle`), nom, prénom, **nom du
Wi-Fi** et **ville / zone**. Le client est écrit dans `clients_wifi` et apparaît **immédiatement**
dans l'arborescence client → service, avec 0 vendeur.

- `clients_wifi.civilite` est une colonne ajoutée par migration douce : une base ancienne est
  complétée à l'ouverture, sans perte. Les civilités admises sont `core.CIVILITES_CLIENT` ; toute
  autre valeur est refusée (`Civilité : Monsieur, Madame ou Mademoiselle.`).
- La civilité est **obligatoire à la création** : le select porte `required` et le serveur refuse
  un formulaire sans choix (« Choisissez la civilité du client… ») sans rien écrire. Un client
  existant créé avant cette règle garde sa civilité vide — le rouvrir avec le même Wi-Fi la
  complète.
- L'identité du client (`civilité + nom + prénom`) s'affiche sur les trois pages qui montrent un
  service : `/client/<slug>`, `/service/<slug>` et le lien de lecture seule `/s/<code>`
  (`portail.identite_client`). Quand la civilité ou les noms sont vides, aucune ligne n'est rendue.
- Rouvrir le formulaire avec le même nom de Wi-Fi met à jour la civilité et les noms : le champ
  vide ne remplace jamais une valeur existante (upsert avec `COALESCE`).
- `core.services()` ajoute les clients déclarés dans `clients_wifi` qui n'ont encore aucun vendeur
  (champ `declare: True`, chiffres à zéro). Une ligne sans ville n'apparaît pas : sans zone, il
  n'existe pas de service identifiable.
- Le portail du client (`/client/<slug>`) affiche l'identité en tête : `Monsieur KONE AWA · SOUBRE`.
- Le premier vendeur enregistré dans ce service le remplit ; le code `/s/…` est calculé comme pour
  les autres (Wi-Fi + zone), donc réutilisable tout de suite.

## Rechercher par zone

Bouton **🔎 Rechercher par zone** sur le tableau de bord → `/zones` (session obligatoire).
La saisie accepte une zone libre ou se choisit dans la liste des zones connues (villes des clients
+ zones des vendeurs). La recherche ignore accents et casse : `Soubré`, `soubre` et `SOUBRE`
donnent le même résultat, et `Bouaké` ne renvoie jamais les clients de `Soubré`.

Résultat : un tableau **N° · Nom · Prénom · Civilité · Numéro · Nom du Wi-Fi · Zone · Services
(liens) · Vendeurs**, une ligne par client, numéroté de 1 à N et trié par nom (accents et casse
ignorés). Le titre rappelle la zone, suivi du compte de clients et de vendeurs actifs.

- **Numéro** = `clients_wifi.telephone` (champ facultatif du formulaire « Nouveau client ») ;
  à défaut, les chiffres que porte déjà le nom du Wi-Fi (`WIFI_ALINO_0704963142` → `0704963142`,
  au moins 8 chiffres). Ni numéro ni chiffres = `—`, jamais un vide.
- `core.numero_dans_nom(nom_wifi)` porte cette lecture ; `client['numero']` est déjà calculé par
  `core.clients()` pour les autres vues.
- `core.clients_par_zone(db, zone)` rend les mêmes données en Python (ordre par slug : le tri
  alphabétique du tableau est fait au rendu, dans `page_zones`).

## Rapport des agents (bouton « 📄 Rapports »)

Disponible dans le bot client (menu admin) et dans le bot de surveillance, avec le même rendu :

    AGENT               ÉTAT          INTRUS RÔLES        RÉSEAU       AUTRES
    Agent Client        actif 12s     2      vendeurs 1   -            codes d12/v3/x0
    Agent MikroTik      inactif       -      -            absent       2 sessions
    Agent Orchestrateur actif 9s       -      -            -            0 anomalie
    Agent Portail       actif 10s     1      admins 1     -            3 fiches
    Agent Surveillance  actif 11s     -      abonnes 1    -            0 incident

- **Intrus** = refus d'accès sur 24 h (`ACCES_REFUSE`), par brique demanderesse.
- **Rôles** = chats vendeurs rattachés (bot client), comptes admin, abonnés de la surveillance.
- **Réseau** = « connecte » seulement si la brique MikroTik répond, sinon « absent ».
- **Autres** = codes disponibles/vendus/expirés, fiches, incidents ouverts, anomalie en cours.

**Verrou humain.** Le clic ne produit rien : il crée une demande `RAPPORT_AGENTS` dans
`approbations` (une seule par demandeur). Le tableau est **construit au moment du ✅**, pas au
clic, puis marqué « rapport envoye le … » — une demande ne peut pas être rejouée. Un non-admin
est refusé avant toute écriture. Le bouton reste réservé à l'admin : `ui.menu_principal(admin=False)`
ne l'affiche pas.

## Suivi, codes de tickets et compte admin

**Modèle.** Un client Wi-Fi = un nom de Wi-Fi (identité stable) + sa ville et son nom commercial
(table `clients_wifi`). Les vendeurs, tickets et codes s'y rattachent : rien n'est dupliqué.

    clients_wifi   nom_wifi, ville, nom_client, prenom_client
    vendeurs       ... wifi, zone, tablette, mdp_chiffre          (déjà en place)
    tickets        code, vendeur, coupure, ts, lot, client_wifi, statut, utilise_le
    comptes_admin  nom_wifi, login, empreinte (PBKDF2), maj_le, par

**Une vente = un code vendu.** Un code `disponible` est du stock : il ne compte ni dans le vendu
ni dans la dette. Il devient une vente par `vendre_code` (`utilise`, dette + prix), ou reste
`expire`. Les codes créés avant cette règle sont marqués `vendu` : le comportement d'avant est
conservé, sans double comptage.

    core.generer_lot(db, vendeur, wifi, coupure, quantite)   # codes uniques, lot horodaté
    core.vendre_code(db, code)                               # disponible -> utilise
    core.marquer_code(db, code, "expire" | "disponible")
    core.solde_codes(db, vendeur=..., client_wifi_nom=...)   # par statut + total

    /code KOFFI 200 20 MILLION_WIFI     # génère un lot (bot client), publie CODE_GENERE
    /code vendre MW200-802389           # encaisse la vente, publie CODE_VENDU

**Suivi par vendeur et totaux.** `core.suivi_vendeur(db, nom, periode)` rend le vendu de la
période (`jour`/`semaine`/`mois`) et les soldes avancé (versé) et manquant (dette), plus les codes
par statut. `core.suivi_global(db, periode)` ajoute la ligne **TOTAL**. Attention : `vendu` est
une période, `avancé` et `manquant` sont des soldes cumulés — on ne les additionne pas entre
périodes.

**Fenêtres de la page service.** `core.totaux_fenetre(db, jours, [vendeurs])` et
`core.totaux_service(db, service)` calculent, sur une fenêtre glissante et pour les seuls vendeurs
du service :

    Total vendu     2 jours · 5 jours · 30 jours
    Total avancé    2 jours · 5 jours · 30 jours      (versements de la fenêtre)
    Total manquant  2 jours · 7 jours · 1 mois / 30 jours
                    manquant = max(0, Total vendu − Total avancé) sur la même fenêtre

**Solde par coupure (vendeurs).** `core.solde_par_coupure(db, vendeur, periode)` rend, pour une
seule période, une ligne par coupure du barème (`core.coupures_tarifs`) : tickets, `vendu`, `verse`
et `solde`. La grille n'est jamais codée en dur : une coupure ajoutée à `tarifs` apparaît
automatiquement, à zéro tant qu'elle n'a rien vendu.

Le solde par coupure **n'existe pas en base** : les versements sont enregistrés globalement par
vendeur (`soldes`, `historique` type `VERSER`). Il est donc réparti au prorata des ventes de la
période, arrondi au franc, le reste d'arrondi allant à la ligne la plus grosse — la somme des
lignes égale ainsi le solde du vendeur sur la même fenêtre. Un versement supérieur aux ventes donne
des soldes à zéro, jamais négatifs. Cette convention est écrite sous le tableau du portail et dans
le bloc du bot ; ne pas présenter le chiffre comme une dette mesurée coupure par coupure.

    core.total_solde_coupures(lignes)                        # ligne de totaux
    ui.bloc_suivi(suivi)                                     # bloc « Par coupure » du bot
    portail.page_vendeur(...)                                # tableau Jour / Semaine / Mois
    core.soldes_groupe_par_coupure(db, [vendeurs], periodes)  # meme calcul pour une zone

Le tableau **Vendeurs** du tableau de bord porte, par vendeur : tickets et montant du jour,
solde jour / semaine / mois, et une colonne « Total par coupure (30 j) » qui liste, pour chaque
coupure du barème, le nombre de tickets, le montant vendu et le reste à verser. Le prorata est le
même que celui de la fiche vendeur ; la ligne « reste » n'est donc pas une dette mesurée coupure
par coupure mais la part de la dette du vendeur attribuée à cette coupure.

**Solde par zone.** `core.zones(db)` complète chaque zone de `solde` (jour, semaine, mois) et de
`coupures` (une ligne par coupure du barème, mêmes périodes). Le tableau de bord affiche trois
colonnes « Solde jour / semaine / mois » puis un tableau « Solde par zone et par coupure ».
Une zone sans vendeur actif rend des zéros : `soldes_groupe_par_coupure` court-circuite la liste
vide au lieu de laisser `totaux_fenetre` additionner toute la base.

**Clients, vendeurs et annuaire.** Le tableau de bord n'affiche plus que `Zone | Vendeurs` pour
les zones (les montants vivent dans le tableau « Solde par zone et par coupure »), puis un tableau
« Clients et leurs vendeurs » : zone, client (civilité, nom, prénom, numéro), nombre de vendeurs
actifs, et la liste des vendeurs avec nom, prénom et numéro.

    core.clients_detail(db)        # un client par Wi-Fi + ses vendeurs
    core.annuaire_clients(db)      # pays -> ville -> clients -> vendeurs
    core.vendeurs_sans_client(db)  # vendeurs actifs dont le Wi-Fi n'est rattache a personne
    GET /annuaire                  # page « Clients par ville et pays » (session obligatoire)

Le rattachement client → vendeurs se fait **par `vendeurs.wifi`**, jamais par la zone (deux
clients peuvent partager une ville). Une coupure, un vendeur actif dont le Wi-Fi ne correspond à
aucune fiche client est listé à part dans l'annuaire, section « Vendeurs sans client » : il est à
rattacher, on ne le devine pas. Le pays vit dans `clients_wifi.pays` (migration douce, défaut
« COTE D IVOIRE ») ; une mise à jour à vide ne l'écrase pas, et `definir_client_wifi(..., pays=)`
permet de le saisir.

**Recherche d'un vendeur.** `core.chercher_dans_service(db, service, motif)` compare **mot par
mot** dans « NOM PRÉNOM TÉLÉPHONE » : « BADA BADA » (la forme affichée dans la liste, copiée
telle quelle), « BADA 0749 » et « KOUAS » trouvent tous la fiche. Un motif dont un seul mot ne
correspond rend une liste vide, jamais un vendeur au hasard. La recherche est limitée aux vendeurs
du service, et **sans session ouverte elle ne calcule ni n'affiche aucun résultat** (sinon
`?q=BADA` répondrait à un visiteur anonyme). Un seul résultat redirige vers `/vendeur/<n>`, qui
exige lui aussi la session.

**Civilité : Mr / Mme / Mlle, choisie et non tapée.** Une seule source, `core.CIVILITES_CHOIX`
(`MR`, `MME`, `MLLE`) ; `CIVILITES_CLIENT` en découle — ne jamais le redéfinir ailleurs, sinon la
validation des fiches client se remet à accepter les libellés longs.

    core.normaliser_civilite("Madame")        # -> "MME"   (Mr, M., Monsieur, Mlle, Melle...)
    core.civilite_courte("MME")               # -> "Mme"    libelle des tableaux
    core.civilite_longue("MME")               # -> "Madame"  libelle des phrases

- Plateforme : `options_civilite()` alimente un `<select>` **et** pour le client (`/client/nouveau`)
  **et** pour le vendeur (`/vendeur/<n>`) ; plus aucun champ texte de civilité.
- Bot : « ✏️ Modifier → Civilité » affiche trois boutons (`ui.kb_civilite`, callbacks `f:v:MR`…),
  la saisie libre reste acceptée et normalisée pour les anciennes habitudes.
- Les fiches déjà en base (« Monsieur », « Madame », « M ») restent lisibles : elles ne sont pas
  réécrites d'office, `civilite_courte` retombe sur le bon code.
- `maj_vendeur` et `definir_client_wifi` normalisent la valeur reçue : une valeur libre (« Madame »,
  « Mr. ») est convertie, jamais stockée telle quelle ; une civilité inconnue est refusée.

**Formulaire vendeur du service.** « ➕ Enregistrer » crée la fiche dans CE service (zone + Wi-Fi
du service) et publie `VENDEUR_CREE` ; le lien ✏️ de la liste (ou `?modifier=<nom>`) précharge
nom, prénom, téléphone, e-mail et **numéro de tablette** ; « 💾 Modifier » écrit sur la fiche qui
porte ce nom (pas de doublon) et publie `VENDEUR_MODIFIE`. Le nom est en lecture seule en mode
modification : c'est la clé de la fiche.

**Lien client.** La page service affiche `PORTAL_URL/s/<code>` : lecture seule, limitée à ce
service (son Wi-Fi, sa zone, ses vendeurs, ses tickets, ses totaux). Aucun accès à un autre
service, aucune donnée d'identification vendeur (tablette / mot de passe).

`PORTAL_URL` est l'adresse que reçoivent les vendeurs et les clients, elle doit donc être joignable
depuis **leur** téléphone, pas depuis cette machine. Valeur en place :
`https://koffi.tail431606.ts.net:8444`, servie par `tailscale serve --https=8444
http://127.0.0.1:8100` — joignable de tout appareil du tailnet (le téléphone doit avoir Tailscale
connecté), rien d'ouvert sur Internet.

Ne pas y mettre l'adresse LAN : elle est distribuée en DHCP et change (`10.10.3.28` aujourd'hui,
`10.10.0.45` la veille), ce qui rend d'un coup tous les liens déjà envoyés caducs. Si un accès
public est nécessaire (clients hors tailnet), c'est un reverse proxy TLS (Caddy, Cloudflare Tunnel,
VPS) qui fournit l'adresse, pas l'IP de la machine. Garder `127.0.0.1` produit des liens qui ne
s'ouvrent que sur ce poste — c'est l'erreur à ne pas refaire.

**Compte admin par client.** Le mot de passe admin vit dans la table `comptes_admin`, pas dans le
`.env` du client :

    /admin MonMotDePasse2026    # définition depuis le bot de surveillance (haché, 8 car. min.)
    /admin off                  # retrait : l'accès repasse au mot de passe du .env

Quand un compte existe en base, il **prime** : le mot de passe du `.env` n'est plus accepté (bots
et portail). C'est le geste demandé : le compte est défini pour un client, puis retiré du client
pour être administré depuis la surveillance. Effacer le compte rend la main au `.env` — un repli
volontaire, pas un trou : sans compte et sans `.env`, l'accès est fermé.

## État réel de l'architecture (vérifié sur le code, 2026-11-23)

Cette section existe pour éviter qu'une session reparte d'idées fausses sur le découpage des briques.

- **Deux bases, séparées par usage.** `million_wifi.db` (vendeurs, tickets, soldes, sessions,
  approbations, envois, comptes admin) est la base métier ; `monitor.db` (agents, events,
  incidents, budget, subscribers) est la mémoire du service de surveillance. Une panne de la
  base métier ne doit pas aveugler le service qui surveille : la séparation est voulue.
- **Trois briques touchent la base métier**, toutes via `core` : `bot_client.py`,
  `bot_surveillance.py`, `portail.py`. `monitor.py` ne lit la base client qu'en lecture seule
  (route `/etat`). `orchestrateur.py` n'ouvre aucune des deux bases : il importe `monitor` et
  parle à Telegram.
- **Aucun droit d'écriture n'est appliqué.** Toutes les briques ouvrent le même fichier en
  lecture/écriture : pas de `mode=ro`, pas d'authorizer SQLite, pas de compte dédié (le
  `readonly` de `page_service` est un attribut HTML de champ). La répartition des écritures est
  une convention, pas un mécanisme — la restreindre par brique reste un objectif à coder.
- **Le bus a deux sens depuis le 2026-11-23** : `evts.publier` / `evts.acces_refuse` vers
  `POST /event`, et `evts.interroger` vers `GET /etat`. L'accusé de traitement est rendu par
  `evts.publier_id(...)`, qui renvoie l'identifiant d'événement attribué par le service (None si
  rien n'a été enregistré) ; `publier` reste le booléen utilisé partout ailleurs.
- **WifiBot n'est pas sans détection** : limitation des tentatives (3 par chat / 5 min côté bot,
  5 échecs sur 600 s puis 15 min de blocage par IP côté portail), masquage des jetons dans les
  journaux, bus `ACCES_REFUSE`, incidents corrélés avec mémoire et budget d'alertes. Il lui
  manque la couche SOC : collecte de journaux hétérogènes, corrélation multi-sources, threat
  intelligence, ingestion Wazuh. `securite.py` est une matrice documentaire de 34 risques ; il
  ne détecte rien.
- **Le SOC n'est pas ici** : l'application est `C:\CyberSOC` (Flask, `threat_analyzer.py`,
  `cybersoc.db`, `agents/` avec collector / analyzer / soar, `audit/`). `agent-lab` n'en détient
  qu'une entrée d'agent et les journaux (`cyber-soc-01.log`, `wazuh-02.log`) ; la matière Wazuh
  est aussi dans `Documents/security` (`soc-dashboard`, `soc-streamlit`, bilans). Toute couche
  Wazuh se code là-bas, jamais dans WifiBot.

## Bus d'événements (entrées, sorties, refus)

Un seul connecteur : `evts.publier(action, vendeur, montant, detail, bot_id)` envoie au service de
surveillance (`POST /event`), qui pousse aux abonnés. `evts.acces_refuse(origine, id, motif)`
résume un blocage. Un service arrêté ne casse jamais l'appelant (`publier` rend False).

    ACCES_AUTORISE   entrée acceptée (connexion portail, lien vendeur ouvert)
    ACCES_REFUSE     identifiant hors liste, mot de passe faux, adresse bloquée
    SESSION_OUVERTE  connexion hotspot détectée par le routeur (vendeur, code, IP)
    SESSION_FERMEE   sortie : le code n'est plus connecté (heure d'entrée conservée)
    CODE_GENERE      lot de codes créé
    CODE_VENDU       code encaissé (montant)
    COMPTE_ADMIN     compte admin défini ou retiré

`core.synchroniser_sessions_detail` rend le détail des entrées et des sorties ; le bot de
surveillance publie un événement par mouvement. Les tests n'écrivent jamais dans le bus réel.

## Lecture d'état inter-brique (`GET /etat`)

Le bus est en sens unique : une brique publiait sans jamais pouvoir demander. `GET /etat?zone=...`
apporte la réponse, en lecture seule et sans table nouvelle — l'état est calculé au moment de
l'appel dans `million_wifi.db` via `core`.

    {
      "ok": true, "ts": 1732340000, "zone": "Soubre", "trouve": true,
      "fenetres": [2, 5, 30],
      "services": [{"wifi": "...", "zone": "SOUBRE", "code": "...", "slug": "...",
                    "declare": false, "vendeurs": ["KOUASSI"],
                    "fenetres": {"2": {"vendu": 0, "avance": 0, "manquant": 0, "tickets": 0}, ...}}],
      "totaux": {"2": {...}, "5": {...}, "30": {...}},
      "mikrotik": {"etat": "NON CONFIGURE", "age_s": null, "dernier_ts": null}
    }

- Côté brique : `evts.interroger(zone, delai=3.0)` rend ce dict, ou **None** si le service est
  arrêté / hors délai. Il ne lève jamais, comme `publier`.
- Zone vide = tous les services. Correspondance neutralisée (accents, casse) comme la recherche
  par zone. Zone inconnue = `trouve: false` et des zéros, pas une erreur.
- `manquant` est toujours recalculé `max(0, vendu - avance)` **sur la même fenêtre**, y compris
  après addition des services.
- Un service déclaré sans vendeur rend des zéros, jamais le total des autres zones.
- MikroTik est un routeur global : l'état est au niveau de la réponse, pas par service.
  `MIKROTIK_HOST` vide ⇒ `NON CONFIGURE` ; sinon lu sur le dernier battement de l'agent `mikrotik`.
- Base client illisible (fichier absent, table manquante) ⇒ HTTP 503, `{"ok": false, "erreur": ...}`
  : la brique distingue « service arrêté » (None) de « données indisponibles ».
- Un service en cours qui n'a pas encore ce code rend 404 : `evts.interroger` rend alors None.

Côté affichage, le **tableau de bord du portail** porte un bloc « État consolidé » entre les
agents et les zones : `portail.etat_consolide()` appelle `/etat` (1,5 s de délai) et
`portail.bloc_etat_consolide()` rend un tableau monospace zone / Wi-Fi / vendeurs / 2-5-30 j
en vendu-avancé-manquant, la ligne TOTAL et l'état MikroTik horodaté. Si la liaison tombe, le
bloc affiche « État consolidé non lu : … » et le reste du tableau de bord (calculé en local)
s'affiche normalement : aucune page ne dépend de cette requête.

Deux règles de rendu, vérifiées sur capture : les largeurs de colonnes sont **calculées sur le
contenu** (jamais figées), les montants sont alignés à droite et les noms trop longs coupés avec
une ellipse — un montant à sept chiffres (`1 250 000`) ne décale donc plus les colonnes voisines.
`?zone=...` filtre la vue : `/dashboard?zone=Soubre` et la page « Rechercher par zone »
(`/zones?zone=...`) affichent le bloc réduit à cette zone, avec le libellé dans le titre ; une
zone sans service affiche une phrase, pas un tableau vide.

Côté brique, l'accusé de traitement du bus est rendu par `evts.publier_id(action, ...)` : il
retourne l'identifiant d'événement (`{"ok": true, "id": N}`) ou None si rien n'a été enregistré,
ce qui permet de vérifier qu'un événement existe avant de s'appuyer dessus.

## Séparation client / surveillance

| Accès | Voit |
|---|---|
| **Bot client, chat rattaché** | son Wi-Fi (`MILLION_WIFI - KOUASSI_ARISTIDE (COCODY)`), ses cases, son stock, son solde, les tarifs. **Rien d'autre** : ni liste de vendeurs, ni bilan global. |
| **Bot client, chat non rattaché** | « Compte non rattaché » + bouton de connexion admin |
| **Admin (mot de passe)** | tout : vendeurs, tarifs, suppressions |
| **Bot de surveillance** | liste complète, états, événements, rattachement des chats |

Rattacher un client (à faire une fois par compte Telegram) :

    @SURVEILLANCE_WIFI_bot → /start → 👥 Vendeurs → choisir le vendeur
    → 🔗 Rattacher un chat → envoyer l'identifiant du client (il le trouve avec /monid)

Table : `acces_client(chat_id, vendeur, ajoute_le)`. Un chat = un vendeur ; relancer le
rattachement remplace l'ancien.

## Lien client automatique

Chaque vendeur a un code court (`core.code_acces`). La fiche vendeur → **🔗 Lien client** donne :

    https://t.me/CLIENT_NOM_bot?start=CODE

Le client clique → Telegram ouvre le bot → `/start CODE` → le chat est rattaché au vendeur
sans aucune saisie, et il voit uniquement son espace. Code inconnu = refus explicite.

## MikroTik (24h/24)

`mikrotik.py` parle le protocole RouterOS (port 8728, ou 8729 TLS) en lecture seule.

    python mikrotik.py 192.168.88.1 wifibot motdepasse      # test manuel

Dans Telegram : **📡 MikroTik** affiche nom, RouterOS, uptime, CPU, utilisateurs hotspot
actifs, tickets émis aujourd'hui, et signale l'écart quand il y a plus de connectés que
de tickets émis. La veille teste le routeur toutes les 5 min et prévient au changement
d'état (injoignable / revenu).

Configuration `.env` : `MIKROTIK_HOST`, `MIKROTIK_USER`, `MIKROTIK_PASS`,
`MIKROTIK_PORT` (8728), `MIKROTIK_TLS` (1 pour 8729).

Créer l'utilisateur API côté routeur, en lecture :

    /user group add name=lecture policy=api,read,test
    /user add name=wifibot group=lecture password=MOT_DE_PASSE
    /ip service enable api          # et/ou api-ssl pour 8729

Ne jamais exposer 8728 sur Internet : VPN WireGuard ou règle de filtrage limitée à l'IP
du serveur.

## Portail d'administration (web)

    python portail.py          # http://127.0.0.1:8100  (PORTAL_BIND / PORTAL_PORT)

Même base que le bot de surveillance. Écrans : tableau de bord (compteurs, services,
alertes, liste des vendeurs numérotés), fiche vendeur (coordonnées, tickets et pertes
jour/semaine/mois, stock, lien client, date en fin).

**Il est en lecture seule par choix de sécurité** : aucune suppression, aucun versement
depuis le web. Les actions qui engagent de l'argent restent dans le bot, derrière le
mot de passe admin.

Sécurité :

    mot de passe   ADMIN_PASSWORD_HASH (PBKDF2, jamais en clair)
    session        cookie signé HMAC, HttpOnly, SameSite=Strict, 12 h
    5 échecs       IP bloquée 15 min (429), tout le site, pas seulement /login
    codes clients  10 codes faux en 10 min → IP bloquée 15 min sur /client/ et /s/
                   (ferme l'énumération des liens, impossible depuis un simple navigateur)
    identifiants   mot de passe vendeur chiffré (clé PORTAL_SECRET), jamais en clair
    en-têtes       nosniff, X-Frame-Options DENY, Referrer-Policy, Cache-Control no-store
    journal        logs/portail.log : chaque accès, chaque échec, chaque refus d'API.
                   Au démarrage : rotation (l'ancien journal est renommé
                   `<nom>.<AAAAMMJJ-HHMMSS>.log`, jamais supprimé) puis purge des archives
                   de plus de 7 jours (`WIFIBOT_JOURNAL_JOURS`, 0 = tout garder).
                   La date retenue est celle du NOM de l'archive, jamais le `mtime` ni le
                   journal actif : un journal du 19/11 archivé aujourd'hui reste « récent ».
    API            /api/etat et /api/vendeurs : session OU en-tête X-Api-Token

Accès distant : ne jamais exposer 8100 en clair. Caddy (deploy/Caddyfile) ou
Cloudflare Tunnel vers 127.0.0.1:8100.

Numérotation : `001`, `002`, `003`... attribuée à la création, jamais réutilisée.

## Agents & santé

Chaque brique émet un battement (`agents_sante.battre`) que le service de surveillance
transforme en **actif / inactif / erreur** :

    Agent Client          bot_client.py        vendeurs + tickets
    Agent Surveillance    bot_surveillance.py  bots suivis, alertes
    Agent Portail         portail.py           fiches en base
    Agent MikroTik        (dans surveillance)  connectés hotspot, ou "non configuré"
    Agent Orchestrateur   orchestrateur.py     compte les anomalies et alerte Telegram

Bot : bouton **🧩 Agents** (états + zones, tickets du jour par zone).
Web : sections Agents et Zones du tableau de bord.
API : `GET /agents` (monitor), `GET /api/agents` (portail).

L'orchestrateur n'agit pas sur les autres : il constate (battement trop vieux, état
erreur, bot hors ligne) et relance. **Il n'alerte lui-même que si le bot de surveillance est
muet** : toutes les autres anomalies sont déléguées au moteur d'incidents, sinon le même
incident arriverait deux fois sur Telegram. Fin de panne = pas de nouveau message.

## Validation humaine (Valider / Refuser)

Toute action sensible est **mise en attente** dans `approbations` :

    formulaire → f:delok  →  demande #N (statut en_attente) → alerte Telegram avec boutons
    ✅ Valider  → core.decider_approbation(valider=True) puis core.appliquer_approbation
    ❌ Refuser  → statut refuse, aucune action, décision tracée (chat + date)

Actions branchées : `SUPPRIMER_VENDEUR`, `MODIFIER_TARIF`, `RELANCER_AGENT`, `CONTACTER_VENDEUR`,
`RAPPORT_AGENTS`, `SYNCHRO_CLIENTS`, `REINITIALISER_CLIENT`.
Rien n'est appliqué avant la validation ; une demande déjà traitée ne peut pas être rejouée.
Le portail affiche les demandes en attente mais ne peut pas les valider.

### Réinitialisation d'un client depuis Telegram

    /reset WIFI_ALINO_0704963142
      → approbation REINITIALISER_CLIENT en_attente : AUCUN mot de passe touché
      → message « Validation requise » avec ✅ / ❌ dans ⏳ Validations
      → ✅ par un administrateur connecté : le bot appelle l'API avec l'identifiant
        de l'approbation ; le portail vérifie action, cible, statut « valide » et
        non-usage, puis rend un lien de 15 minutes à usage unique
      → le lien s'affiche dans le chat de l'administrateur ; le bot ne l'envoie pas au
        client et ne voit jamais le mot de passe

Garde-fous, chacun testé (`tests/test_bot_agents.py`, `tests/test_agents_api.py`) :

- `/reset` ne fait que créer la demande ; sans ✅, le mot de passe reste valable ;
- seul un administrateur connecté peut valider un `REINITIALISER_CLIENT` (un abonné du
  bot voit le bouton mais reçoit un refus) ;
- `POST /api/reinitialiser` **exige** `{"client", "approbation"}` : sans approbation → 428,
  approbation non validée, d'un autre client, d'un autre type ou déjà consommée → 409 ;
- l'approbation est consommée dans la même transaction que la création du lien : un
  identifiant rejoué ne fabrique pas un second lien ;
- le jeton du bot (`BOT_SURVEILLANCE`, droits `rang,zones,reinitialiser`) est le seul à
  pouvoir appeler ces routes ; le jeton du `.env` reste en lecture seule ;
- plafond de 3 demandes par Wi-Fi et par heure (la limite par IP ne s'applique pas à
  l'agent local, qui vient toujours de 127.0.0.1).

Autres commandes d'agent : `/rang` (classement clients/vendeurs), `/zones` (clients par
zone), boutons `ag:rang` / `ag:zones` du menu. Elles lisent l'API avec le jeton d'agent,
jamais la base directement (`agent_api.py`).

## Sessions : connexion, déconnexion, durée (plateforme)

Table `sessions(id, vendeur, code, ip, debut_ts, debut_txt, fin_ts, fin_txt)`.

Alimentation : à chaque test du routeur (5 min), `core.synchroniser_sessions` compare
`/ip/hotspot/active/print` aux sessions ouvertes.
    code ticket présent, pas de session  -> ouverture (date/heure + IP)
    session ouverte, code disparu        -> fermeture (date/heure + durée)
    code inconnu (pas un de nos tickets) -> ignoré, aucune session créée

Fiche vendeur (portail) : bloc unifié (Service, Port, Wi-Fi, IP, Vendeurs, forfaits),
session en cours (Connexion / Déconnexion « En cours » / Durée), historique des
connexions, activité J/S/M, pertes J/S/M, stock, lien client, date en fin de fiche.

Sans routeur relié, la section affiche « Aucune session enregistrée » — c'est exact :
aucune connexion hotspot n'est mesurable tant que l'API MikroTik n'est pas branchée.

## Espace client web (cloisonné)

    https://<domaine>/client/<CODE>

`<CODE>` = même code que le lien Telegram (`vendeurs.code_acces`, 12 caractères). Pas de mot de
passe : le code EST la clé. Vendeur désactivé ou code faux → 404 « lien plus valable ».

Contenu, dans cet ordre, et rien de plus :

    Mon accès Wi-Fi : nom du Wi-Fi · vendeur · numéro de tablette · mot de passe (+ copier)
    Identité        : civilité, zone, téléphone, e-mail
    Ventes          : 1 jour / 7 jours / 30 jours
    Argent          : vendu 30 j, versé 30 j, reste à verser, manque sur 30 j
    Tickets         : code, coupure, durée, date et heure
    Tarifs, puis date

Jamais présent : agents, orchestrateur, MikroTik, IP, pertes, sessions, approbations, chemin de
la base, lien vers l'administration. Les pages d'erreur anonymes ne portent ni pied de page avec
le chemin de la base, ni en-tête « Administration ».

**Temps réel** : la page interroge `/client/<CODE>/etat` toutes les 15 s (et au retour sur
l'onglet). Cet endpoint ne renvoie qu'une empreinte `sha1` des données affichées, jamais un
identifiant ; dès que l'empreinte change (mot de passe, tablette, ticket, versement), le
navigateur se recharge seul.

**Mobile** : mise en page vérifiée en émulation 390 px (document = 390 px, zéro débordement).
Les tableaux défilent horizontalement dans leur cadre, avec un repère « glisser » sur téléphone.
Les pages d'administration, elles, restent pensées pour un écran de bureau.

`CLIENT_MONTRE_VENDEURS=1` dans `.env` → affiche aussi la liste des noms de vendeurs du
service. Par défaut 0 : un client ne voit pas les autres vendeurs.

## Arborescence web : client → service → vendeur

    /client/<slug-client>        écran 1 : les services du client, rien d'autre
    /service/<slug-service>      écran 2 : page du service (actions vendeurs + recherche)
    /vendeur/<numéro>            écran 3 : fiche du vendeur (identité, compteurs, actions)

Rien à créer ni à migrer : les trois niveaux se dérivent des fiches existantes — un client =
un Wi-Fi, un service = un couple Wi-Fi + zone, un vendeur = une fiche. Chaque nouveau client
hérite donc du gabarit dès qu'une fiche active porte son nom de Wi-Fi.

    MILLION_WIFI + SOUBRE  ->  /client/million-wifi    /service/million-wifi-soubre
    WIFI_ALINO  + ABIDJAN  ->  /client/wifi-alino      /service/wifi-alino-abidjan

Écran 1 : uniquement ses services (nom + lien cliquable). Aucun mot de passe, aucune tablette,
aucun nom de vendeur.

Écran 2 : sans session, seulement les agrégats du service (l'adresse est devinable, donc pas
de nom de vendeur). Avec la session admin : formulaire (nom, prénom, téléphone, e-mail,
tablette) et les trois boutons **Enregistrer** (création), **Sauvegarder** (mise à jour),
**Supprimer**, plus la barre « Quel vendeur voulez-vous chercher ? » qui ouvre directement
`/vendeur/<n>` quand un seul vendeur correspond.

Écran 3 : identité éditable (nom, prénom, téléphone, e-mail, civilité), compteurs
jour / semaine / mois, et en bas **Imprimer** (`window.print()`) · **Sauvegarder** · **Supprimer**.

Pourquoi les écritures restent derrière la session : `/client/<slug>` et `/service/<slug>` sont
des adresses devinables. Un bouton Supprimer public permettrait à quiconque connaît le nom du
Wi-Fi de vider la liste des vendeurs. Les trois actions exigent donc la session admin (cookie
HttpOnly SameSite=Strict) ; sans elle la page reste en lecture seule.

Suppression : immédiate, sans boîte de confirmation, mais **réversible** — la fiche est
désactivée et un bouton « ↩️ Rétablir » apparaît. Le vendeur quitte les listes, l'historique
financier reste.

Le lien vendeur ne change pas : `/client/<CODE>` (12 caractères hexadécimaux) reste la page
personnelle du vendeur avec Wi-Fi, tablette et mot de passe ; `/client/million-wifi` est le
portail du client. Un code est en majuscules hexadécimales, un slug en minuscules avec tirets :
aucune collision possible.

## Incidents : corrélation, mémoire, budget

    bot de surveillance → 🚨 Incidents · 📜 Historique · 🩺 Budget
    GET /incidents        (service de surveillance, JSON)

**Corrélation** (`incidents.py`, règles pures, testables hors ligne) — on ne pousse plus
chaque signal séparément, on regroupe par cause + cible :

    panne_commune      ≥ 2 agents muets en même temps (cause partagée probable)
    agent_muet:<id>    un seul agent sans battement
    agent_erreur:<id>  agent qui signale une erreur
    bot_hors_ligne     bot client injoignable
    rafale:<action>:<vendeur>    ≥ 5 fois la même action sur le même vendeur en 10 min
    suppressions:<vendeur>       ≥ 2 demandes de suppression en 1 h
    impaye:<vendeur>             dette ≥ 5 000 F sans versement depuis 7 jours

MikroTik « non configuré » est ignoré : ce n'est pas une panne.

Les deux seuils sont volontairement décalés : l'orchestrateur **répare** à 180 s (relance de la
brique), le moteur d'incidents **alerte** à 300 s. Une brique remise debout par le réparateur ne
produit donc aucune alerte — on ne crie que si la réparation n'a pas suffi.

**Démarrage à froid** : au lancement du service, les battements lus en base viennent de la
session précédente (parfois de la veille). Ils ne prouvent rien sur l'état actuel : pendant
`GRACE_DEMARRAGE` (300 s), un agent ou un bot dont le dernier contact précède le démarrage du
service est marqué `demarrage` — ni alerte, ni relance, ni incident. Passé la grâce, une brique
qui n'a toujours pas battu est traitée normalement (donc signalée). Sans cette règle, chaque
relance produisait de fausses alertes « ne répond plus (dernier battement : 74071 s) ».

**Action proposée depuis un incident** : la fiche d'un incident ouvre « 🔧 Proposer une action ».
Le choix crée une demande dans la table `approbations`, jamais une exécution immédiate.

    RELANCER_AGENT     relance un des trois scripts connus (bot client, surveillance, portail)
    CONTACTER_VENDEUR  message de vérification au vendeur, envoyé à son chat rattaché

Chaque action est appliquée par `core.appliquer_approbation` **après ✅** dans ⏳ Validations.
Une relance est refusée si le verrou de la brique est tenu par un processus vivant (pas de
seconde instance). Un message est refusé si aucun chat n'est rattaché au vendeur.

**Mémoire** (table `incidents` du service de surveillance) : une ligne par clé, avec
occurrences, première et dernière vue. On n'alerte **qu'à l'ouverture et à l'aggravation** —
c'est la mémoire qui supprime les doublons. Un incident plus observé depuis 180 s passe en
« fermé » et reste dans l'historique. Le bouton ✅ clôture la cause : silence 24 h, puis elle
peut se rouvrir.

**Budget** (table `budget`, compteur glissant par clé) : 3 alertes par incident et par 24 h,
20 messages par heure et par abonné. L'orchestrateur utilise le même plafond, donc une panne
longue ne peut pas noyer Telegram.

**Une seule voie d'alerte** : l'orchestrateur constate, relance, et délègue. Il ne prévient
lui-même que si le bot de surveillance est muet (sinon personne n'alerterait). Sans cela, la
même panne arrivait deux fois — constaté en test réel le 21/11 à 12:36.

Vérifié sur une copie de la base réelle : système sain → 0 incident ; injection de
5 versements → un incident `rafale:VERSEMENT:KOUASSI`, un seul message possible, le tour
suivant incrémente le compteur sans réémettre.

## Fiche « Mon Agent »

    /agent         fiche complète (session admin)
    /agent.md      même contenu en markdown, téléchargeable

Contenu (`fiche_agent.py`) : identité, 6 briques avec ce que chacune peut et ne peut pas
(fichier cité), connecteurs — dont une ligne « modèle de langage : aucun » —, accès par rôle,
10 règles, 6 interdits, 5 tests de conformité, et un positionnement sans complaisance :

    Cyber SOC Agent           partiel   surveillance oui, analyse de journaux non
    Automation Agent          oui       déclencheur → action → vérification → notification
    Multi-Agent System        partiel   mémoire partagée oui, bus à deux sens, délégation indirecte
    AI Company / Team         non       un seul rôle décide : l'administrateur

`tests\test_fiche_agent.py` ne se contente pas de relire le texte : il vérifie que les six
fichiers cités existent, que l'orchestrateur ne relance bien que trois scripts, qu'aucun
fichier du code ne contient `shell=True`, `os.system`, `eval(` ni `exec(`, et que ni la page
ni l'export ne contiennent un jeton.

## Page Sécurité (34 risques, statut réel)

    /securite                        vue administrateur (session) : les 34 lignes
    /client/<slug-client>/securite   vue client : 8 garanties en français courant

Source : référentiel « vulnérabilités des agents IA » (34 lignes). Chaque ligne porte un
statut vérifiable, et non une case cochée :

    ✅ couvert      la défense existe, un test ou une commande la vérifie
    ⚠️ partiel      la défense existe mais reste incomplète — l'écart est écrit
    ➖ sans objet   WifiBot n'a pas la brique visée (aucun modèle, aucun RAG, aucun outil LLM)

État au dernier passage : **12 couverts, 5 partiels, 17 sans objet**. Les cinq partiels sont
nommés sans détour dans la page :

    #14  rôle unique (pas de propagation d'identité tant qu'il n'y a qu'un admin)
    #15  jeton d'API unique, sans scope ni expiration
    #20  l'orchestrateur peut relancer une brique (liste de scripts fixe)
    #32  journaux locaux : un compte Windows ayant accès au dossier peut les modifier
    #33  dépendances non signées, httpx en >= (à épingler), pas de SBOM

Tout vit dans `securite.py` : une entrée par risque (pourquoi, défense, statut, ce qui est fait
chez nous, comment vérifier). La page client ne rend que `GARANTIES` — aucun nom de fichier,
aucun détail d'architecture, aucun secret — ce que vérifie `tests\test_securite.py`.

## Identifiants vendeur (tablette + mot de passe)

Table `vendeurs` : `tablette`, `mdp_chiffre`, `mdp_maj_le`.

- **Tablette** : numéro d'inventaire libre, saisi par l'administrateur (`TAB-014`), normalisé en
  majuscules (`A-Z 0-9 . _ -`, 20 caractères). Rien n'interdit deux fiches sur la même tablette.
- **Mot de passe** : généré à la création (12 caractères en 3 groupes, alphabet sans I/O/0/1 :
  `K7MF-9PXA-3RTQ`), ou imposé par l'administrateur (8 caractères minimum). Bouton
  « 🔑 Nouveau mot de passe » dans le formulaire vendeur, `core.regenerer_mot_de_passe` côté code.
- **Stockage** : jamais en clair. Chiffré par flux HMAC-SHA256 + étiquette d'authenticité, clé
  dérivée de `PORTAL_SECRET` (repli : `ADMIN_PASSWORD_HASH`). Un blob indéchiffrable (clé
  changée) est signalé « ⚠️ Illisible, régénère-le » sur la fiche administrateur au lieu de
  s'afficher vide.
- **Qui voit quoi** : le vendeur voit sa tablette et son mot de passe sur `/client/<CODE>` et
  dans son espace Telegram (`ui.bloc_acces`), en lecture seule. Il ne peut pas les modifier.
- Conséquence : la clé de chiffrement doit rester stable. La changer rend les mots de passe
  existants illisibles — il faut les régénérer (aucune donnée perdue, les liens restent bons).

## Civilité et plateforme client en carreaux

Champ `vendeurs.civilite` / `clients_wifi.civilite` : **`MR` / `MME` / `MLLE`** — trois valeurs
seulement (`core.CIVILITES_CHOIX`). Une saisie libre (« Madame », « M. », « Mademoiselle ») est
convertie par `core.normaliser_civilite`, jamais stockée telle quelle.

Affichage, une règle par contexte :

- **blocs monospace, tableaux, boutons, carreaux** : forme courte `Mr` / `Mme` / `Mlle`
  (`core.civilite_courte`, `ui.civilite_lisible`) — le code stocké (`MR`) ne s'affiche jamais ;
- **phrases** (« Monsieur KOUASSI ALAIN ») : forme longue `core.civilite_longue`
  (Monsieur / Madame / Mademoiselle) ;
- formulaire du bot : la civilité se choisit avec trois boutons `Mr` / `Mme` / `Mlle`
  (`ui.kb_civilite` → `f:v:MR|MME|MLLE`), jamais à la saisie.

Une fiche vide n'affiche rien (pas de tiret) ; une ancienne valeur « Monsieur » s'affiche `Mr`.

Bot client (`cli:espace`) : Wi-Fi → Vendeur → Civilité + nom du client, puis les cases,
les tarifs et le lien vers sa plateforme. Aucun code technique affiché.

Plateforme `/client/<CODE>` : carreaux lecture seule —
    Identité  : civilité, service, zone, vendeur, client, téléphone, e-mail (mailto:)
    Ventes    : 1 jour / 7 jours / 30 jours (tickets + montant)
    Argent    : montant vendu 30 j, versé 30 j, reste à verser, manque sur 30 j
    Tickets   : code, coupure, durée, date et heure d'émission
    Tarifs    : coupure + durée
    Boutons   : 🖨️ Imprimer (window.print) et 📄 PDF (/client/<CODE>/pdf)

PDF : généré par `pdf_fiche.py` (aucune dépendance, Helvetica A4), pièce jointe
`fiche-<NOM>.pdf`. Contenu identique à la page : `lignes_rapport()` est la source unique.

## Un lien de plateforme par client (Wi-Fi + zone)

Un « client » = un couple **Wi-Fi + zone**. Son code est déterministe, rien à stocker :

    code = HMAC-SHA256(PORTAL_SECRET, "service|NOM_WIFI|ZONE")[:10].upper()   ex. 5C3BE3D869

    https://<domaine>/s/5C3BE3D869          plateforme du client (tous ses vendeurs)
    https://<domaine>/s/5C3BE3D869/pdf      même rapport en PDF
    https://<domaine>/client/<CODE>         vue d'un vendeur précis (lien Telegram)

L'ancien code était `sha1(NOM_WIFI|ZONE)[:8]` : n'importe qui connaissant le nom du Wi-Fi et la
zone pouvait donc calculer le lien et voir tous les vendeurs du service. Le HMAC le rend
impossible sans le secret du serveur. Les liens `/s/` déjà distribués doivent être rediffusés
une fois (`PORTAL_SECRET` doit être fixé avant de les imprimer).

La page `/s/<code>` agrège : ventes 1 j / 7 j / 30 j, montant vendu, versé, reste à verser,
manque sur 30 j, et le tableau des vendeurs (n°, nom, civilité, tickets, solde).
Boutons Imprimer et PDF. Aucun agent, aucune IP, aucun autre client.

Où trouver les liens : portail `/dashboard` → **Liens clients (par zone)** ;
bot de surveillance → **🌐 Liens clients**.

## Verrou du routeur (clé)

La plateforme ne se connecte **jamais** au MikroTik sans une clé présentée par l'administrateur.
La clé n'est pas stockée : le `.env` ne contient que son empreinte PBKDF2 (`MIKROTIK_CLE_HASH`,
`auth.hacher`). Sans empreinte configurée, tout est refusé (fail closed).

    core.verrou_routeur(db)                 # {configure, ouvert, verrouille, restant_s, par, maj_le}
    core.ouvrir_routeur(db, cle, par=..., duree_s=1800)
    core.fermer_routeur(db, par=...)
    /cle <clé>     (bot de surveillance, admin seulement) -> ouvre 30 minutes
    /cle off       -> referme tout de suite
    /cle           -> état du verrou

- L'agent MikroTik reste `inactif` tant que le verrou est fermé : aucune connexion RouterOS,
  aucun battement. Ce n'est pas une panne et le journal ne doit pas l'annoncer comme telle.
- Le portail affiche `VERROUILLE` (et non `NON CONFIGURE` ni `HORS-LIGNE`) quand un hôte est
  configuré mais que le verrou est fermé (`core.etat_reseau(..., verrou=...)`).
- Chaque ouverture, refus ou fermeture écrit un événement `VERROU_ROUTEUR` dans la surveillance.
- Le message Telegram qui porte la clé est supprimé après lecture : la clé ne reste pas dans
  l'historique du chat.

Limite à dire à l'utilisateur : ce verrou protège le lien **plateforme → routeur**. Il n'empêche
pas quelqu'un qui possède le compte RouterOS de se connecter directement au routeur. La vraie
protection du routeur reste : `/ip service set api address=<IP du serveur>/32`, un mot de passe
RouterOS long et non partagé, et aucun port API ouvert vers Internet.

## Routeurs par zone

Un routeur par zone (`routeurs`) : l'hôte, le port et l'utilisateur changent d'une zone à l'autre,
le mot de passe RouterOS reste global (`MIKROTIK_PASS`). Sans ligne dans cette table, l'hôte
`MIKROTIK_HOST` sert de routeur unique (comportement d'avant, conservé).

    core.routeurs(db)                      # une ligne par zone
    core.definir_routeur(db, zone, hote, port=8728, utilisateur="")
    core.supprimer_routeur(db, zone)
    core.battement_routeur(db, zone, joignable, detail, actifs)   # UPDATE seul, jamais d'INSERT
    core.etat_routeurs(db, verrou=...)     # ACTIF / HORS-LIGNE / INCONNU / VERROUILLE
    GET /routeurs                          # page de déclaration + état (session obligatoire)

- Le bot de surveillance teste **chaque zone** toutes les 5 min et écrit le battement de cette
  zone : un MikroTik muet à Soubré ne rend pas une autre zone « hors-ligne ».
- `battement_routeur` ne crée jamais de ligne : une zone dont le routeur a été retiré ne
  réapparaît pas comme zone fantôme.
- Un battement de plus de 15 min (`fraicheur_s`) rend l'état `INCONNU`, jamais `ACTIF`.
- Le verrou global s'applique à toutes les zones : verrou fermé ⇒ `VERROUILLE` partout, aucune
  connexion tentée. C'est voulu : une seule clé pour tous les routeurs.
- Le mot de passe n'étant pas par zone, ce qui est déclaré par zone n'est pas un secret : ne pas
  promettre un cloisonnement des identifiants tant que la table ne porte pas d'empreinte par zone.

## Disponibilité : démarrage automatique

Après une coupure de courant, la pile ne redémarre pas toute seule si rien n'est installé. Deux
mécanismes, un seul à la fois :

    installer_demarrage.bat                 # copie lancer_silencieux.vbs dans le dossier Demarrage
    %APPDATA%\...\Startup\WifiBot.vbs       # ce que Windows lance a l'ouverture de session

`lancer_silencieux.vbs` démarre les cinq briques en `pythonw` (aucune fenêtre). L'orchestrateur
relance en plus une brique morte toutes les 5 minutes au maximum (`DELAI_RELANCE`), mais il ne
peut rien si lui-même n'est pas lancé : c'est le rôle du démarrage automatique.

Chaque brique pose un verrou `.lock` avec son pid vivant : `monitor`, `orchestrateur`, `portail`,
`bot_client`, `bot_surveillance`. Relancer le VBS alors que la pile tourne ne duplique donc rien :
les cinq instances sortent avec le code 2 et « Une autre instance tourne deja (pid …) ». Vérifié
en lançant le script installé une seconde fois : instantané des processus **identique au pid près**,
un seul écouteur par port (8099, 8100), et le batch de copie des journaux s'exécute quand même
(sceau ajouté), sans toucher aux services.

Ne pas supprimer un `.lock` à la main tant que le pid est vivant : cela réautoriserait un doublon.
`verrou.py` retire lui-même un verrou orphelin quand le pid est mort.

Vérification réelle : arrêter toutes les briques, lancer **le script installé** (c'est exactement
ce que fait Windows au logon), puis exiger 5 battements, portail 200 et 0 incident. Le lancer une
seconde fois doit rendre le même état (aucune brique ajoutée).

## Contrôle CIA (`/cia`)

Page de lecture seule (session admin) qui mesure les trois piliers sur des données réelles :

    Confidentialité  ACCES_REFUSE sur 24 h, dernier refus, connexions admin et clients,
                     comptes clients avec mot de passe, état du verrou du routeur
    Intégrité        empreinte sha256 courte de core.py+portail.py, validations en attente
    Disponibilité    briques actives, inactives par choix (verrou), battement le plus ancien,
                     incidents ouverts, routeurs joignables

    core.etat_cia(db_client, db_monitor, agents, incidents, verrou, routeurs, empreinte_code)
    portail.empreinte_code()        # 12 caracteres, repere une machine sur une autre version

Règles à ne pas casser : aucune valeur n'est inventée. Un service muet donne `INCONNU`, jamais
`OK`. Une brique `inactif` dont le détail contient « verrouill » est comptée **à part** : c'est le
verrou du routeur, pas une panne. Les refus d'accès mettent la confidentialité en `ATTENTION` —
c'est voulu, un refus est un signal, pas un score à cacher.

## Durcissement : jetons, dépendances, ACL

Trois gestes qui se vérifient par commande, plus un test (`tests/test_durcissement.py`) :

    requirements.txt      versions épinglées (python-telegram-bot, httpx)
    requirements.lock     versions + hachages sha256 (uv pip compile --generate-hashes)
    sbom.json             inventaire des paquets installés (outils_sbom.py), pas un SBOM signé
    .env                  ACL sans héritage : Système, Administrateurs, le compte du service

Installation vérifiée par hachage (aucun paquet ne peut être substitué en transit) :

    uv pip install --require-hashes -r requirements.lock

Régénérer l'inventaire après un changement de dépendance :

    uv pip compile requirements.txt -c requirements.lock --generate-hashes -o requirements.lock
    python outils_sbom.py

**Jetons d'API** : les jetons nommés portent un périmètre et une échéance, et se révoquent
(`jetons_api.py`). Le `PORTAL_API_TOKEN` du `.env` reste un jeton historique **en lecture
seule** : il n'ouvre aucune écriture et ne peut pas réinitialiser un compte. Pour une rotation :

    1. generer   : python -c "import secrets;print(secrets.token_hex(32))"
    2. ecrire la nouvelle valeur dans .env (PORTAL_API_TOKEN=...)
    3. relancer le portail (le jeton est lu au demarrage, pas a chaud)
    4. mettre a jour le client qui appelle /api/etat (en-tete X-Api-Token)
    5. verifier : sans jeton -> 401 ; avec l'ancien -> 401 ; avec le nouveau -> 200

Sans `PORTAL_API_TOKEN`, `/api/*` refuse tout le monde sauf une session admin ouverte : c'est
volontaire (fail closed). Le jeton se compare à temps constant (`hmac.compare_digest`).

**ACL du `.env`** — pour que la phrase « lisible seulement par Système, Administrateurs et le
compte du service » soit vraie, l'héritage doit être coupé :

    icacls .env /inheritance:r /grant:r "*S-1-5-18:(F)" "*S-1-5-32-544:(F)" "<SID du compte>:(F)"

Les SID évitent les problèmes de nom de groupe localisé. Vérifier ensuite `icacls .env` : aucun
`(I)` ne doit apparaître, et le service doit toujours lire le fichier.

## Jetons d'API nommés, périmètre et droits des agents (#15)

`PORTAL_API_TOKEN` reste un jeton unique dans le `.env`. Pour un jeton par usage, avec échéance,
périmètre et révocation, il y a la table `jetons_api` (empreinte PBKDF2 stockée, jamais le jeton) :

    python jetons_api.py lister
    python jetons_api.py creer <nom> [jours] [--portee WIFI:<NOM>|ZONE:<ZONE>] [--droits ...]
    python jetons_api.py revoquer <nom>

Chaque jeton porte désormais deux choses :

- une **portée** : vide = tous les clients, `WIFI:<NOM>` = un seul client, `ZONE:<ZONE>` = une
  ville. Une portée qui ne correspond à rien rend une liste vide, jamais l'ensemble : une faute
  de frappe ferme l'accès ;
- des **droits explicites** parmi `etat`, `vendeurs`, `agents`, `approbations`, `historique`,
  `rang`, `zones`, `reinitialiser`. Sans `--droits`, le jeton est en **lecture seule** — le jeton
  du `.env` aussi. `reinitialiser` ne s'hérite jamais : il se demande nommément.

Ce que chaque agent reçoit (en-tête `X-Api-Token`) :

| Route | Droit | Contenu rendu |
| --- | --- | --- |
| `GET /api/etat` | `etat` | briques + vendeurs publics de SON périmètre |
| `GET /api/vendeurs` | `vendeurs` | fiches publiques (jamais mot de passe ni code d'accès) |
| `GET /api/historique` | `historique` | ventes cumulées par vendeur de son périmètre |
| `GET /api/rang` | `rang` | classement clients/vendeurs de son périmètre |
| `GET /api/zones` | `zones` | clients groupés par zone, de son périmètre |
| `GET /api/agents` | `agents` | santé des agents + zones de son périmètre |
| `GET /api/approbations` | `approbations` | actions en attente (route globale seulement) |
| `POST /api/reinitialiser` | `reinitialiser` | lien à usage unique, jamais un mot de passe |

`core.CHAMPS_VENDEUR_PUBLICS` est la liste blanche des champs : `mot_de_passe`, `code_acces`,
`mdp_chiffre` et `mdp_illisible` ne sortent jamais par l'API. `POST /api/reinitialiser` prend
`{"client": "<NOM>"}` (facultatif si le périmètre ne contient qu'un client), crée puis approuve
la demande et rend `{"client", "lien", "expire_le"}` : lien de 15 minutes, usage unique. L'agent
le transmet au client ; il n'ouvre aucune session et ne connaît jamais le mot de passe.
Pièces : `core.perimetre_clients`, `core.droits_jeton`, `core.historique_vendeurs`,
`core.classement_agents`, `core.zones_du_perimetre`, `tests/test_agents_api.py`.

Un jeton expiré ou révoqué renvoie 401 sans redémarrage du portail.

## Scellement des journaux (#32)

Un journal local reste modifiable par un compte qui a accès au dossier. On ne peut pas
l'empêcher sans destination externe, mais on peut le **détecter** :

    python scellement.py sceller     # empreintes + tailles + HMAC de logs/*.log -> monitor.db
    python scellement.py verifier    # code 0 intact, 1 modification detectee
    python scellement.py copie <dest>        # copie horodatee + son sceau (OneDrive, VPS…)
    python scellement.py verifier-copie <dest>
    python scellement.py sceaux              # etat des preuves Bitcoin (OpenTimestamps)
    python scellement.py maj-sceaux         # reclame l'ancrage Bitcoin des preuves en attente
    python scellement.py horodater-sceaux    # horodate un sceau ecrit sans preuve

Un journal vivant grandit : c'est normal et signalé comme tel (« croissance normale : +N octets »),
pas comme une falsification. La vérification recalcule l'empreinte des octets scellés ; si elle
est identique, seul un ajout a eu lieu. Une réécriture ou une troncature change ces octets et
reste un « MODIFICATION DETECTEE ». Limite assumée : un ajout forgé est indiscernable d'une ligne
écrite par le service — d'où la copie quotidienne hors du poste, qui fige l'état à une date.

Le scellement vit dans `monitor.db` (autre fichier, autre base) : retoucher un journal après
coup rend la signature différente et nomme le fichier touché, ajouté ou disparu. La tâche
quotidienne `WifiBot-copie-journaux` (3 h 10) lance `scellement.py copie` vers
`%USERPROFILE%\OneDrive\WifiBot\journaux` puis `sceller` — vérifiable par
`schtasks /Query /TN WifiBot-copie-journaux`. Au logon, `WifiBot.vbs` relance la même
copie en mode `copie-quotidienne` : elle ne recopie pas si la dernière a moins de 20 h,
donc un poste éteint à 3 h 10 rattrape au premier login, sans empiler une copie par
ouverture de session. Une copie conservée avec son `sceau.json` peut être
contrôlée plus tard (`verifier-copie`). Limite assumée : la copie cloud reste accessible au même
compte Windows ; une destination hors de ce compte (VPS, autre utilisateur) fermerait le point.

### Preuve externe : OpenTimestamps (Bitcoin)

Le scellement local suppose que `monitor.db` est intact. `horodatage.py` supprime cette
hypothèse : chaque `sceller` écrit d'abord un **sceau immuable** dans `sceaux/`
(`journaux-AAAAMMJJ-HHMMSS.json` : empreintes, tailles, HMAC — jamais réécrit), puis envoie son
empreinte sha256 aux calendriers publics OpenTimestamps, qui l'agrègent dans un bloc Bitcoin.
La preuve (`<sceau>.json.ots`, ~1 ko) se revérifie des années plus tard avec le sceau d'origine,
sans faire confiance ni au disque, ni à la base, ni à l'horloge de la machine.

    python horodatage.py horodater <fichier...>     # cree <fichier>.ots
    python horodatage.py etat <fichier...>          # absente / en_attente / confirmee
    python horodatage.py mettre-a-jour <fichier...> # reclame l'ancrage Bitcoin
    python horodatage.py verifier <fichier...>      # 0 prouvee, 2 en attente, 1 anomalie
    python horodatage.py copie <livrable...>        # instantane immuable + preuve
    python horodatage.py auto-test                  # sonde bout en bout (reseau)

`en_attente` est l'état normal pendant quelques heures : les calendriers promettent la preuve,
Bitcoin la confirme au bloc suivant leur agrégation. `verifier` compare d'abord le fichier à
l'empreinte de la preuve (« le fichier ne correspond plus à la preuve horodatée » = retouche),
puis contrôle le chemin de Merkle contre l'en-tête du bloc — l'en-tête est lu chez un explorateur
public (Esplora / blockstream.info), ce qui évite d'installer un nœud Bitcoin ; le client `ots`
officiel, lui, exige `bitcoind`.

Boucle quotidienne : la tâche `WifiBot-copie-journaux` (3 h 10, cf. `5_copie_journaux.bat`)
scelle, horodate, recopie `sceaux/` vers `%USERPROFILE%\OneDrive\WifiBot\sceaux`, puis lance
`maj-sceaux` — la preuve de la veille passe donc de `en_attente` à `confirmee` d'elle-même.
Rien ne part sur le réseau si les calendriers sont injoignables : le scellement local reste
écrit, `horodater-sceaux` rattrape au prochain passage. Dépendance : `opentimestamps-client`
(dans `requirements.txt`) ; son absence dégrade proprement en scellement local seul.

## Rôles : deux identités, pas plus (#14)

Il n'y a que deux sujets signés : `admin` (session web du patron) et `client:<WIFI>` (plateforme
d'un client). `jeton_admin_valide()` exige **à la fois** une signature valide et le sujet
`admin` : un jeton client — pourtant signé par la même clé — n'ouvre ni le tableau de bord, ni
`/comptes`, ni `/api`. C'est ce contrôle qui manquait avant le test : la signature prouve
l'origine d'un jeton, jamais son rôle.

Le troisième type d'appelant est le **bot** : il ne reçoit pas la session de l'administrateur,
mais un jeton nommé borné (`rang,zones,reinitialiser`) et un refus de toute autre route. Il ne
peut pas réinitialiser de lui-même : il lui faut l'identifiant d'une approbation validée par un
administrateur connecté (`POST /api/reinitialiser` sans approbation → 428).

## Convention de commit (plusieurs agents sur le même dossier)

    git add <fichiers precis>          # jamais git add -A : un autre agent peut ecrire en meme temps
    git status --short                 # verifier ce qui part
    git commit -m "..."                # le hook .githooks/pre-commit refuse .env, *.db, *.bak, *.lock, logs/

Le garde-fou est actif via `git config core.hooksPath .githooks` et liste les fichiers du commit
avant de le laisser passer. Il refuse aussi `.pem` et `.key`. Un fichier `.example` reste autorisé.

## Grille tarifaire

    500 F  → 1 Jour
    1000 F → 7 Jours
    3500 F → 30 Jours

La grille vit dans la table `tarifs` (`core.TARIFS_DEFAUT` pour une base neuve) : elle n'est
jamais codée en dur dans les tableaux. `core.generer_lot` refuse une coupure absente du barème,
donc changer la grille est une décision de données, pas de code.

Migration automatique depuis les grilles précédentes (200/500/1000 « 1/7/30 jours », puis
500 « 2 Jours » / 1000 « 5 Jours » / 3500 « 1 Mois ») : les libellés des coupures toujours
présentes sont réécrits, et la coupure 200 est retirée **seulement** si aucun ticket n'a été
émis à 200. Les tickets déjà émis gardent leur coupure et leur durée : un ticket vendu à
500 F « 7 Jours » avant le changement reste affiché ainsi dans son historique, alors que la
grille affiche désormais 500 F « 1 Jour ».
