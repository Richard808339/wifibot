"""Couche metier + base SQLite d'un bot client (aucune dependance Telegram).

Toutes les fonctions sont testables hors ligne : elles prennent un chemin de
base et renvoient des tuples (ok, message) ou des listes de dictionnaires.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import verrou
from env import charger

# Le .env est charge ici aussi : la cle de chiffrement des identifiants doit etre
# identique que core soit importe avant ou apres config.
charger(Path(__file__).resolve().parent / ".env")

TARIFS_DEFAUT = [(500, "1 Jour", 500.0), (1000, "7 Jours", 1000.0), (3500, "30 Jours", 3500.0)]

# Un code "disponible" est du stock, pas une vente. "expire" n'est pas une vente non plus.
# Une vente = un code utilise (vendu a un client) ou vendu (ancien parcours a la creation).
EST_VENTE = "COALESCE(t.statut, 'vendu') IN ('utilise', 'vendu')"

# ------------------------------------------------- identifiants vendeur ----
# Le mot de passe hotspot doit rester relisible par le vendeur : il est chiffre
# (HMAC-SHA256 en mode flux + etiquette d'authenticite), jamais ecrit en clair.
# La cle vient de PORTAL_SECRET (recommande) sinon ADMIN_PASSWORD_HASH.
ALPHABET_MDP = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sans I, O, 0, 1 : lisible au telephone


def _cle_chiffrement() -> bytes:
    secret = (os.environ.get("PORTAL_SECRET") or os.environ.get("ADMIN_PASSWORD_HASH")
              or "wifibot-dev")
    return hashlib.sha256(("wifibot|identifiants|" + secret).encode()).digest()


def _flux(cle: bytes, nonce: bytes, taille: int) -> bytes:
    """Flux pseudo-aleatoire deterministe : HMAC-SHA256(nonce || compteur)."""
    sortie = b""
    compteur = 0
    while len(sortie) < taille:
        sortie += hmac.new(cle, nonce + compteur.to_bytes(4, "big"), hashlib.sha256).digest()
        compteur += 1
    return sortie[:taille]


def chiffrer(texte: str) -> str:
    if not texte:
        return ""
    cle = _cle_chiffrement()
    nonce = secrets.token_bytes(8)
    brut = texte.encode()
    chiffre = bytes(a ^ b for a, b in zip(brut, _flux(cle, nonce, len(brut))))
    etiquette = hmac.new(cle, b"tag" + nonce + chiffre, hashlib.sha256).digest()[:12]
    return "v1." + base64.urlsafe_b64encode(nonce + chiffre + etiquette).decode()


def dechiffrer(blob: str) -> str:
    """Renvoie '' si l'empreinte ne correspond pas (cle changee, blob altere)."""
    if not blob or not blob.startswith("v1."):
        return ""
    try:
        brut = base64.urlsafe_b64decode(blob[3:].encode())
    except (ValueError, TypeError):
        return ""
    if len(brut) < 21:
        return ""
    cle = _cle_chiffrement()
    nonce, chiffre, etiquette = brut[:8], brut[8:-12], brut[-12:]
    attendu = hmac.new(cle, b"tag" + nonce + chiffre, hashlib.sha256).digest()[:12]
    if not hmac.compare_digest(etiquette, attendu):
        return ""
    clair = bytes(a ^ b for a, b in zip(chiffre, _flux(cle, nonce, len(chiffre))))
    return clair.decode("utf-8", "replace")


def generer_mot_de_passe(groupes: int = 3, taille: int = 4) -> str:
    """Ex. K7MF-9PXA-3RTQ : 12 caracteres sur 32, sans confusion visuelle."""
    return "-".join("".join(secrets.choice(ALPHABET_MDP) for _ in range(taille))
                    for _ in range(groupes))


def normaliser_tablette(texte: str) -> str:
    """Numero d'inventaire libre : MAJUSCULES, chiffres, . _ - (TAB-014)."""
    import re
    propre = re.sub(r"[^A-Za-z0-9._-]+", "", (texte or "").strip()).upper()
    return propre[:20]



def normaliser_telephone(texte: str) -> str:
    """Numero lisible : chiffres, espaces et + seulement (0704963142, +225 07 04 96 31 42)."""
    import re
    propre = re.sub(r"[^0-9+ ]+", "", (texte or "").strip())
    return re.sub(r"\s+", " ", propre).strip()[:20]


def normaliser_hote(texte: str) -> str:
    """Hote de routeur : IP ou nom DNS, minuscules, sans espace ni accent (192.168.88.1)."""
    import re
    propre = re.sub(r"[^A-Za-z0-9.\-:]+", "", (texte or "").strip())
    return propre[:60].lower()


def _now() -> str:
    return datetime.now().strftime("%d/%m/%Y a %H:%M")


def normaliser(texte: str, maxi: int = 24) -> str:
    """Convention : MAJUSCULES, alphanumerique et underscores, sans accents ni caracteres speciaux.
    'Kouame Jean' -> 'KOUAME_JEAN' ; 'Wifi Alino' -> 'WIFI_ALINO'."""
    import re
    import unicodedata
    sans_accent = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    propre = re.sub(r"[^A-Za-z0-9]+", "_", sans_accent).strip("_").upper()
    return propre[:maxi]


def libelle(bot_label: str, zone: str = "", nom: str = "", prenom: str = "") -> str:
    """Identite imposee : Wi-Fi puis zone puis vendeur.

    'MILLION_WIFI - SOUBRE - KOUAME_JEAN' (zone absente : 'MILLION_WIFI - KOUAME_JEAN').
    """
    wifi = normaliser(bot_label, 24)
    vendeur = normaliser(nom)
    if (prenom or "").strip():
        vendeur = f"{vendeur}_{normaliser(prenom, 16)}"
    quartier = normaliser(zone or "", 20)
    morceaux = [wifi] + ([quartier] if quartier else []) + ([vendeur] if vendeur else [])
    return " - ".join(morceau for morceau in morceaux if morceau)


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str) -> None:
    conn = connect(db_path)
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS acces_client ("
                     "chat_id INTEGER PRIMARY KEY, vendeur TEXT NOT NULL, ajoute_le TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS vendeurs (nom TEXT PRIMARY KEY, actif INTEGER DEFAULT 1, "
                     "cree_le TEXT, telephone TEXT DEFAULT '', zone TEXT DEFAULT '', "
                     "prenom TEXT DEFAULT '', email TEXT DEFAULT '')")
        # migration douce : bases creees avant l'ajout du contact et de la zone
        colonnes = {r["name"] for r in conn.execute("PRAGMA table_info(vendeurs)")}
        for manquante, definition in (("telephone", "TEXT DEFAULT ''"), ("zone", "TEXT DEFAULT ''"),
                                      ("prenom", "TEXT DEFAULT ''"), ("email", "TEXT DEFAULT ''"),
                                      ("code_acces", "TEXT"), ("numero", "INTEGER"),
                                      ("wifi", "TEXT"), ("civilite", "TEXT"),
                                      ("tablette", "TEXT DEFAULT ''"),
                                      ("mdp_chiffre", "TEXT DEFAULT ''"),
                                      ("mdp_maj_le", "TEXT DEFAULT ''")):
            if manquante not in colonnes:
                conn.execute(f"ALTER TABLE vendeurs ADD COLUMN {manquante} {definition}")
        conn.execute("CREATE TABLE IF NOT EXISTS soldes (vendeur TEXT PRIMARY KEY, total_pris REAL DEFAULT 0, "
                     "total_verse REAL DEFAULT 0, dette_actuelle REAL DEFAULT 0)")
        conn.execute("""CREATE TABLE IF NOT EXISTS stock_tickets (
                            vendeur TEXT, coupure INTEGER, duree TEXT,
                            quantite_donnee INTEGER DEFAULT 0, quantite_coupee INTEGER DEFAULT 0,
                            PRIMARY KEY (vendeur, coupure))""")
        conn.execute("CREATE TABLE IF NOT EXISTS historique (id INTEGER PRIMARY KEY AUTOINCREMENT, vendeur TEXT, "
                     "type_action TEXT, montant REAL, date_heure TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, "
                     "vendeur TEXT, coupure INTEGER, duree TEXT, cree_le TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS tarifs (coupure INTEGER PRIMARY KEY, duree TEXT, prix REAL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS approbations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, cree_le TEXT, ts INTEGER,
            action TEXT, cible TEXT, detail TEXT, payload TEXT,
            statut TEXT DEFAULT 'en_attente', notifie INTEGER DEFAULT 0,
            decide_le TEXT, decide_par INTEGER)""")
        # `applique_le` : une approbation validee ne produit qu'UNE execution. Sans cette
        # marque, un identifiant d'approbation rejoue creerait un second lien de reset.
        colonnes_appro = {r["name"] for r in conn.execute("PRAGMA table_info(approbations)")}
        if "applique_le" not in colonnes_appro:
            conn.execute("ALTER TABLE approbations ADD COLUMN applique_le TEXT DEFAULT ''")
        conn.execute("""CREATE TABLE IF NOT EXISTS envois (
            id INTEGER PRIMARY KEY AUTOINCREMENT, vendeur TEXT, type TEXT,
            cree_le TEXT, ts INTEGER, envoye_le TEXT DEFAULT '', tentatives INTEGER DEFAULT 0,
            erreur TEXT DEFAULT '')""")
        # reference des clients Wi-Fi : ville + nom du client, l'identite reste nom_wifi
        conn.execute("""CREATE TABLE IF NOT EXISTS clients_wifi (
            nom_wifi TEXT PRIMARY KEY, ville TEXT DEFAULT '', nom_client TEXT DEFAULT '',
            prenom_client TEXT DEFAULT '', pays TEXT DEFAULT 'COTE D IVOIRE', cree_le TEXT)""")
        # civilite du client (Monsieur / Madame / Mademoiselle) : ajout apres coup
        colonnes = {r["name"] for r in conn.execute("PRAGMA table_info(clients_wifi)")}
        if "civilite" not in colonnes:
            conn.execute("ALTER TABLE clients_wifi ADD COLUMN civilite TEXT DEFAULT ''")
        # numero du client : ajout apres coup. Il vit parfois dans le nom du Wi-Fi
        # (WIFI_ALINO_0704963142) mais n'etait pas saisissable a part : la colonne
        # rend le numero explicite sans reecrire les fiches existantes.
        if "telephone" not in colonnes:
            conn.execute("ALTER TABLE clients_wifi ADD COLUMN telephone TEXT DEFAULT ''")
        # routeur MikroTik DU CLIENT : hote, compte et mot de passe (chiffre). Un client
        # peut avoir son propre routeur ; sans ces colonnes, tout passait par MIKROTIK_HOST.
        for manquante, definition in (("mikrotik_hote", "TEXT DEFAULT ''"),
                                      ("mikrotik_utilisateur", "TEXT DEFAULT ''"),
                                      ("mikrotik_mdp", "TEXT DEFAULT ''")):
            if manquante not in colonnes:
                conn.execute(f"ALTER TABLE clients_wifi ADD COLUMN {manquante} {definition}")
        # pays du client : ajout apres coup, pour regrouper les clients par pays puis par ville.
        # La valeur par defaut est la Cote d'Ivoire, seul pays ou la plateforme est utilisee
        # aujourd'hui ; une fiche existante la recoit sans reecriture.
        if "pays" not in colonnes:
            conn.execute("ALTER TABLE clients_wifi ADD COLUMN pays TEXT DEFAULT 'COTE D IVOIRE'")
        # compte administrateur PAR CLIENT : defini depuis la surveillance, pas dans le .env
        conn.execute("""CREATE TABLE IF NOT EXISTS comptes_admin (
            nom_wifi TEXT PRIMARY KEY, login TEXT, empreinte TEXT, maj_le TEXT, par INTEGER)""")
        # copie chiffree du mot de passe client : l'empreinte ne se relit pas, or
        # l'administrateur doit pouvoir le redonner au client qui l'a oublie.
        colonnes_comptes = {r["name"] for r in conn.execute("PRAGMA table_info(comptes_admin)")}
        if "mdp_chiffre" not in colonnes_comptes:
            conn.execute("ALTER TABLE comptes_admin ADD COLUMN mdp_chiffre TEXT DEFAULT ''")
        # verrou du routeur : une seule ligne (id = 1). ouvert_jusqua = epoch de fin d'ouverture.
        conn.execute("""CREATE TABLE IF NOT EXISTS verrou_routeur (
            id INTEGER PRIMARY KEY CHECK (id = 1), ouvert_jusqua INTEGER DEFAULT 0,
            ouvert_par TEXT DEFAULT '', maj_le TEXT)""")
        # un routeur par zone : l'hote, le port et l'utilisateur changent, le mot de passe non
        conn.execute("""CREATE TABLE IF NOT EXISTS routeurs (
            zone TEXT PRIMARY KEY, hote TEXT DEFAULT '', port INTEGER DEFAULT 8728,
            utilisateur TEXT DEFAULT '', dernier_battement INTEGER DEFAULT 0,
            etat TEXT DEFAULT 'INCONNU', detail TEXT DEFAULT '', actifs INTEGER DEFAULT 0,
            maj_le TEXT)""")
        # compte web du client : empreinte pour verifier, mot de passe chiffre pour l'admin
        conn.execute("""CREATE TABLE IF NOT EXISTS comptes_client (
            nom_wifi TEXT PRIMARY KEY, empreinte TEXT, mdp_chiffre TEXT,
            maj_le TEXT, par TEXT DEFAULT '')""")
        # etiquette de session : regeneree a chaque mot de passe (creation, changement,
        # regeneration admin). Le cookie client la porte ; une valeur differente en base
        # invalide la session ouverte, ce qui rend une reinitialisation effective tout de suite.
        colonnes_client = {r["name"] for r in conn.execute("PRAGMA table_info(comptes_client)")}
        if "session_tag" not in colonnes_client:
            conn.execute("ALTER TABLE comptes_client ADD COLUMN session_tag TEXT DEFAULT ''")
        # demandes de reinitialisation du mot de passe client : le client DEMANDE, un
        # operateur approuve, un jeton a usage unique (15 min) laisse le client choisir
        # son nouveau mot de passe. Aucun privilege administrateur cote navigateur client.
        conn.execute("""CREATE TABLE IF NOT EXISTS demandes_reinit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom_wifi TEXT NOT NULL, demande_le TEXT DEFAULT '', demande_ts INTEGER DEFAULT 0,
            ip TEXT DEFAULT '', statut TEXT DEFAULT 'en_attente',
            jeton_hash TEXT DEFAULT '', expire_ts INTEGER DEFAULT 0,
            traite_le TEXT DEFAULT '', traite_par TEXT DEFAULT '')""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_reinit_wifi "
                     "ON demandes_reinit(nom_wifi, statut)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_reinit_jeton "
                     "ON demandes_reinit(jeton_hash)")
        # tentatives de connexion par COMPTE client : le limiteur par IP ne protege pas un
        # compte attaque depuis plusieurs adresses. Cinq echecs bloquent le compte 15 min.
        conn.execute("""CREATE TABLE IF NOT EXISTS tentatives_client (
            nom_wifi TEXT PRIMARY KEY, echecs INTEGER DEFAULT 0,
            maj_ts INTEGER DEFAULT 0, bloque_jusqua INTEGER DEFAULT 0)""")
        # jetons d'API nommes : empreinte PBKDF2, echeance, revocation par suppression
        conn.execute("""CREATE TABLE IF NOT EXISTS jetons_api (
            nom TEXT PRIMARY KEY, empreinte TEXT, expire_ts INTEGER DEFAULT 0,
            cree_le TEXT, par TEXT DEFAULT '')""")
        # perimetre et droits d'un jeton : un agent ne recoit que SON perimetre et que les
        # droits listes. Vide = jeton historique : lecture seule, tous les clients.
        colonnes_jetons = {r["name"] for r in conn.execute("PRAGMA table_info(jetons_api)")}
        for manquante, definition in (("portee", "TEXT DEFAULT ''"),
                                      ("droits", "TEXT DEFAULT ''")):
            if manquante not in colonnes_jetons:
                conn.execute(f"ALTER TABLE jetons_api ADD COLUMN {manquante} {definition}")
        conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, vendeur TEXT, code TEXT, ip TEXT,
            debut_ts INTEGER, debut_txt TEXT, fin_ts INTEGER, fin_txt TEXT)""")
        # horodatage machine, pour les compteurs jour/semaine/mois
        for table in ("tickets", "historique"):
            colonnes = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "ts" not in colonnes:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN ts INTEGER")
        # lot de codes : client Wi-Fi d'origine, statut du code, date d'utilisation
        colonnes = {r["name"] for r in conn.execute("PRAGMA table_info(tickets)")}
        for manquante, definition in (("lot", "TEXT DEFAULT ''"),
                                      ("client_wifi", "TEXT DEFAULT ''"),
                                      ("statut", "TEXT DEFAULT 'vendu'"),
                                      ("utilise_le", "TEXT DEFAULT ''")):
            if manquante not in colonnes:
                # les codes existants etaient deja vendus : statut 'vendu' par defaut
                conn.execute(f"ALTER TABLE tickets ADD COLUMN {manquante} {definition}")
        for coupure, duree, prix in TARIFS_DEFAUT:
            conn.execute("INSERT OR IGNORE INTO tarifs (coupure, duree, prix) VALUES (?, ?, ?)", (coupure, duree, prix))
        # Migration de grille : 200/500/1000 F (1/7/30 jours) -> 500/1000/3500 F (1/7/30 jours).
        # Les libelles de duree sont reecrits pour les coupures qui existent toujours, afin
        # qu'une base ancienne raconte la meme grille qu'une base neuve.
        for coupure, ancienne, nouvelle in ((500, "7 Jours", "1 Jour"), (500, "2 Jours", "1 Jour"),
                                            (1000, "30 Jours", "7 Jours"), (1000, "5 Jours", "7 Jours")):
            conn.execute("UPDATE tarifs SET duree = ? WHERE coupure = ? AND duree = ?",
                         (nouvelle, coupure, ancienne))
        # L'ancienne coupure 200 sort de la grille, mais seulement si elle n'a jamais servi :
        # un ticket vendu a 200 F doit garder son tarif lisible.
        conn.execute("DELETE FROM tarifs WHERE coupure = 200 "
                     "AND NOT EXISTS (SELECT 1 FROM tickets WHERE coupure = 200)")
        # (l'ancienne purge du tarif 3500 est retiree : 3500 F est desormais la coupure 30 jours)
    # reprise des anciennes lignes (date_heure texte -> epoch)
    for table in ("tickets", "historique"):
        try:
            lignes = conn.execute(f"SELECT id, date_heure FROM {table} WHERE ts IS NULL").fetchall()  # nosec B608
        except sqlite3.OperationalError:
            lignes = []
        for ident, quand in lignes:
            try:
                conn.execute(f"UPDATE {table} SET ts = ? WHERE id = ?",  # nosec B608
                             (int(datetime.strptime(quand, "%d/%m/%Y a %H:%M").timestamp()), ident))
            except (TypeError, ValueError):
                pass
    # numerotation des fiches anciennes (001, 002, ...)
    deja = int(conn.execute("SELECT COALESCE(MAX(numero), 0) FROM vendeurs").fetchone()[0])
    a_numeroter = conn.execute("SELECT nom FROM vendeurs WHERE numero IS NULL "
                               "ORDER BY cree_le, nom").fetchall()
    for decalage, ligne in enumerate(a_numeroter, start=1):
        conn.execute("UPDATE vendeurs SET numero = ? WHERE nom = ?", (deja + decalage, ligne["nom"]))
    # identifiants : toute fiche active sans mot de passe en recoit un (chiffre)
    sans_mdp = conn.execute("SELECT nom FROM vendeurs WHERE actif = 1 "
                            "AND COALESCE(mdp_chiffre, '') = ''").fetchall()
    for ligne in sans_mdp:
        conn.execute("UPDATE vendeurs SET mdp_chiffre = ?, mdp_maj_le = ? WHERE nom = ?",
                     (chiffrer(generer_mot_de_passe()), _now(), ligne["nom"]))
    # codes d'acces absents ou trop courts (6 caracteres, enumerables) : regeneres en 12
    courts = conn.execute("SELECT nom FROM vendeurs WHERE COALESCE(code_acces, '') = '' "
                          "OR LENGTH(code_acces) < 10").fetchall()
    for ligne in courts:
        conn.execute("UPDATE vendeurs SET code_acces = ? WHERE nom = ?",
                     (_nouveau_code(conn), ligne["nom"]))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- vendeurs ---
def _prochain_numero(conn) -> int:
    """Numerotation continue 001, 002, 003... (reprise apres le plus grand connu)."""
    ligne = conn.execute("SELECT COALESCE(MAX(numero), 0) FROM vendeurs").fetchone()
    return int(ligne[0]) + 1


def _nouveau_code(conn) -> str:
    """Code court et unique qui sert de lien direct : t.me/bot?start=CODE.

    12 caracteres hexadecimaux (48 bits) : un code de 6 caracteres se laissait
    enumerer en quelques heures a raison de 100 requetes par seconde.
    """
    while True:
        code = secrets.token_hex(6).upper()
        if not conn.execute("SELECT 1 FROM vendeurs WHERE code_acces = ?", (code,)).fetchone():
            return code


def code_acces(db_path, nom: str) -> str:
    """Code du vendeur, cree a la volee pour les fiches qui n'en ont pas."""
    nom = normaliser(nom)
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT code_acces FROM vendeurs WHERE nom = ?", (nom,)).fetchone()
        if not ligne:
            return ""
        if ligne["code_acces"]:
            return ligne["code_acces"]
        code = _nouveau_code(conn)
        with conn:
            conn.execute("UPDATE vendeurs SET code_acces = ? WHERE nom = ?", (code, nom))
        return code
    finally:
        conn.close()


def vendeur_par_code(db_path, code: str) -> str | None:
    code = (code or "").strip().upper()
    if not code:
        return None
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT nom FROM vendeurs WHERE code_acces = ? AND actif = 1",
                             (code,)).fetchone()
        return ligne["nom"] if ligne else None
    finally:
        conn.close()


# Une seule source pour la civilite : MR / MME / MLLE sont les valeurs stockees, les
# libelles longs servent a l'affichage. Les anciennes fiches (M, Monsieur, Madame...)
# restent lisibles : elles sont dans le dictionnaire, jamais reecrites d'office.
CIVILITES = {"MR": "Monsieur", "MME": "Madame", "MLLE": "Mademoiselle",
             "M": "Monsieur", "MONSIEUR": "Monsieur",
             "MADAME": "Madame", "MADEMOISELLE": "Mademoiselle"}
# Ce que l'on propose a l'utilisateur : valeur stockee -> libelle du bouton
CIVILITES_CHOIX = (("MR", "Mr"), ("MME", "Mme"), ("MLLE", "Mlle"))
CIVILITES_CLIENT = tuple(valeur for valeur, _ in CIVILITES_CHOIX)


def normaliser_civilite(valeur: str) -> str:
    """MR / MME / MLLE, sinon vide. Accepte Mr, Monsieur, M., Mme, Mlle, Mademoiselle."""
    v = (valeur or "").strip().upper().replace(".", "").replace(" ", "")
    if v in ("MME", "ME", "MM", "MADAME", "F", "FEMME"):
        return "MME"
    if v in ("MLLE", "MLE", "MELLE", "MADEMOISELLE"):
        return "MLLE"
    if v in ("M", "MR", "MONSIEUR", "H", "HOMME"):
        return "MR"
    return ""


def civilite_longue(valeur: str) -> str:
    return CIVILITES.get((valeur or "").strip().upper(), "")


def civilite_courte(valeur: str) -> str:
    """Libelle court pour les tableaux : Mr / Mme / Mlle (vide si non renseignee)."""
    normalisee = normaliser_civilite(valeur)
    return dict((valeur_courte, libelle) for valeur_courte, libelle in CIVILITES_CHOIX).get(
        normalisee, "")


def creer_vendeur(db_path, nom: str, telephone: str = "", zone: str = "",
                  prenom: str = "", email: str = "", nom_wifi: str = "",
                  civilite: str = "", tablette: str = "",
                  mot_de_passe: str = "") -> tuple[bool, str]:
    nom = normaliser(nom)
    if not (2 <= len(nom) <= 24):
        return False, "Le nom doit contenir entre 2 et 24 caracteres utiles (lettres/chiffres)."
    if email and ("@" not in email or "." not in email.split("@")[-1]):
        return False, f"E-mail invalide : {email}"
    demande = (mot_de_passe or "").strip()
    mdp = demande or generer_mot_de_passe()
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT actif FROM vendeurs WHERE nom = ?", (nom,)).fetchone()
        if ligne and ligne["actif"] == 1:
            return False, f"Le vendeur {nom} existe deja."
        with conn:
            if ligne:      # fiche supprimee : on la reactive au lieu d'inserer (nom = cle primaire)
                conn.execute("UPDATE vendeurs SET actif = 1, cree_le = ?, telephone = ?, zone = ?, "
                             "prenom = ?, email = ?, wifi = COALESCE(NULLIF(?, ''), wifi), "
                             "civilite = COALESCE(NULLIF(?, ''), civilite), "
                             "tablette = COALESCE(NULLIF(?, ''), tablette) WHERE nom = ?",
                             (_now(), telephone.strip(), normaliser(zone, 20),
                              normaliser(prenom, 16), email.strip().lower(),
                              normaliser(nom_wifi, 24), normaliser_civilite(civilite),
                              normaliser_tablette(tablette), nom))
            else:
                conn.execute("INSERT INTO vendeurs (nom, actif, cree_le, telephone, zone, prenom, "
                             "email, wifi, civilite, tablette, code_acces, numero) "
                             "VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (nom, _now(), telephone.strip(), normaliser(zone, 20),
                              normaliser(prenom, 16), email.strip().lower(),
                              normaliser(nom_wifi, 24), normaliser_civilite(civilite),
                              normaliser_tablette(tablette),
                              _nouveau_code(conn), _prochain_numero(conn)))
            # mot de passe : conserve s'il existe deja, cree sinon (jamais en clair)
            actuel = conn.execute("SELECT mdp_chiffre FROM vendeurs WHERE nom = ?",
                                  (nom,)).fetchone()
            if demande or not (actuel and actuel["mdp_chiffre"]):
                conn.execute("UPDATE vendeurs SET mdp_chiffre = ?, mdp_maj_le = ? WHERE nom = ?",
                             (chiffrer(mdp), _now(), nom))
            conn.execute("INSERT OR IGNORE INTO soldes (vendeur) VALUES (?)", (nom,))
        demander_envoi(db_path, nom)      # identifiants a faire parvenir au vendeur
        return True, f"Vendeur {nom} enregistre."
    finally:
        conn.close()


def regenerer_mot_de_passe(db_path, nom: str) -> tuple[bool, str, str]:
    """Nouveau mot de passe aleatoire. Renvoie (ok, message, mot de passe en clair)."""
    nom = normaliser(nom)
    mdp = generer_mot_de_passe()
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ?", (nom,)).fetchone():
            return False, f"Vendeur {nom} introuvable.", ""
        with conn:
            conn.execute("UPDATE vendeurs SET mdp_chiffre = ?, mdp_maj_le = ? WHERE nom = ?",
                         (chiffrer(mdp), _now(), nom))
        demander_envoi(db_path, nom)      # nouveau mot de passe = nouvel envoi
        return True, f"Mot de passe de {nom} regenere.", mdp
    finally:
        conn.close()


def maj_vendeur(db_path, nom: str, champs: dict) -> tuple[bool, str]:
    """Met a jour un ou plusieurs champs de la fiche (et renomme si besoin)."""
    nom = nom.strip().upper()
    autorises = {"nom", "prenom", "telephone", "email", "zone", "wifi", "civilite",
                 "tablette", "mot_de_passe"}
    champs = {k: v for k, v in champs.items() if k in autorises}
    if not champs:
        return False, "Aucun champ a modifier."
    if "civilite" in champs and (champs["civilite"] or "").strip():
        # MR / MME / MLLE : une valeur libre ("Madame", "Mr.") est convertie, jamais stockee telle quelle
        champs["civilite"] = normaliser_civilite(champs["civilite"])
    if "email" in champs and champs["email"] and ("@" not in champs["email"]):
        return False, f"E-mail invalide : {champs['email']}"
    nouveau_nom = normaliser(champs.get("nom") or nom)
    if not (2 <= len(nouveau_nom) <= 24):
        return False, "Le nom doit contenir entre 2 et 24 caracteres utiles."
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ?", (nom,)).fetchone():
            return False, f"Vendeur {nom} introuvable."
        if nouveau_nom != nom and conn.execute("SELECT 1 FROM vendeurs WHERE nom = ?", (nouveau_nom,)).fetchone():
            return False, f"Le nom {nouveau_nom} est deja pris."
        with conn:
            for champ, valeur in champs.items():
                v = valeur.strip()
                if champ == "mot_de_passe":
                    v = v or generer_mot_de_passe()
                    conn.execute("UPDATE vendeurs SET mdp_chiffre = ?, mdp_maj_le = ? WHERE nom = ?",
                                 (chiffrer(v), _now(), nom))
                    continue
                if champ == "tablette":
                    v = normaliser_tablette(v)
                elif champ == "nom":
                    v = nouveau_nom
                elif champ == "zone":
                    v = v.upper()
                elif champ == "wifi":
                    v = normaliser(v, 24)
                elif champ == "civilite":
                    v = normaliser_civilite(v)
                elif champ == "email":
                    v = v.lower()
                conn.execute(f"UPDATE vendeurs SET {champ} = ? WHERE nom = ?", (v, nom))  # nosec B608
            if nouveau_nom != nom:      # renommage : on propage aux tables liees
                for table in ("soldes", "stock_tickets", "tickets", "historique"):
                    conn.execute(f"UPDATE {table} SET vendeur = ? WHERE vendeur = ?", (nouveau_nom, nom))  # nosec B608
        if champs.keys() & {"mot_de_passe", "tablette"}:   # identifiants modifies
            demander_envoi(db_path, nouveau_nom)
        return True, f"Fiche {nouveau_nom} mise a jour."
    finally:
        conn.close()


def supprimer_vendeur(db_path, nom: str) -> tuple[bool, str]:
    """Desactive le vendeur (historique financier conserve)."""
    nom = nom.strip().upper()
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ? AND actif = 1", (nom,)).fetchone():
            return False, f"Vendeur {nom} introuvable."
        with conn:
            conn.execute("UPDATE vendeurs SET actif = 0 WHERE nom = ?", (nom,))
            conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure) "
                         "VALUES (?, 'SUPPRESSION', 0, ?)", (nom, _now()))
        annuler_envois(db_path, nom)
        return True, f"Vendeur {nom} supprime (historique conserve)."
    finally:
        conn.close()


def retablir_vendeur(db_path, nom: str) -> tuple[bool, str]:
    """Reactive une fiche supprimee (le geste inverse du bouton Supprimer)."""
    nom = nom.strip().upper()
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ? AND actif = 0", (nom,)).fetchone():
            return False, f"Aucune fiche supprimée au nom de {nom}."
        with conn:
            conn.execute("UPDATE vendeurs SET actif = 1 WHERE nom = ?", (nom,))
            conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure) "
                         "VALUES (?, 'RETABLISSEMENT', 0, ?)", (nom, _now()))
        demander_envoi(db_path, nom)      # fiche reactivee : identifiants a jour
        return True, f"Vendeur {nom} rétabli."
    finally:
        conn.close()


def lister_vendeurs(db_path) -> list[dict]:
    conn = connect(db_path)
    rows = conn.execute("SELECT nom FROM vendeurs WHERE actif = 1 ORDER BY nom").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def zones(db_path) -> list[dict]:
    """Regroupement par zone : combien de vendeurs, quel solde, quel volume du jour."""
    conn = connect(db_path)
    try:
        lignes = conn.execute(
            "SELECT COALESCE(NULLIF(zone, ''), 'NON RENSEIGNEE') AS zone, COUNT(*) AS vendeurs "
            "FROM vendeurs WHERE actif = 1 GROUP BY zone ORDER BY vendeurs DESC, zone").fetchall()
    finally:
        conn.close()
    jour = bornes_periodes()["jour"]
    resultat = []
    for ligne in lignes:
        conn = connect(db_path)
        try:
            nb, montant = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(t.coupure), 0) FROM tickets t "  # nosec B608
                "JOIN vendeurs v ON v.nom = t.vendeur "
                "WHERE v.actif = 1 AND v.zone = ? AND t.ts >= ? AND " + EST_VENTE,
                (ligne["zone"], jour)).fetchone()
            noms = [r["nom"] for r in conn.execute(
                "SELECT nom FROM vendeurs WHERE actif = 1 AND zone = ?", (ligne["zone"],))]
        finally:
            conn.close()
        soldes = soldes_groupe_par_coupure(db_path, noms)
        resultat.append({"zone": ligne["zone"], "vendeurs": ligne["vendeurs"],
                         "tickets_jour": int(nb), "montant_jour": float(montant),
                         "solde": soldes["total"], "coupures": soldes["coupures"]})
    return resultat


def code_service(nom_wifi: str, zone: str) -> str:
    """Lien stable d'un client = empreinte courte de (Wi-Fi, zone). Rien a stocker.

    HMAC avec le secret du portail : le code n'est plus calculable par un tiers
    qui connait le nom du Wi-Fi et la zone (l'ancien sha1 l'etait).
    """
    brut = f"{normaliser(nom_wifi, 24)}|{normaliser(zone or '', 20)}"
    return hmac.new(_cle_chiffrement(), ("service|" + brut).encode(),
                    hashlib.sha256).hexdigest()[:10].upper()


def services(db_path) -> list[dict]:
    """Un client = un couple (Wi-Fi, zone). Regroupe ses vendeurs et leurs chiffres.

    Les clients declares dans `clients_wifi` sans aucun vendeur apparaissent aussi :
    une fiche vide existe des la creation, elle se remplit au premier vendeur.
    """
    def vide(cle: tuple[str, str]) -> dict:
        return {"wifi": cle[0], "zone": cle[1], "code": code_service(*cle),
                "slug": slug_service(cle[0], cle[1]),
                "vendeurs": [], "ventes": {"jour": {"tickets": 0, "montant": 0.0},
                                           "semaine": {"tickets": 0, "montant": 0.0},
                                           "mois": {"tickets": 0, "montant": 0.0}},
                "verse": 0.0, "dette": 0.0, "tickets": 0, "declare": False}

    groupes: dict[tuple[str, str], dict] = {}
    for fiche in fiches_tous(db_path):
        cle = (fiche["wifi"] or "", fiche["zone"] or "")
        g = groupes.setdefault(cle, vide(cle))
        g["vendeurs"].append(fiche)
        for periode in ("jour", "semaine", "mois"):
            g["ventes"][periode]["tickets"] += fiche["ventes"][periode]["tickets"]
            g["ventes"][periode]["montant"] += fiche["ventes"][periode]["montant"]
        g["verse"] += fiche["total_verse"]
        g["dette"] += fiche["dette"]
        g["tickets"] += fiche["nb_tickets"]
    conn = connect(db_path)
    try:                                    # clients declares sans vendeur
        declares = [dict(r) for r in conn.execute(
            "SELECT nom_wifi, ville FROM clients_wifi ORDER BY nom_wifi")]
    finally:
        conn.close()
    for d in declares:
        cle = (d.get("nom_wifi") or "", d.get("ville") or "")
        # sans zone, pas de service identifiable : la ligne reste une fiche client
        # incomplète et n'apparait pas dans l'arborescence.
        if cle[0] and cle[1] and cle not in groupes:
            g = vide(cle)
            g["declare"] = True
            groupes[cle] = g
    for g in groupes.values():
        g["verse30"] = sum(versements_periode(db_path, v["nom"], 30) for v in g["vendeurs"])
        g["vendu30"] = g["ventes"]["mois"]["montant"]
        g["manque30"] = max(0.0, g["vendu30"] - g["verse30"])
        g["libelle"] = " - ".join(x for x in (g["wifi"], g["zone"]) if x)
    return sorted(groupes.values(), key=lambda g: (g["wifi"], g["zone"]))


def service_par_code(db_path, code: str) -> dict | None:
    code = (code or "").strip().upper()
    for service in services(db_path):
        if service["code"] == code:
            return service
    return None


# ------------------------------------------------------ arborescence web ---
# Client (Wi-Fi) -> Services (zones) -> Vendeurs -> Tickets. Rien n'est stocke :
# les trois niveaux se derivent des fiches existantes, donc chaque nouveau client
# herite automatiquement du gabarit, sans creation de table ni migration.
def slugifier(texte: str, maxi: int = 40) -> str:
    """'Million Wifi' -> 'million-wifi' ; accents et symboles neutralises."""
    import re
    import unicodedata
    sans = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    propre = re.sub(r"[^A-Za-z0-9]+", "-", sans).strip("-").lower()
    return propre[:maxi].strip("-")


def slug_client(nom_wifi: str) -> str:
    return slugifier(nom_wifi, 32) or "client"


def slug_service(nom_wifi: str, zone: str) -> str:
    base = slug_client(nom_wifi)
    quartier = slugifier(zone or "", 20)
    return f"{base}-{quartier}" if quartier else base


def numero_dans_nom(nom_wifi: str) -> str:
    """Le numero que porte deja le nom d'un Wi-Fi (WIFI_ALINO_0704963142).

    Beaucoup de fiches anciennes n'ont pas de colonne telephone : le numero est
    colle au nom du reseau. On ne retient que les suites d'au moins 8 chiffres,
    sinon un nom comme WIFI_2 ne passerait pour un telephone.
    """
    chiffres = "".join(c for c in (nom_wifi or "") if c.isdigit())
    return chiffres if len(chiffres) >= 8 else ""


def clients(db_path) -> list[dict]:
    """Un client = un Wi-Fi. Ses services = ses zones, agreges depuis les fiches."""
    groupes: dict[str, dict] = {}
    for service in services(db_path):
        wifi = service["wifi"]
        if not wifi:
            continue               # fiches anciennes sans Wi-Fi : hors portail client
        client = groupes.setdefault(wifi, {
            "wifi": wifi, "slug": slug_client(wifi), "services": [],
            "vendeurs": 0, "tickets": 0,
            "ville": "",
            "ventes": {"jour": 0, "semaine": 0, "mois": 0},
        })
        client["services"].append(service)
        client["vendeurs"] += len(service["vendeurs"])
        client["tickets"] += service["tickets"]
        for periode in ("jour", "semaine", "mois"):
            client["ventes"][periode] += service["ventes"][periode]["tickets"]
    for client in groupes.values():
        ref = client_wifi(db_path, client["wifi"]) or {}
        client["ville"] = ref.get("ville") or ville_de(db_path, client["wifi"])
        client["civilite"] = ref.get("civilite") or ""
        client["nom_client"] = ref.get("nom_client") or ""
        client["prenom_client"] = ref.get("prenom_client") or ""
        client["telephone"] = ref.get("telephone") or ""
        # le numero affichable : la fiche si elle le porte, sinon celui du nom du Wi-Fi
        client["numero"] = client["telephone"] or numero_dans_nom(client["wifi"])
    return sorted(groupes.values(), key=lambda c: c["slug"])


def clients_detail(db_path) -> list[dict]:
    """Un client par Wi-Fi avec son identite complete et la liste de ses vendeurs.

    Le rattachement se fait par le champ `vendeurs.wifi` : c'est l'identite stable du client.
    Un vendeur sans Wi-Fi n'appartient a personne et n'est donc pas invente ici ; il reste
    dans `vendeurs_sans_client` pour etre signale, pas pour etre fondu dans une zone.
    """
    conn = connect(db_path)
    try:
        clients = [dict(l) for l in conn.execute(
            "SELECT nom_wifi, COALESCE(ville, '') AS ville, COALESCE(pays, '') AS pays, "
            "COALESCE(civilite, '') AS civilite, COALESCE(nom_client, '') AS nom_client, "
            "COALESCE(prenom_client, '') AS prenom_client, "
            "COALESCE(telephone, '') AS telephone FROM clients_wifi "
            "ORDER BY pays, ville, nom_client")]
        vendeurs = [dict(l) for l in conn.execute(
            "SELECT nom, COALESCE(prenom, '') AS prenom, COALESCE(telephone, '') AS telephone, "
            "COALESCE(wifi, '') AS wifi, COALESCE(numero, 0) AS numero, actif "
            "FROM vendeurs ORDER BY numero, nom")]
    finally:
        conn.close()
    par_wifi: dict[str, list[dict]] = {}
    for vendeur in vendeurs:
        par_wifi.setdefault(vendeur["wifi"], []).append(vendeur)
    for client in clients:
        client["vendeurs"] = par_wifi.get(client["nom_wifi"], [])
        client["nb_vendeurs_actifs"] = sum(1 for v in client["vendeurs"] if v["actif"])
        client["numero"] = client["telephone"] or numero_dans_nom(client["nom_wifi"])
    return clients


def vendeurs_sans_client(db_path) -> list[dict]:
    """Vendeurs actifs dont le Wi-Fi ne correspond a aucune fiche client (a rattacher)."""
    connues = {c["nom_wifi"] for c in clients_detail(db_path)}
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT nom, COALESCE(prenom, '') AS prenom, COALESCE(telephone, '') AS telephone, "
            "COALESCE(wifi, '') AS wifi, COALESCE(zone, '') AS zone, actif FROM vendeurs "
            "WHERE actif = 1 ORDER BY numero, nom")]
    finally:
        conn.close()
    return [v for v in lignes if v["wifi"] not in connues]


def annuaire_clients(db_path) -> list[dict]:
    """Clients regroupes par pays puis par ville, avec leurs vendeurs.

    Structure : [{pays, clients, vendeurs, villes: [{ville, clients: [fiche...], nb_vendeurs}]}].
    Un pays ou une ville vide n'est pas cache : il s'affiche « NON RENSEIGNE », sinon un
    client sans ville disparaitrait du regroupement.
    """
    pays_groupes: dict[str, dict] = {}
    for client in clients_detail(db_path):
        pays = (client["pays"] or "").strip().upper() or "PAYS NON RENSEIGNE"
        ville = (client["ville"] or "").strip().upper() or "VILLE NON RENSEIGNEE"
        groupe = pays_groupes.setdefault(pays, {"pays": pays, "villes": {},
                                                "clients": 0, "vendeurs": 0})
        groupe["villes"].setdefault(ville, {"ville": ville, "clients": []})["clients"].append(client)
        groupe["clients"] += 1
        groupe["vendeurs"] += client["nb_vendeurs_actifs"]
    sortie = []
    for pays in sorted(pays_groupes.values(), key=lambda p: p["pays"]):
        pays["villes"] = [pays["villes"][v] for v in sorted(pays["villes"])]
        sortie.append(pays)
    return sortie


def zones_connues(db_path) -> list[str]:
    """Toutes les zones saisissables : villes des clients + zones des vendeurs."""
    conn = connect(db_path)
    try:
        villes = [r["ville"] for r in conn.execute(
            "SELECT DISTINCT ville FROM clients_wifi WHERE TRIM(ville) <> ''")]
        zones = [r["zone"] for r in conn.execute(
            "SELECT DISTINCT zone FROM vendeurs WHERE TRIM(COALESCE(zone, '')) <> ''")]
    finally:
        conn.close()
    vus, sortie = set(), []
    for libelle in sorted(set(villes + zones)):
        cle = slugifier(libelle, 40)
        if cle and cle not in vus:
            vus.add(cle)
            sortie.append(libelle.strip())
    return sortie


def clients_par_zone(db_path, zone: str) -> list[dict]:
    """Clients dont la ville ou une zone de service contient la recherche.

    Comparaison sur la forme neutralisee (sans accents, sans casse) : « Soubré »,
    « soubre » et « SOUBRE » donnent le meme resultat.
    """
    motif = slugifier(zone or "", 40)
    if not motif:
        return []
    trouve = []
    for client in clients(db_path):
        zones = {client.get("ville") or ""} | {s["zone"] for s in client["services"]}
        correspond = sorted({z for z in zones if z and motif in slugifier(z, 40)})
        if correspond:
            fiche = dict(client)
            fiche["zones_trouvees"] = correspond
            trouve.append(fiche)
    return trouve


def client_par_slug(db_path, slug: str) -> dict | None:
    slug = (slug or "").strip().lower()
    for client in clients(db_path):
        if client["slug"] == slug:
            return client
    return None


def service_par_slug(db_path, slug: str) -> dict | None:
    slug = (slug or "").strip().lower()
    for service in services(db_path):
        if service["slug"] == slug:
            return service
    return None


def vendeur_par_numero(db_path, identifiant: str) -> str | None:
    """'001', '1' ou un nom -> nom du vendeur actif (None si inconnu)."""
    brut = (identifiant or "").strip()
    if not brut:
        return None
    conn = connect(db_path)
    try:
        if brut.isdigit():
            ligne = conn.execute("SELECT nom FROM vendeurs WHERE actif = 1 AND numero = ?",
                                 (int(brut),)).fetchone()
        else:
            ligne = conn.execute("SELECT nom FROM vendeurs WHERE actif = 1 AND nom = ?",
                                 (normaliser(brut),)).fetchone()
        return ligne["nom"] if ligne else None
    finally:
        conn.close()


def vendeur_dans_service(db_path, nom: str, service: dict) -> bool:
    """Garde-fou : une page service ne touche que ses propres vendeurs."""
    fiche = fiche_vendeur(db_path, nom)
    return (fiche["wifi"] or "") == (service.get("wifi") or "") and \
           (fiche["zone"] or "") == (service.get("zone") or "")


def chercher_dans_service(db_path, service: dict, motif: str) -> list[dict]:
    """Recherche par nom, prenom, telephone ou « nom prenom », limitee au service.

    Chaque mot du motif doit apparaitre dans « NOM PRENOM TELEPHONE » du vendeur : taper
    « BADA BADA » — la forme affichee dans la liste, copiee telle quelle — trouve donc BADA,
    et « BADA 0749 » aussi. Avant, seule une sous-chaine exacte etait testee : un nom
    affiche avec son prenom ne correspondait a rien.
    """
    mots = [m for m in (motif or "").strip().upper().split() if m]
    if not mots:
        return []
    trouves = []
    for vendeur in service.get("vendeurs", []):
        fiche = " ".join((vendeur["nom"], vendeur.get("prenom") or "",
                          vendeur.get("telephone") or "")).upper()
        if all(mot in fiche for mot in mots):
            trouves.append(vendeur)
    return trouves


def versements_periode(db_path, vendeur: str, jours: int = 30) -> float:
    """Somme des versements enregistres sur les N derniers jours."""
    depuis = int((datetime.now() - timedelta(days=jours)).timestamp())
    conn = connect(db_path)
    try:
        total = conn.execute("SELECT COALESCE(SUM(montant), 0) FROM historique "
                             "WHERE vendeur = ? AND type_action = 'VERSER' AND ts >= ?",
                             (normaliser(vendeur), depuis)).fetchone()[0]
        return float(total or 0)
    finally:
        conn.close()


def vendeur_par_code_acces(db_path, code: str) -> str | None:
    """Code de rattachement (lien client) -> vendeur actif."""
    code = (code or "").strip().upper()
    if not code:
        return None
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT nom FROM vendeurs WHERE code_acces = ? AND actif = 1",
                             (code,)).fetchone()
        return ligne["nom"] if ligne else None
    finally:
        conn.close()


def vendeurs_actifs(db_path) -> int:
    conn = connect(db_path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM vendeurs WHERE actif = 1").fetchone()[0])
    finally:
        conn.close()


def derniers_tickets(db_path, vendeur: str, limite: int = 8) -> list[dict]:
    """Tickets emis, du plus recent au plus ancien, avec date et heure."""
    conn = connect(db_path)
    try:
        lignes = conn.execute(
            "SELECT code, coupure, duree, cree_le, ts FROM tickets WHERE vendeur = ? "
            "ORDER BY COALESCE(ts, 0) DESC, id DESC LIMIT ?",
            (normaliser(vendeur), limite)).fetchall()
    finally:
        conn.close()
    resultat = []
    for ligne in lignes:
        d = dict(ligne)
        if d.get("ts"):
            d["heure"] = datetime.fromtimestamp(d["ts"]).strftime("%d/%m/%Y %H:%M")
        else:
            d["heure"] = d.get("cree_le") or "—"
        resultat.append(d)
    return resultat


def tickets_du_client(db_path, nom_wifi: str, limite: int = 300) -> list[dict]:
    """Les tickets d'UN client : son Wi-Fi, et les anciennes lignes de ses vendeurs.

    Une ligne ancienne peut ne pas porter `client_wifi` : on rattache alors par le
    vendeur, a condition qu'il appartienne a ce Wi-Fi. Aucun ticket d'un autre client
    ne peut donc apparaitre. Tri : le plus recent d'abord.
    """
    nom = normaliser(nom_wifi, 24)
    if not nom:
        return []
    conn = connect(db_path)
    try:
        vendeurs = [r["nom"] for r in conn.execute(
            "SELECT nom FROM vendeurs WHERE wifi = ?", (nom,))]
        requete = ("SELECT code, coupure, duree, vendeur, COALESCE(client_wifi, '') AS client_wifi, "
                   "COALESCE(statut, 'vendu') AS statut, cree_le, COALESCE(utilise_le, '') AS utilise_le, "
                   "ts FROM tickets WHERE client_wifi = ?")
        valeurs: list = [nom]
        if vendeurs:
            requete += " OR (COALESCE(client_wifi, '') = '' AND vendeur IN (" \
                       + ",".join("?" * len(vendeurs)) + "))"
            valeurs += vendeurs
        requete += " ORDER BY COALESCE(ts, 0) DESC, id DESC LIMIT ?"
        valeurs.append(int(limite))
        lignes = [dict(l) for l in conn.execute(requete, tuple(valeurs))]
    finally:
        conn.close()
    for ligne in lignes:
        ligne["emis"] = (datetime.fromtimestamp(ligne["ts"]).strftime("%d/%m/%Y %H:%M")
                         if ligne.get("ts") else (ligne.get("cree_le") or "—"))
    return lignes


def compte_tickets_client(db_path, nom_wifi: str) -> dict:
    """Combien de tickets du client par etat (disponible / utilise / expire / vendu)."""
    comptes = {statut: 0 for statut in STATUTS_CODE}
    for ligne in tickets_du_client(db_path, nom_wifi, limite=100000):
        comptes[ligne["statut"]] = comptes.get(ligne["statut"], 0) + 1
    comptes["total"] = sum(comptes.values())
    return comptes


# ------------------------------------------- contrat client (modele « Etos ») ---
# Un SEUL contrat, defini ici : il n'y a pas de fichier maitre a maintenir a cote du
# code, donc rien a resynchroniser a la main. Modifier ce bloc change la version.
CONTRAT_CLIENT = {
    "version": "v1",
    "champs_obligatoires": ("civilite", "nom_client", "ville"),
    "civilites": CIVILITES_CLIENT,
    "acces_plateforme": True,
}


def empreinte_contrat(modele: dict | None = None) -> str:
    """Empreinte courte du contrat : identique tant que les regles ne changent pas."""
    import hashlib
    import json as _json
    matiere = _json.dumps(modele if modele is not None else CONTRAT_CLIENT,
                          sort_keys=True, ensure_ascii=False, default=list)
    return hashlib.sha256(matiere.encode()).hexdigest()[:12]


def ecart_client(db_path, nom_wifi: str) -> dict:
    """Ce client est-il au niveau du contrat ? Sinon, pourquoi (motifs lisibles).

    Regles verifiees : civilite renseignee, nom du client, ville/zone, acces plateforme.
    Aucun nom n'est reecrit, aucune civilite n'est devinee.
    """
    nom = normaliser(nom_wifi, 24)
    fiche = client_wifi(db_path, nom) or {}
    motifs = []
    if not normaliser_civilite(fiche.get("civilite")):
        motifs.append("civilité absente")
    if not (fiche.get("nom_client") or "").strip():
        motifs.append("nom du client absent")
    if not (fiche.get("ville") or "").strip():
        motifs.append("ville/zone absente")
    if CONTRAT_CLIENT.get("acces_plateforme") and not a_un_mot_de_passe_client(db_path, nom):
        motifs.append("pas d'accès à sa plateforme")
    return {"nom_wifi": nom,
            "ville": (fiche.get("ville") or "").strip().upper(),
            "nom_client": (fiche.get("nom_client") or "").strip(),
            "version": empreinte_contrat(),
            "statut": "au_niveau" if not motifs else "en_retard",
            "motifs": motifs}


def tableau_conformite(db_path) -> dict:
    """Tous les clients face au contrat, plus les compteurs pour l'affichage."""
    conn = connect(db_path)
    try:
        noms = [r["nom_wifi"] for r in conn.execute(
            "SELECT nom_wifi FROM clients_wifi ORDER BY ville, nom_client, nom_wifi")]
    finally:
        conn.close()
    clients = [ecart_client(db_path, nom) for nom in noms]
    return {"empreinte": empreinte_contrat(),
            "total": len(clients),
            "au_niveau": sum(1 for c in clients if c["statut"] == "au_niveau"),
            "en_retard": sum(1 for c in clients if c["statut"] == "en_retard"),
            "clients": clients}


def corriger_client(db_path, nom_wifi: str) -> list[str]:
    """Corrections SURES du contrat : jamais une identite devinee, jamais un secret cree.

    - civilite : une valeur libre deja presente est ramenee a MR/MME/MLLE ("Monsieur" ->
      MR, "M" -> MR) ; une civilite VIDE reste vide ;
    - pays vide : la valeur par defaut de la base ;
    - telephone : espaces normalises.
    """
    nom = normaliser(nom_wifi, 24)
    fiche = client_wifi(db_path, nom) or {}
    if not fiche:
        return []
    corrections = []
    brut = (fiche.get("civilite") or "").strip()
    propre = normaliser_civilite(brut)
    if brut and propre and propre != brut:
        conn = connect(db_path)
        try:
            with conn:
                conn.execute("UPDATE clients_wifi SET civilite = ? WHERE nom_wifi = ?", (propre, nom))
        finally:
            conn.close()
        corrections.append(f"civilité {brut} → {propre}")
    if not (fiche.get("pays") or "").strip():
        conn = connect(db_path)
        try:
            with conn:
                conn.execute("UPDATE clients_wifi SET pays = 'COTE D IVOIRE' WHERE nom_wifi = ?",
                             (nom,))
        finally:
            conn.close()
        corrections.append("pays par défaut")
    tel = fiche.get("telephone") or ""
    if tel and normaliser_telephone(tel) != tel:
        conn = connect(db_path)
        try:
            with conn:
                conn.execute("UPDATE clients_wifi SET telephone = ? WHERE nom_wifi = ?",
                             (normaliser_telephone(tel), nom))
        finally:
            conn.close()
        corrections.append("téléphone normalisé")
    return corrections


def synchroniser_clients(db_path) -> dict:
    """Applique les corrections sures a TOUS les clients et rend le compte-rendu.

    A n'appeler qu'apres une validation humaine : le bot passe par `approbations`
    (action SYNCHRO_CLIENTS) et n'execute ceci que dans la branche ✅.
    """
    conn = connect(db_path)
    try:
        noms = [r["nom_wifi"] for r in conn.execute(
            "SELECT nom_wifi FROM clients_wifi ORDER BY ville, nom_client, nom_wifi")]
    finally:
        conn.close()
    details = []
    for nom in noms:
        corrections = corriger_client(db_path, nom)
        etat = ecart_client(db_path, nom)
        details.append({"nom_wifi": nom, "corrections": corrections,
                        "statut": etat["statut"], "motifs": etat["motifs"]})
    return {"empreinte": empreinte_contrat(),
            "horodatage": _now(),
            "total": len(details),
            "au_niveau": sum(1 for d in details if d["statut"] == "au_niveau"),
            "en_retard": sum(1 for d in details if d["statut"] == "en_retard"),
            "corriges": sum(1 for d in details if d["corrections"]),
            "details": details}


def duree_lisible(secondes: int) -> str:
    """1 h 14 m 48 s — jamais '0 s' pour une session qui vient de commencer."""
    secondes = max(0, int(secondes or 0))
    heures, reste = divmod(secondes, 3600)
    minutes, sec = divmod(reste, 60)
    if heures:
        return f"{heures} h {minutes:02d} m {sec:02d} s"
    if minutes:
        return f"{minutes} m {sec:02d} s"
    return f"{sec} s"


def ouvrir_session(db_path, vendeur: str, code: str, ip: str = "") -> int:
    """Enregistre une connexion hotspot. Renvoie l'id de la session."""
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO sessions (vendeur, code, ip, debut_ts, debut_txt) VALUES (?, ?, ?, ?, ?)",
                (normaliser(vendeur), code, ip, int(time.time()), _now()))
        return int(cur.lastrowid)
    finally:
        conn.close()


def fermer_session(db_path, ident: int) -> bool:
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE sessions SET fin_ts = ?, fin_txt = ? "
                               "WHERE id = ? AND fin_ts IS NULL",
                               (int(time.time()), _now(), ident))
        return cur.rowcount > 0
    finally:
        conn.close()


def vendeur_du_code(db_path, code: str) -> str | None:
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT vendeur FROM tickets WHERE code = ?",
                             ((code or "").strip(),)).fetchone()
        return ligne["vendeur"] if ligne else None
    finally:
        conn.close()


def sessions_ouvertes(db_path) -> list[dict]:
    conn = connect(db_path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM sessions WHERE fin_ts IS NULL ORDER BY debut_ts").fetchall()]
    finally:
        conn.close()


def sessions_vendeur(db_path, vendeur: str, limite: int = 12) -> list[dict]:
    conn = connect(db_path)
    try:
        lignes = conn.execute(
            "SELECT * FROM sessions WHERE vendeur = ? ORDER BY debut_ts DESC LIMIT ?",
            (normaliser(vendeur), limite)).fetchall()
    finally:
        conn.close()
    maintenant = int(time.time())
    resultat = []
    for ligne in lignes:
        d = dict(ligne)
        d["duree_s"] = (d["fin_ts"] or maintenant) - d["debut_ts"]
        d["duree"] = duree_lisible(d["duree_s"])
        d["en_cours"] = d["fin_ts"] is None
        resultat.append(d)
    return resultat


def synchroniser_sessions_detail(db_path, hotes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Comme synchroniser_sessions, mais rend le detail des entrees et des sorties.

    Chaque element porte {vendeur, code, ip, debut_txt|fin_txt} : de quoi notifier
    le bot de surveillance sans reinterroger la base.
    """
    vus: dict[str, str] = {}
    for hote in hotes:
        code = (hote.get("user") or "").strip()
        vendeur = vendeur_du_code(db_path, code)
        if not vendeur:
            continue
        vus[code] = vendeur

    conn = connect(db_path)
    try:
        ouvertes = {r["code"]: dict(r) for r in conn.execute(
            "SELECT * FROM sessions WHERE fin_ts IS NULL").fetchall()}
    finally:
        conn.close()

    entrees, sorties = [], []
    for code, vendeur in vus.items():
        if code in ouvertes:
            continue
        ip = next((h.get("address") or "" for h in hotes
                   if (h.get("user") or "").strip() == code), "")
        ident = ouvrir_session(db_path, vendeur, code, ip)
        entrees.append({"id": ident, "vendeur": vendeur, "code": code, "ip": ip})
    for code, ligne in ouvertes.items():
        if code in vus:
            continue
        if fermer_session(db_path, ligne["id"]):
            sorties.append({"id": ligne["id"], "vendeur": ligne["vendeur"], "code": code,
                            "ip": ligne.get("ip") or "", "debut_txt": ligne.get("debut_txt") or ""})
    return entrees, sorties


def synchroniser_sessions(db_path, hotes: list[dict]) -> tuple[int, int]:
    """Aligne les sessions sur ce que le routeur voit maintenant.

    hotes = [{'user': code_ticket, 'address': ip}] — un code inconnu est ignore
    (ce n'est pas un ticket a nous). Renvoie (ouvertes, fermees).
    """
    entrees, sorties = synchroniser_sessions_detail(db_path, hotes)
    return len(entrees), len(sorties)


def creer_approbation(db_path, action: str, cible: str, detail: str, payload: str = "") -> int:
    """Met une action sensible en attente : rien ne s'execute sans un ✅ humain."""
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("INSERT INTO approbations (cree_le, ts, action, cible, detail, payload) "
                               "VALUES (?, ?, ?, ?, ?, ?)",
                               (_now(), int(time.time()), action, cible, detail, payload))
        return int(cur.lastrowid)
    finally:
        conn.close()


def approbations(db_path, statut: str = "en_attente", notifiees: bool | None = None) -> list[dict]:
    conn = connect(db_path)
    try:
        requete = "SELECT * FROM approbations WHERE statut = ?"
        if notifiees is not None:
            requete += " AND notifie = 0" if notifiees is False else " AND notifie = 1"
        lignes = conn.execute(requete + " ORDER BY id", (statut,)).fetchall()
        return [dict(r) for r in lignes]
    finally:
        conn.close()


def approbation(db_path, ident: int) -> dict | None:
    """Une demande precise, quel que soit son statut (pour autoriser QUI decide)."""
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT * FROM approbations WHERE id = ?",
                             (int(ident),)).fetchone()
        return dict(ligne) if ligne else None
    finally:
        conn.close()


def marquer_notifiee(db_path, ident: int) -> None:
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("UPDATE approbations SET notifie = 1 WHERE id = ?", (ident,))
    finally:
        conn.close()


def marquer_rapport_livre(db_path, ident: int) -> None:
    """Le rapport demande a ete envoye : la demande ne peut plus etre rejouee."""
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("UPDATE approbations "
                         "SET detail = COALESCE(detail, '') || ' | rapport envoye le ' || ? "
                         "WHERE id = ?", (_now(), int(ident)))
    finally:
        conn.close()


def decider_approbation(db_path, ident: int, valider: bool, par: int) -> tuple[bool, str, dict | None]:
    """Enregistre la decision humaine. Renvoie (ok, message, ligne)."""
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT * FROM approbations WHERE id = ?", (ident,)).fetchone()
        if not ligne:
            return False, "Demande introuvable.", None
        if ligne["statut"] != "en_attente":
            return False, f"Demande déjà traitée ({ligne['statut']}).", dict(ligne)
        statut = "valide" if valider else "refuse"
        with conn:
            conn.execute("UPDATE approbations SET statut = ?, decide_le = ?, decide_par = ? WHERE id = ?",
                         (statut, _now(), int(par), ident))
        return True, f"Demande {ident} : {statut}.", dict(ligne)
    finally:
        conn.close()


SCRIPTS_RELANCABLES = ("bot_client.py", "bot_surveillance.py", "portail.py")


def chats_du_vendeur(db_path, nom: str) -> list[int]:
    """Chats Telegram rattaches a un vendeur (pour lui ecrire depuis un incident)."""
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT chat_id FROM acces_client WHERE vendeur = ?",
                            (normaliser(nom),)).fetchall()
        return [int(r["chat_id"]) for r in rows]
    finally:
        conn.close()


# -------------------------------------------------- envoi des identifiants ----
# Une seule voie de livraison : la couche metier met en file, le bot client livre.
# C'est le seul a pouvoir ecrire a un vendeur (le vendeur a ouvert SON lien). Une
# creation faite depuis le bot de surveillance reste donc en attente jusqu'a ce
# que le bot client passe -- ou que le vendeur ouvre son lien, s'il ne l'a pas fait.
MAX_TENTATIVES = 3


def demander_envoi(db_path, vendeur: str, type_envoi: str = "IDENTIFIANTS") -> int | None:
    """Met un envoi en file. Renvoie None si un envoi identique attend deja."""
    nom = normaliser(vendeur)
    if not nom:
        return None
    conn = connect(db_path)
    try:
        deja = conn.execute("SELECT id FROM envois WHERE vendeur = ? AND type = ? "
                            "AND envoye_le = '' AND tentatives < ?",
                            (nom, type_envoi, MAX_TENTATIVES)).fetchone()
        if deja:
            return None
        with conn:
            cur = conn.execute("INSERT INTO envois (vendeur, type, cree_le, ts, envoye_le, tentatives) "
                               "VALUES (?, ?, ?, ?, '', 0)", (nom, type_envoi, _now(), int(time.time())))
        return int(cur.lastrowid)
    finally:
        conn.close()


def envois_en_attente(db_path) -> list[dict]:
    """Envois pas encore delivres et encore tentables, du plus ancien au plus recent."""
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT * FROM envois WHERE envoye_le = '' AND tentatives < ? "
                            "ORDER BY id", (MAX_TENTATIVES,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def marquer_envoi(db_path, ident: int, erreur: str = "") -> None:
    """Envoi delivre (erreur vide) ou tentative ratee (tentatives + 1)."""
    conn = connect(db_path)
    try:
        with conn:
            if erreur:
                conn.execute("UPDATE envois SET tentatives = tentatives + 1, erreur = ? WHERE id = ?",
                             (erreur[:120], int(ident)))
            else:
                conn.execute("UPDATE envois SET envoye_le = ?, tentatives = tentatives + 1, "
                             "erreur = '' WHERE id = ?", (_now(), int(ident)))
    finally:
        conn.close()


def annuler_envois(db_path, vendeur: str) -> int:
    """Vendeur supprime : ses envois en attente n'ont plus de destinataire."""
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM envois WHERE vendeur = ? AND envoye_le = ''",
                               (normaliser(vendeur),))
        return cur.rowcount
    finally:
        conn.close()


def relancer_script(db_path, script: str) -> tuple[bool, str]:
    """Relance une brique de la liste fermee, sans shell et sans tuer l'existante.

    Si le verrou de la brique est tenu par un processus vivant, on refuse : relancer
    creerait une seconde instance (deux pollings Telegram = 409).
    """
    if script not in SCRIPTS_RELANCABLES:
        return False, f"Script non autorisé : {script or '(vide)'}"
    base = Path(db_path).resolve().parent
    if not (base / script).exists():
        return False, f"Script introuvable : {script}"
    verrou_brique = base / (script.replace(".py", ".lock"))
    if verrou_brique.exists():
        try:
            pid = int(verrou_brique.read_text(encoding="utf-8").strip() or 0)
        except (ValueError, OSError):
            pid = 0
        if pid and verrou._vivant(pid):
            return False, (f"{script} tourne déjà (pid {pid}) : la relance est refusée par le "
                           f"verrou. Arrête-le d'abord si tu le crois bloqué.")
    interpreteur = base / ".venv" / "Scripts" / "pythonw.exe"
    if not interpreteur.exists():
        interpreteur = base / ".venv" / "Scripts" / "python.exe"
    if not interpreteur.exists():
        return False, "Interpréteur introuvable (.venv/Scripts)."
    try:
        import subprocess
        drapeaux = (getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen([str(interpreteur), str(base / script)], cwd=str(base),
                         creationflags=drapeaux, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except Exception as exc:
        return False, f"Relance impossible : {exc}"
    return True, f"{script} relancé."


def appliquer_approbation(db_path, ligne: dict) -> tuple[bool, str]:
    """Execute l'action validee. Une action inconnue ne fait rien (et le dit)."""
    action, cible = ligne.get("action"), ligne.get("cible") or ""
    if action == "RELANCER_AGENT":
        return relancer_script(db_path, (ligne.get("payload") or "").strip())
    if action == "CONTACTER_VENDEUR":
        # l'envoi Telegram n'appartient pas a la couche base : le bot s'en charge
        return False, "Action de messagerie : transmise par le bot de surveillance."
    if action == "SUPPRIMER_VENDEUR":
        return supprimer_vendeur(db_path, cible)
    if action == "MODIFIER_TARIF":
        try:
            coupure, prix = (ligne.get("payload") or "").split("|", 1)
            return modifier_tarif(db_path, int(coupure), float(prix))
        except (ValueError, TypeError):
            return False, "Payload de tarif illisible."
    if action == "REINITIALISER_CLIENT":
        # l'appel HTTP appartient au bot de surveillance (agent_api) : core ne parle pas
        # au portail. Une validation qui arriverait ici ne doit pas se croire appliquee.
        return False, "Action d'API : appliquée par le bot de surveillance."
    return False, f"Action inconnue : {action}"


def vendeur_existe(db_path, nom: str) -> bool:
    conn = connect(db_path)
    try:
        return conn.execute("SELECT 1 FROM vendeurs WHERE nom = ? AND actif = 1",
                            (normaliser(nom),)).fetchone() is not None
    finally:
        conn.close()


def fiches_tous(db_path) -> list[dict]:
    """Toutes les fiches actives, numerotees, avec ventes et pertes par periode."""
    conn = connect(db_path)
    try:
        noms = [r["nom"] for r in conn.execute(
            "SELECT nom FROM vendeurs WHERE actif = 1 ORDER BY COALESCE(numero, 9999), nom").fetchall()]
    finally:
        conn.close()
    resultat = []
    for nom in noms:
        fiche = fiche_vendeur(db_path, nom)
        fiche["ventes"] = ventes_periodes(db_path, nom)
        fiche["pertes"] = pertes_periodes(db_path, nom)
        resultat.append(fiche)
    return resultat


def rechercher(db_path, motif: str) -> list[dict]:
    """Cherche par nom, telephone ou zone (insensible a la casse)."""
    like = f"%{motif.strip().upper()}%"
    conn = connect(db_path)
    rows = conn.execute(
        "SELECT nom, prenom, telephone, zone, email FROM vendeurs "
        "WHERE actif = 1 AND (UPPER(nom) LIKE ? OR UPPER(prenom) LIKE ? OR telephone LIKE ? "
        "OR UPPER(zone) LIKE ? OR LOWER(email) LIKE ?) "
        "ORDER BY nom LIMIT 20", (like, like, like, like, like.lower())).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def fiche_vendeur(db_path, nom: str) -> dict:
    conn = connect(db_path)
    nom = nom.upper()
    v = conn.execute("SELECT prenom, telephone, zone, email, cree_le, numero, wifi, civilite, "
                     "tablette, mdp_chiffre, mdp_maj_le, code_acces "
                     "FROM vendeurs WHERE nom = ?", (nom,)).fetchone()
    s = conn.execute("SELECT total_pris, total_verse, dette_actuelle FROM soldes WHERE vendeur = ?", (nom,)).fetchone()
    stock = conn.execute("SELECT coupure, duree, quantite_donnee, quantite_coupee FROM stock_tickets "
                         "WHERE vendeur = ? ORDER BY coupure", (nom,)).fetchall()
    nb_tickets = conn.execute("SELECT COUNT(*) FROM tickets WHERE vendeur = ?", (nom,)).fetchone()[0]
    conn.close()
    mdp = dechiffrer(v["mdp_chiffre"]) if v else ""
    return {
        "nom": nom,
        "numero": f"{v['numero']:03d}" if v and v["numero"] else "—",
        "wifi": normaliser(v["wifi"], 24) if v and v["wifi"] else "",
        "civilite": (v["civilite"] if v and v["civilite"] else ""),
        "civilite_longue": civilite_longue(v["civilite"] if v else ""),
        # affichage aligne sur l'identifiant : MAJUSCULES, sans accents ni symboles
        "prenom": normaliser(v["prenom"], 16) if v and v["prenom"] else "",
        "telephone": (v["telephone"] if v else "") or "",
        "email": (v["email"] if v else "") or "",
        "zone": normaliser(v["zone"], 20) if v and v["zone"] else "",
        # date d'ajout de la fiche : la seule date « vendeur » de la base, celle que
        # l'annuaire d'un service affiche (elle ne bouge pas quand on modifie le nom)
        "cree_le": (v["cree_le"] if v and v["cree_le"] else ""),
        # identifiants hotspot : seul le mot de passe est chiffre en base
        "tablette": (v["tablette"] if v and v["tablette"] else ""),
        "mot_de_passe": mdp,
        # blob present mais indechiffrable = cle de chiffrement changee
        "mdp_illisible": bool(v and v["mdp_chiffre"] and not mdp),
        "mdp_maj_le": (v["mdp_maj_le"] if v and v["mdp_maj_le"] else ""),
        "code_acces": (v["code_acces"] if v and v["code_acces"] else ""),
        "total_pris": (s["total_pris"] if s else 0) or 0,
        "total_verse": (s["total_verse"] if s else 0) or 0,
        "dette": (s["dette_actuelle"] if s else 0) or 0,
        "stock": [dict(r) for r in stock],
        "nb_tickets": nb_tickets,
    }


# ------------------------------------------------------------------ stock ----
def tarifs(db_path) -> list[dict]:
    conn = connect(db_path)
    rows = conn.execute("SELECT coupure, duree, prix FROM tarifs ORDER BY coupure").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def prix_de(db_path, coupure: int) -> float:
    conn = connect(db_path)
    row = conn.execute("SELECT prix FROM tarifs WHERE coupure = ?", (coupure,)).fetchone()
    conn.close()
    return float(row["prix"]) if row else float(coupure)


def modifier_tarif(db_path, coupure: int, prix: float) -> tuple[bool, str]:
    if prix <= 0:
        return False, "Le prix doit etre positif."
    conn = connect(db_path)
    with conn:
        conn.execute("UPDATE tarifs SET prix = ? WHERE coupure = ?", (prix, coupure))
    conn.close()
    return True, f"Tarif {coupure} F : prix fixe a {prix:.0f} F."



def attribuer_lot(db_path, vendeur: str, coupure: int, quantite: int) -> tuple[bool, str]:
    vendeur = vendeur.strip().upper()
    if quantite <= 0:
        return False, "La quantite doit etre positive."
    conn = connect(db_path)
    duree = conn.execute("SELECT duree FROM tarifs WHERE coupure = ?", (coupure,)).fetchone()
    if not duree:
        conn.close()
        return False, f"Coupure inconnue : {coupure}."
    with conn:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ?", (vendeur,)).fetchone():
            conn.execute("INSERT INTO vendeurs (nom, actif, cree_le) VALUES (?, 1, ?)", (vendeur, _now()))
            conn.execute("INSERT OR IGNORE INTO soldes (vendeur) VALUES (?)", (vendeur,))
        row = conn.execute("SELECT quantite_donnee FROM stock_tickets WHERE vendeur = ? AND coupure = ?",
                           (vendeur, coupure)).fetchone()
        if row is None:
            conn.execute("INSERT INTO stock_tickets (vendeur, coupure, duree, quantite_donnee, quantite_coupee) "
                         "VALUES (?, ?, ?, ?, 0)", (vendeur, coupure, duree["duree"], quantite))
        else:
            conn.execute("UPDATE stock_tickets SET quantite_donnee = quantite_donnee + ? "
                         "WHERE vendeur = ? AND coupure = ?", (quantite, vendeur, coupure))
        conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure) VALUES (?, ?, 0, ?)",
                     (vendeur, f"LOT_{coupure}F_{quantite}", _now()))
    conn.close()
    return True, f"{quantite} tickets {coupure}F attribues a {vendeur}."


def _code_ticket(coupure: int) -> str:
    return f"MW{coupure}-{secrets.token_hex(3).upper()}"


def creer_tickets(db_path, vendeur: str, coupure: int, quantite: int) -> tuple[bool, str, list[str]]:
    """Genere `quantite` codes de tickets, decremente le stock, met la dette a jour."""
    vendeur = vendeur.strip().upper()
    if quantite <= 0:
        return False, "La quantite doit etre positive.", []
    conn = connect(db_path)
    row = conn.execute("SELECT quantite_donnee, quantite_coupee, duree FROM stock_tickets "
                       "WHERE vendeur = ? AND coupure = ?", (vendeur, coupure)).fetchone()
    if row is None:
        conn.close()
        return False, f"{vendeur} n'a recu aucun forfait {coupure}F.", []
    restant = row["quantite_donnee"] - row["quantite_coupee"]
    if quantite > restant:
        conn.close()
        return False, f"Stock insuffisant : il reste {restant} ticket(s) {coupure}F.", []

    prix = prix_de(db_path, coupure)
    montant = prix * quantite
    codes = []
    with conn:
        conn.execute("UPDATE stock_tickets SET quantite_coupee = quantite_coupee + ? "
                     "WHERE vendeur = ? AND coupure = ?", (quantite, vendeur, coupure))
        for _ in range(quantite):
            code = _code_ticket(coupure)
            conn.execute("INSERT INTO tickets (code, vendeur, coupure, duree, cree_le, ts) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (code, vendeur, coupure, row["duree"], _now(), int(time.time())))
            codes.append(code)
        s = conn.execute("SELECT total_pris, total_verse FROM soldes WHERE vendeur = ?", (vendeur,)).fetchone()
        if s is None:
            conn.execute("INSERT INTO soldes (vendeur, total_pris, total_verse, dette_actuelle) VALUES (?, ?, 0, ?)",
                         (vendeur, montant, montant))
        else:
            tp = (s["total_pris"] or 0) + montant
            conn.execute("UPDATE soldes SET total_pris = ?, dette_actuelle = ? WHERE vendeur = ?",
                         (tp, tp - (s["total_verse"] or 0), vendeur))
        conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure) VALUES (?, ?, ?, ?)",
                     (vendeur, f"TICKETS_{coupure}F_{quantite}", montant, _now()))
    conn.close()
    return True, f"{quantite} ticket(s) {coupure}F crees pour {vendeur} (+{montant:.0f} F dus).", codes


# --------------------------------------- clients Wi-Fi, suivi, codes, comptes --
# Un client Wi-Fi = un nom de Wi-Fi (identite stable) + sa ville et son nom commercial.
# Les vendeurs, tickets et codes s'y rattachent ; rien n'est duplique dans une seconde table.

# CIVILITES_CLIENT est defini une seule fois, plus haut (MR / MME / MLLE) : ne pas le
# redefinir ici, sinon la validation des fiches client accepte les libelles longs.


def definir_client_wifi(db_path, nom_wifi: str, ville: str = "", nom_client: str = "",
                        prenom_client: str = "", civilite: str = "",
                        telephone: str = "", pays: str = "") -> tuple[bool, str]:
    nom = normaliser(nom_wifi, 24)
    if not nom:
        return False, "Le nom du Wi-Fi est obligatoire."
    brut = (civilite or "").strip()
    titre = normaliser_civilite(brut)
    if brut and not titre:
        return False, "Civilité : Mr, Mme ou Mlle."
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO clients_wifi (nom_wifi, ville, nom_client, prenom_client, "
                         "civilite, telephone, pays, cree_le) VALUES (?, ?, ?, ?, ?, ?, "
                         "COALESCE(NULLIF(?, ''), 'COTE D IVOIRE'), ?) "
                         "ON CONFLICT(nom_wifi) DO UPDATE SET "
                         "ville = COALESCE(NULLIF(excluded.ville, ''), ville), "
                         "nom_client = COALESCE(NULLIF(excluded.nom_client, ''), nom_client), "
                         "prenom_client = COALESCE(NULLIF(excluded.prenom_client, ''), prenom_client), "
                         "civilite = COALESCE(NULLIF(excluded.civilite, ''), civilite), "
                         "telephone = COALESCE(NULLIF(excluded.telephone, ''), telephone), "
                         "pays = CASE WHEN ? = '' THEN COALESCE(pays, 'COTE D IVOIRE') "
                         "ELSE excluded.pays END",
                         (nom, normaliser(ville, 30), normaliser(nom_client, 24),
                          normaliser(prenom_client, 16), titre,
                          normaliser_telephone(telephone), normaliser(pays, 30), _now(),
                          normaliser(pays, 30)))
        return True, f"Client {nom} enregistre."
    finally:
        conn.close()


def client_wifi(db_path, nom_wifi: str) -> dict | None:
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT * FROM clients_wifi WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
        return dict(ligne) if ligne else None
    finally:
        conn.close()


def ville_de(db_path, nom_wifi: str) -> str:
    client = client_wifi(db_path, nom_wifi)
    return (client or {}).get("ville", "")


def suivi_vendeur(db_path, vendeur: str, periode: str = "mois") -> dict:
    """Vendu (periode), avance et manquant (soldes cumules), codes par statut.

    `vendu` est le montant des tickets de la periode ; `avance` et `manquant` sont des
    soldes : ce qui a ete verse, et ce qui reste du. Ne pas les additionner entre periodes.
    """
    nom = normaliser(vendeur)
    fiche = fiche_vendeur(db_path, nom)
    ventes = ventes_periodes(db_path, nom).get(periode, {"tickets": 0, "montant": 0.0})
    return {
        "vendeur": nom,
        "periode": periode,
        "vendu": float(ventes["montant"]),
        "tickets": int(ventes["tickets"]),
        "avance": float(fiche["total_verse"]),
        "manquant": float(fiche["dette"]),
        "total_pris": float(fiche["total_pris"]),
        "codes": solde_codes(db_path, vendeur=nom),
        "coupures": solde_par_coupure(db_path, nom, periode),
    }


def suivi_global(db_path, periode: str = "mois") -> dict:
    """Lignes par vendeur actif + ligne de totaux pour la periode choisie."""
    lignes = [suivi_vendeur(db_path, v["nom"], periode) for v in lister_vendeurs(db_path)]
    totaux = {
        "vendeur": "TOTAL",
        "periode": periode,
        "vendu": sum(l["vendu"] for l in lignes),
        "tickets": sum(l["tickets"] for l in lignes),
        "avance": sum(l["avance"] for l in lignes),
        "manquant": sum(l["manquant"] for l in lignes),
        "total_pris": sum(l["total_pris"] for l in lignes),
        "codes": {
            "disponible": sum(l["codes"]["disponible"] for l in lignes),
            "utilise": sum(l["codes"]["utilise"] for l in lignes),
            "expire": sum(l["codes"]["expire"] for l in lignes),
            "vendu": sum(l["codes"]["vendu"] for l in lignes),
            "total": sum(l["codes"]["total"] for l in lignes),
        },
    }
    return {"periode": periode, "lignes": lignes, "totaux": totaux}


STATUTS_CODE = ("disponible", "utilise", "expire", "vendu")


def generer_lot(db_path, vendeur: str, client_wifi_nom: str, coupure: int,
                quantite: int) -> tuple[bool, str, list[str]]:
    """Genere `quantite` codes uniques pour ce vendeur, ce client et ce forfait.

    Les codes sont `disponible` : ils ne comptent ni dans le vendu ni dans la dette tant
    qu'ils ne sont pas vendus (vendre_code). Le client Wi-Fi du code le distingue des
    codes du meme vendeur pour un autre Wi-Fi.
    """
    nom = normaliser(vendeur)
    wifi = normaliser(client_wifi_nom, 24)
    if quantite <= 0 or quantite > 500:
        return False, "Quantite attendue entre 1 et 500.", []
    conn = connect(db_path)
    try:
        tarif = conn.execute("SELECT duree FROM tarifs WHERE coupure = ?", (coupure,)).fetchone()
        if not tarif:
            return False, f"Coupure inconnue : {coupure}.", []
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ?", (nom,)).fetchone():
            return False, f"Vendeur {nom} introuvable.", []
        if wifi and not conn.execute("SELECT 1 FROM clients_wifi WHERE nom_wifi = ?",
                                     (wifi,)).fetchone():
            definir_client_wifi(db_path, wifi)      # reference minimale, completee plus tard
        lot = f"LOT-{datetime.now().strftime('%y%m%d-%H%M%S')}-{secrets.token_hex(2).upper()}"
        codes: list[str] = []
        with conn:
            for _ in range(quantite):
                for _essai in range(20):
                    code = _code_ticket(coupure)
                    if not conn.execute("SELECT 1 FROM tickets WHERE code = ?", (code,)).fetchone():
                        conn.execute("INSERT INTO tickets (code, vendeur, coupure, duree, cree_le, ts, "
                                     "lot, client_wifi, statut, utilise_le) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'disponible', '')",
                                     (code, nom, coupure, tarif["duree"], _now(),
                                      int(time.time()), lot, wifi))
                        codes.append(code)
                        break
        if len(codes) != quantite:
            return False, f"Seulement {len(codes)} code(s) genere(s) sur {quantite}.", codes
        return True, (f"{quantite} code(s) {coupure}F pour {nom}"
                      f"{' / ' + wifi if wifi else ''} (lot {lot})."), codes
    finally:
        conn.close()


def vendre_code(db_path, code: str) -> tuple[bool, str]:
    """Un code disponible devient vendu : la vente entre dans les compteurs et la dette."""
    code = (code or "").strip().upper()
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT * FROM tickets WHERE code = ?", (code,)).fetchone()
        if not ligne:
            return False, f"Code {code} inconnu."
        if ligne["statut"] != "disponible":
            return False, f"Code {code} deja {ligne['statut']}."
        prix = float(prix_de(db_path, int(ligne["coupure"])))
        with conn:
            conn.execute("UPDATE tickets SET statut = 'utilise', utilise_le = ? WHERE code = ?",
                         (_now(), code))
            solde = conn.execute("SELECT total_pris, total_verse FROM soldes WHERE vendeur = ?",
                                 (ligne["vendeur"],)).fetchone()
            pris = float(solde["total_pris"] or 0) + prix if solde else prix
            verse = float(solde["total_verse"] or 0) if solde else 0.0
            if solde:
                conn.execute("UPDATE soldes SET total_pris = ?, dette_actuelle = ? WHERE vendeur = ?",
                             (pris, pris - verse, ligne["vendeur"]))
            else:
                conn.execute("INSERT INTO soldes (vendeur, total_pris, total_verse, dette_actuelle) "
                             "VALUES (?, ?, 0, ?)", (ligne["vendeur"], prix, prix))
            conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure, ts) "
                         "VALUES (?, ?, ?, ?, ?)",
                         (ligne["vendeur"], f"VENTE_CODE_{ligne['coupure']}F", prix, _now(),
                          int(time.time())))
            conn.execute("UPDATE tickets SET ts = ? WHERE code = ?", (int(time.time()), code))
        return True, f"Code {code} vendu : +{prix:.0f} F pour {ligne['vendeur']}."
    finally:
        conn.close()


def marquer_code(db_path, code: str, statut: str) -> tuple[bool, str]:
    """Change le statut d'un code (expire, disponible). Une vente passe par vendre_code."""
    code = (code or "").strip().upper()
    if statut not in ("disponible", "expire"):
        return False, "Statut attendu : disponible ou expire (vente = vendre_code)."
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT statut FROM tickets WHERE code = ?", (code,)).fetchone()
        if not ligne:
            return False, f"Code {code} inconnu."
        if ligne["statut"] == "utilise":
            return False, f"Code {code} deja vendu : il ne change plus de statut."
        with conn:
            conn.execute("UPDATE tickets SET statut = ? WHERE code = ?", (statut, code))
        return True, f"Code {code} : {statut}."
    finally:
        conn.close()


def solde_codes(db_path, vendeur: str | None = None,
                client_wifi_nom: str | None = None) -> dict:
    """Combien de codes par statut (disponible / utilise / expire / vendu)."""
    requete = "SELECT statut, COUNT(*) AS n FROM tickets"
    conditions, valeurs = [], []
    if vendeur:
        conditions.append("vendeur = ?")
        valeurs.append(normaliser(vendeur))
    if client_wifi_nom:
        conditions.append("client_wifi = ?")
        valeurs.append(normaliser(client_wifi_nom, 24))
    if conditions:
        requete += " WHERE " + " AND ".join(conditions)
    requete += " GROUP BY statut"
    comptes = {statut: 0 for statut in STATUTS_CODE}
    conn = connect(db_path)
    try:
        for ligne in conn.execute(requete, tuple(valeurs)):
            comptes[ligne["statut"]] = int(ligne["n"])
    finally:
        conn.close()
    comptes["total"] = sum(comptes.values())
    return comptes


# ------------------------------------------- compte administrateur par client ----

def definir_compte_admin(db_path, nom_wifi: str, login: str,
                         mot_de_passe: str, par: int = 0) -> tuple[bool, str]:
    """Le mot de passe admin d'un client est defini ici, pas dans son .env.

    Il est hache (PBKDF2 + sel) : la base ne contient jamais le clair. Le bot de
    surveillance peut donc administrer les acces de chaque client sans redemarrer
    les bots clients.
    """
    nom = normaliser(nom_wifi, 24)
    identifiant = (login or "admin").strip()[:40] or "admin"
    if len((mot_de_passe or "")) < 8:
        return False, "Mot de passe trop court : 8 caracteres minimum."
    conn = connect(db_path)
    try:
        import auth
        empreinte = auth.hacher(mot_de_passe)
        with conn:
            conn.execute("INSERT INTO comptes_admin (nom_wifi, login, empreinte, mdp_chiffre, "
                         "maj_le, par) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(nom_wifi) DO UPDATE SET "
                         "login = excluded.login, empreinte = excluded.empreinte, "
                         "mdp_chiffre = excluded.mdp_chiffre, maj_le = excluded.maj_le, "
                         "par = excluded.par",
                         (nom, identifiant, empreinte, chiffrer(mot_de_passe), _now(), int(par)))
        return True, f"Compte administrateur de {nom} defini ({identifiant})."
    finally:
        conn.close()


def mot_de_passe_client(db_path, nom_wifi: str) -> str:
    """Mot de passe en clair du compte client, pour la page d'administration.

    Chiffre en base (jamais hache seul) : l'administrateur doit pouvoir le redonner
    au client qui l'a oublie. Rend '' si la cle de chiffrement a change.
    """
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT mdp_chiffre FROM comptes_admin WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
    finally:
        conn.close()
    return dechiffrer(ligne["mdp_chiffre"] or "") if ligne else ""


def generer_mot_de_passe_client(db_path, nom_wifi: str, par: int = 0,
                               longueur: int = 12) -> tuple[bool, str, str]:
    """Cree (ou remplace) un mot de passe aleatoire lisible et rend le clair."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    mot_de_passe = "".join(secrets.choice(alphabet) for _ in range(max(8, longueur)))
    ok, message = definir_compte_admin(db_path, nom_wifi, "client", mot_de_passe, par)
    return ok, message, mot_de_passe if ok else ""


def comptes_clients(db_path) -> list[dict]:
    """Comptes clients avec leur mot de passe lisible, groupes par zone puis par ville.

    Un client sans compte apparait quand meme (mot de passe vide) : c'est justement
    celui a qui il faut en creer un.
    """
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT c.nom_wifi, COALESCE(c.ville, '') AS ville, COALESCE(c.pays, '') AS pays, "
            "COALESCE(c.civilite, '') AS civilite, COALESCE(c.nom_client, '') AS nom_client, "
            "COALESCE(c.prenom_client, '') AS prenom_client, "
            "COALESCE(c.telephone, '') AS telephone, "
            "a.login, a.maj_le, COALESCE(a.mdp_chiffre, '') AS mdp_chiffre "
            "FROM clients_wifi c LEFT JOIN comptes_admin a ON a.nom_wifi = c.nom_wifi "
            "ORDER BY c.pays, c.ville, c.nom_client")]
    finally:
        conn.close()
    for ligne in lignes:
        ligne["mot_de_passe"] = dechiffrer(ligne.pop("mdp_chiffre") or "")
        ligne["a_un_compte"] = bool(ligne.get("login"))
        ligne["zone"] = (ligne["ville"] or "ZONE NON RENSEIGNEE").upper()
    return lignes


def compte_admin(db_path, nom_wifi: str) -> dict | None:
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT nom_wifi, login, maj_le, par FROM comptes_admin "
                             "WHERE nom_wifi = ?", (normaliser(nom_wifi, 24),)).fetchone()
        return dict(ligne) if ligne else None
    finally:
        conn.close()


def effacer_compte_admin(db_path, nom_wifi: str) -> bool:
    """Retire le compte de la base client : l'acces repasse au .env, ou se ferme."""
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM comptes_admin WHERE nom_wifi = ?",
                               (normaliser(nom_wifi, 24),))
        return cur.rowcount > 0
    finally:
        conn.close()


def verifier_compte_admin(db_path, nom_wifi: str, login: str, mot_de_passe: str) -> bool:
    """Vrai si le couple login/mot de passe correspond au compte du client."""
    import auth
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT login, empreinte FROM comptes_admin WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
    finally:
        conn.close()
    if not ligne:
        return False
    if (login or "").strip() != ligne["login"]:
        return False
    return auth.verifier(mot_de_passe or "", ligne["empreinte"])


def verifier_mot_de_passe_admin(db_path, prefere_wifi: str, mot_de_passe: str) -> bool:
    """Vrai si le mot de passe correspond au compte du client (le login est celui de la base).

    Cote bots, l'utilisateur ne tape que le mot de passe : le nom de compte enregistre
    sert de reference, pas de saisie.
    """
    cle = cle_compte_admin(db_path, prefere_wifi)
    fiche = compte_admin(db_path, cle)
    if not fiche:
        return False
    return verifier_compte_admin(db_path, cle, fiche["login"], mot_de_passe)


def totaux_fenetre(db_path, jours: int, vendeurs: list[str] | None = None) -> dict:
    """Vendu, avance et manquant sur une fenetre glissante de `jours` jours.

    `manquant` est l'ecart sur la MEME fenetre : max(0, vendu - avance). C'est la regle
    affichee sur la page service (2 jours, 5 jours, 7 jours, 30 jours / 1 mois).
    `vendeurs` limite le calcul aux fiches d'un service.
    """
    depuis = int(time.time()) - max(1, int(jours)) * 86400
    noms = [normaliser(v) for v in (vendeurs or []) if v]
    filtre_t = ""
    if noms:
        filtre_t = " AND t.vendeur IN (" + ", ".join("?" * len(noms)) + ")"
    filtre_h = filtre_t.replace("t.vendeur", "vendeur")
    conn = connect(db_path)
    try:
        vendu, tickets = conn.execute(
            "SELECT COALESCE(SUM(t.coupure), 0), COUNT(*) FROM tickets t "  # nosec B608
            "WHERE t.ts >= ? AND " + EST_VENTE + filtre_t, (depuis, *noms)).fetchone()
        avance = conn.execute(
            "SELECT COALESCE(SUM(montant), 0) FROM historique "  # nosec B608
            "WHERE type_action = 'VERSER' AND ts >= ?" + filtre_h, (depuis, *noms)).fetchone()[0]
    finally:
        conn.close()
    vendu, avance = float(vendu), float(avance)
    return {"jours": int(jours), "vendu": vendu, "tickets": int(tickets),
            "avance": avance, "manquant": max(0.0, vendu - avance)}


def totaux_service(db_path, service: dict, fenetres: tuple[int, ...] = (2, 5, 7, 30)) -> dict:
    """Les fenetres utiles d'un service, calculees sur ses seuls vendeurs."""
    noms = [v["nom"] for v in service.get("vendeurs") or []]
    return {jours: totaux_fenetre(db_path, jours, noms) for jours in fenetres}


# ------------------------------------------------ rapports clients / zones ---
# Ces fonctions ne stockent rien : elles relisent les fiches, les tickets et les
# versements au moment du rendu. Un nouveau client ou un nouveau vendeur apparait
# donc sans migration ni table supplementaire.
def vendeurs_par_zone(db_path) -> list[dict]:
    """Vendeurs actifs groupes par zone, puis par nom de Wi-Fi.

    L'ordre est celui de l'affichage : zone alphabetique, Wi-Fi alphabetique,
    vendeurs dans l'ordre de leur fiche (numero puis nom).
    """
    groupes: dict[str, dict[str, list[dict]]] = {}
    for fiche in fiches_tous(db_path):
        zone = (fiche.get("zone") or "").strip() or "NON RENSEIGNEE"
        wifi = (fiche.get("wifi") or "").strip() or "SANS WIFI"
        groupes.setdefault(zone, {}).setdefault(wifi, []).append(fiche)
    return [{"zone": zone,
             "wifis": [{"wifi": wifi, "vendeurs": vendeurs}
                       for wifi, vendeurs in sorted(par_wifi.items())]}
            for zone, par_wifi in sorted(groupes.items())]


def etat_reseau(agents: list[dict] | None, hote: str = "",
                verrou: dict | None = None) -> dict:
    """Etat du routeur lu sur le battement de l'agent MikroTik.

    Aucune connexion RouterOS ici : le portail ne doit pas bloquer sa requete HTTP
    sur un routeur muet. Le bot de surveillance teste le routeur et publie son
    battement ; cette fonction ne fait que lire le dernier etat connu. Un seul
    routeur est configure aujourd'hui (MIKROTIK_HOST), donc l'etat est le meme
    pour tous les services : c'est dit explicitement, jamais invente par zone.

    Un routeur configure mais dont le verrou est ferme s'affiche VERROUILLE : la
    plateforme n'a pas le droit de s'y connecter sans la cle, ce n'est pas une panne.
    """
    hote = (hote or "").strip()
    if not hote:
        return {"hote": "", "configure": False, "etat": "NON CONFIGURE",
                "joignable": False, "age_s": None,
                "detail": "MIKROTIK_HOST vide : aucun routeur a interroger."}
    if verrou and verrou.get("verrouille"):
        return {"hote": hote, "configure": True, "etat": "VERROUILLE",
                "joignable": False, "age_s": None,
                "detail": "Verrou ferme : presente la cle du routeur (/cle) pour autoriser "
                          "la connexion."}
    agent = next((a for a in (agents or [])
                  if a.get("agent_id") == "mikrotik"
                  or "mikrotik" in (a.get("nom") or "").lower()), None)
    if not agent:
        return {"hote": hote, "configure": True, "etat": "INCONNU",
                "joignable": False, "age_s": None,
                "detail": "Agent MikroTik muet : aucun battement recu."}
    sante = agent.get("sante") or agent.get("etat") or ""
    if sante == "actif":
        etat, joignable = "ACTIF", True
    elif sante == "demarrage":
        etat, joignable = "INCONNU", False
    else:
        etat, joignable = "HORS-LIGNE", False
    return {"hote": hote, "configure": True, "etat": etat, "joignable": joignable,
            "age_s": agent.get("age_s"),
            "detail": (agent.get("detail") or "").strip() or "dernier battement connu"}


def rapport_clients(db_path, etat: dict | None = None, jours: int = 30) -> dict:
    """Une ligne par client (Wi-Fi + zone) : vendeurs, vendu, avance, manquant.

    `manquant` suit la regle du projet : max(0, vendu - avance) SUR LA MEME
    fenetre, service par service. Le total est la somme des lignes, pour rester
    coherent avec ce que montre chaque ligne meme si un service a trop verse.
    Un service declare sans vendeur affiche 0 partout : ne jamais appeler
    totaux_fenetre avec une liste vide, il rendrait les totaux globaux.
    """
    etiquette = (etat or {}).get("etat") or "INCONNU"
    lignes = []
    for service in services(db_path):
        noms = [v["nom"] for v in service.get("vendeurs") or []]
        if noms:
            totaux = totaux_fenetre(db_path, jours, noms)
        else:
            totaux = {"vendu": 0.0, "avance": 0.0, "manquant": 0.0}
        lignes.append({"zone": service.get("zone") or "NON RENSEIGNEE",
                       "wifi": service.get("wifi") or "SANS WIFI",
                       "mikrotik": etiquette,
                       "vendeurs": len(noms),
                       "vendu": totaux["vendu"],
                       "avance": totaux["avance"],
                       "manquant": totaux["manquant"]})
    lignes.sort(key=lambda l: (l["zone"], l["wifi"]))
    totaux = {"vendeurs": sum(l["vendeurs"] for l in lignes),
              "vendu": sum(l["vendu"] for l in lignes),
              "avance": sum(l["avance"] for l in lignes),
              "manquant": sum(l["manquant"] for l in lignes)}
    return {"jours": int(jours), "lignes": lignes, "totaux": totaux}


def _ventes_periodes_noms(db_path, noms: list[str], bornes: dict[str, int]) -> dict:
    """Tickets vendus et montants des seuls vendeurs demandes, par periode."""
    if not noms:
        return {periode: {"tickets": 0, "montant": 0.0} for periode in bornes}
    marques = ", ".join("?" * len(noms))
    conn = connect(db_path)
    try:
        resultat = {}
        for periode, depuis in bornes.items():
            nb, montant = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(t.coupure), 0) FROM tickets t "  # nosec B608
                f"WHERE t.vendeur IN ({marques}) AND t.ts >= ? AND " + EST_VENTE,
                (*noms, depuis)).fetchone()
            resultat[periode] = {"tickets": int(nb), "montant": float(montant)}
        return resultat
    finally:
        conn.close()


def ventes_par_zone(db_path) -> dict:
    """Tickets et montants par client, pour jour / 7 jours / 30 jours.

    Memes bornes que ventes_periodes : jour = depuis minuit, semaine = 7 jours
    glissants, mois = 30 jours glissants. Les codes `disponible` (stock) ne
    comptent pas : EST_VENTE limite aux statuts utilise / vendu.
    """
    bornes = bornes_periodes()
    lignes = []
    for service in services(db_path):
        noms = [v["nom"] for v in service.get("vendeurs") or []]
        ligne = {"zone": service.get("zone") or "NON RENSEIGNEE",
                 "wifi": service.get("wifi") or "SANS WIFI",
                 "vendeurs": len(noms)}
        ligne.update(_ventes_periodes_noms(db_path, noms, bornes))
        lignes.append(ligne)
    lignes.sort(key=lambda l: (l["zone"], l["wifi"]))
    totaux = {periode: {"tickets": sum(l[periode]["tickets"] for l in lignes),
                        "montant": sum(l[periode]["montant"] for l in lignes)}
              for periode in bornes}
    totaux["vendeurs"] = sum(l["vendeurs"] for l in lignes)
    return {"periodes": list(bornes), "lignes": lignes, "totaux": totaux}


def encaissements_par_zone(db_path, jours: int = 30) -> dict:
    """Avance et manquant par client sur une fenetre, sans les volumes de tickets."""
    rapport = rapport_clients(db_path, {}, jours)
    return {"jours": int(jours),
            "lignes": [{"zone": l["zone"], "wifi": l["wifi"],
                        "avance": l["avance"], "manquant": l["manquant"]}
                       for l in rapport["lignes"]],
            "totaux": {"avance": rapport["totaux"]["avance"],
                       "manquant": rapport["totaux"]["manquant"]}}


def cle_compte_admin(db_path, prefere: str = "") -> str:
    """Cle du compte a utiliser : le nom demande s'il existe, sinon l'unique compte en base."""
    nom = normaliser(prefere, 24)
    conn = connect(db_path)
    try:
        noms = [r["nom_wifi"] for r in conn.execute("SELECT nom_wifi FROM comptes_admin")]
    finally:
        conn.close()
    if nom in noms:
        return nom
    if len(noms) == 1:
        return noms[0]
    return nom


def verser(db_path, vendeur: str, montant: float) -> tuple[bool, str]:
    vendeur = vendeur.strip().upper()
    if montant <= 0:
        return False, "Le montant doit etre positif."
    conn = connect(db_path)
    s = conn.execute("SELECT total_pris, total_verse FROM soldes WHERE vendeur = ?", (vendeur,)).fetchone()
    if s is None:
        conn.close()
        return False, f"Aucun compte pour {vendeur}."
    tp, tv = s["total_pris"] or 0, (s["total_verse"] or 0) + montant
    dette = tp - tv
    with conn:
        conn.execute("UPDATE soldes SET total_verse = ?, dette_actuelle = ? WHERE vendeur = ?", (tv, dette, vendeur))
        conn.execute("INSERT INTO historique (vendeur, type_action, montant, date_heure, ts) "
                     "VALUES (?, 'VERSER', ?, ?, ?)",
                     (vendeur, montant, _now(), int(time.time())))
    conn.close()
    if dette > 0:
        etat = f"reste a verser {dette:.0f} F"
    elif dette == 0:
        etat = "solde a jour"
    else:
        etat = f"trop-percu {abs(dette):.0f} F"
    return True, f"Versement {montant:.0f} F de {vendeur} : total verse {tv:.0f}/{tp:.0f} F, {etat}."


def bilan_global(db_path) -> list[dict]:
    conn = connect(db_path)
    rows = conn.execute("SELECT vendeur, total_pris, total_verse, dette_actuelle FROM soldes ORDER BY vendeur").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def historique(db_path, limite: int = 12) -> list[dict]:
    conn = connect(db_path)
    rows = conn.execute("SELECT vendeur, type_action, montant, date_heure FROM historique "
                        "ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def lier_client(db_path, chat_id: int, vendeur: str) -> tuple[bool, str]:
    """Rattache un chat Telegram a un vendeur : ce client ne verra que son espace."""
    vendeur = normaliser(vendeur)
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM vendeurs WHERE nom = ? AND actif = 1", (vendeur,)).fetchone():
            return False, f"Vendeur {vendeur} introuvable."
        with conn:
            conn.execute("INSERT INTO acces_client (chat_id, vendeur, ajoute_le) VALUES (?, ?, ?) "
                         "ON CONFLICT(chat_id) DO UPDATE SET vendeur = excluded.vendeur", (chat_id, vendeur, _now()))
        return True, f"Chat {chat_id} rattache a {vendeur}."
    finally:
        conn.close()


def vendeur_du_chat(db_path, chat_id: int) -> str | None:
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT vendeur FROM acces_client WHERE chat_id = ?", (chat_id,)).fetchone()
        return ligne["vendeur"] if ligne else None
    finally:
        conn.close()


def delier_client(db_path, chat_id: int) -> None:
    conn = connect(db_path)
    with conn:
        conn.execute("DELETE FROM acces_client WHERE chat_id = ?", (chat_id,))
    conn.close()


def bornes_periodes() -> dict[str, int]:
    """Depuis quand compter : minuit, 7 jours, 30 jours."""
    maintenant = datetime.now()
    minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    return {"jour": int(minuit.timestamp()),
            "semaine": int((maintenant - timedelta(days=7)).timestamp()),
            "mois": int((maintenant - timedelta(days=30)).timestamp())}


def ventes_periodes(db_path, vendeur: str) -> dict[str, dict]:
    """Tickets VENDUS et montant correspondant, par periode (le stock genere ne compte pas)."""
    vendeur = normaliser(vendeur)
    conn = connect(db_path)
    try:
        resultat = {}
        for nom, depuis in bornes_periodes().items():
            nb, montant = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(t.coupure), 0) FROM tickets t "  # nosec B608
                "WHERE t.vendeur = ? AND t.ts >= ? AND " + EST_VENTE,
                (vendeur, depuis)).fetchone()
            resultat[nom] = {"tickets": int(nb), "montant": float(montant)}
        return resultat
    finally:
        conn.close()


def pertes_periodes(db_path, vendeur: str) -> dict[str, float]:
    """Non encaisse de la periode = tickets emis - versements enregistres (jamais negatif)."""
    ventes = ventes_periodes(db_path, vendeur)
    conn = connect(db_path)
    try:
        resultat = {}
        for nom, depuis in bornes_periodes().items():
            verse = conn.execute("SELECT COALESCE(SUM(montant), 0) FROM historique "
                                 "WHERE vendeur = ? AND type_action = 'VERSER' AND ts >= ?",
                                 (normaliser(vendeur), depuis)).fetchone()[0]
            resultat[nom] = max(0.0, ventes[nom]["montant"] - float(verse))
        return resultat
    finally:
        conn.close()


# ------------------------------------------- comptes des clients (plateforme) ---
# Le client d'une zone ouvre SA plateforme avec un mot de passe qu'il choisit. Deux
# enregistrements par compte : une empreinte PBKDF2 pour VERIFIER, et le mot de passe
# chiffre (reversible) pour que l'administrateur puisse le relire en cas d'oubli.
# Consequence assumee : quiconque detient la base ET la cle de chiffrement peut lire
# ces mots de passe. C'est le prix du "je peux le restaurer s'il l'oublie".
def definir_mot_de_passe_client(db_path, nom_wifi: str, mot_de_passe: str,
                                par: str = "") -> tuple[bool, str]:
    import auth
    nom = normaliser(nom_wifi, 24)
    if not nom:
        return False, "Client inconnu."
    mdp = (mot_de_passe or "").strip()
    if len(mdp) < 8:
        return False, "Mot de passe trop court (8 caractères minimum)."
    # une etiquette neuve a chaque mot de passe : toute session deja ouverte pour ce
    # client devient invalide (cookie signe mais etiquette perimee).
    etiquette = secrets.token_hex(8)
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO comptes_client (nom_wifi, empreinte, mdp_chiffre, maj_le, "
                         "par, session_tag) VALUES (?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(nom_wifi) DO UPDATE SET "
                         "empreinte = excluded.empreinte, mdp_chiffre = excluded.mdp_chiffre, "
                         "maj_le = excluded.maj_le, par = excluded.par, "
                         "session_tag = excluded.session_tag",
                         (nom, auth.hacher(mdp), chiffrer(mdp), _now(), (par or "")[:40],
                          etiquette))
    finally:
        conn.close()
    return True, f"Mot de passe du client {nom} enregistré."


def tag_session_client(db_path, nom_wifi: str) -> str:
    """Etiquette de session courante du compte client ('' si aucun compte).

    Le cookie client porte cette valeur. Toute ecriture de mot de passe en tire une
    nouvelle : comparer les deux suffit a couper une session ouverte, sans stocker de
    session cote serveur.
    """
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT session_tag FROM comptes_client WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
        return (ligne["session_tag"] or "") if ligne else ""
    finally:
        conn.close()


def verifier_mot_de_passe_client(db_path, nom_wifi: str, mot_de_passe: str) -> bool:
    import auth
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT empreinte FROM comptes_client WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
    finally:
        conn.close()
    return bool(ligne and auth.verifier((mot_de_passe or ""), ligne["empreinte"]))


MAX_ECHECS_COMPTE = 5
BLOCAGE_COMPTE = 900          # 15 minutes


def blocage_compte_client(db_path, nom_wifi: str) -> int:
    """Secondes de blocage restantes pour CE compte (0 = pas bloqué).

    Le limiteur par IP ne protège pas un compte attaqué depuis plusieurs adresses :
    ce compteur est par compte, persistant, et ne dépend d'aucun cookie.
    """
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT bloque_jusqua FROM tentatives_client WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
    finally:
        conn.close()
    return max(0, int(ligne["bloque_jusqua"] or 0) - int(time.time())) if ligne else 0


def echec_connexion_client(db_path, nom_wifi: str) -> tuple[int, int]:
    """Enregistre un échec de connexion client : (essais restants, secondes de blocage).

    Cinq échecs dans la fenêtre bloquent le compte 15 minutes. Passé ce délai, le
    compteur repart de zéro au premier échec suivant.
    """
    nom = normaliser(nom_wifi, 24)
    maintenant = int(time.time())
    conn = connect(db_path)
    try:
        with conn:
            ligne = conn.execute("SELECT echecs, maj_ts, bloque_jusqua FROM tentatives_client "
                                 "WHERE nom_wifi = ?", (nom,)).fetchone()
            if ligne and int(ligne["bloque_jusqua"] or 0) > maintenant:
                return 0, int(ligne["bloque_jusqua"]) - maintenant
            echecs = int(ligne["echecs"] or 0) if ligne else 0
            if ligne and maintenant - int(ligne["maj_ts"] or 0) > BLOCAGE_COMPTE:
                echecs = 0                       # échecs trop anciens : fenêtre expirée
            echecs += 1
            blocage = BLOCAGE_COMPTE if echecs >= MAX_ECHECS_COMPTE else 0
            conn.execute(
                "INSERT INTO tentatives_client (nom_wifi, echecs, maj_ts, bloque_jusqua) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(nom_wifi) DO UPDATE SET "
                "echecs = excluded.echecs, maj_ts = excluded.maj_ts, "
                "bloque_jusqua = excluded.bloque_jusqua",
                (nom, echecs, maintenant, maintenant + blocage))
            if blocage:
                return 0, blocage
            return max(0, MAX_ECHECS_COMPTE - echecs), 0
    finally:
        conn.close()


def reussite_connexion_client(db_path, nom_wifi: str) -> None:
    """Connexion réussie : le compteur du compte repart de zéro."""
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM tentatives_client WHERE nom_wifi = ?",
                         (normaliser(nom_wifi, 24),))
    finally:
        conn.close()


def mot_de_passe_wifi(db_path, nom_wifi: str) -> str:
    """Mot de passe hotspot deja enregistre pour ce Wi-Fi (tablette de ses vendeurs).

    Sert au premier choix propose au client : garder le mot de passe qu'il utilise deja
    sur son Wi-Fi au lieu d'en inventer un. Rend '' si aucun vendeur du Wi-Fi n'en a.
    """
    nom = normaliser(nom_wifi, 24)
    for fiche in fiches_tous(db_path):
        if (fiche.get("wifi") or "") == nom and fiche.get("mot_de_passe"):
            return fiche["mot_de_passe"]
    return ""


def definir_routeur_client(db_path, nom_wifi: str, hote: str = "", utilisateur: str = "",
                           mot_de_passe: str = "") -> tuple[bool, str]:
    """Enregistre le routeur DU client : hote, compte API et mot de passe (chiffre).

    Un mot de passe vide laisse celui deja enregistre : on peut corriger l'hote ou le
    compte sans connaitre le mot de passe.
    """
    nom = normaliser(nom_wifi, 24)
    if not nom:
        return False, "Client inconnu."
    mdp = (mot_de_passe or "").strip()
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute(
                "UPDATE clients_wifi SET mikrotik_hote = ?, mikrotik_utilisateur = ?, "
                "mikrotik_mdp = CASE WHEN ? = '' THEN mikrotik_mdp ELSE ? END "
                "WHERE nom_wifi = ?",
                (normaliser_hote(hote), normaliser(utilisateur, 24), mdp, chiffrer(mdp), nom))
            touche = cur.rowcount > 0
    finally:
        conn.close()
    if not touche:
        return False, "Client inconnu."
    return True, f"Routeur du client {nom} enregistre."


def supprimer_routeur_client(db_path, nom_wifi: str) -> bool:
    """Efface le routeur du client (hote, compte et mot de passe)."""
    nom = normaliser(nom_wifi, 24)
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE clients_wifi SET mikrotik_hote = '', "
                               "mikrotik_utilisateur = '', mikrotik_mdp = '' WHERE nom_wifi = ?",
                               (nom,))
        return cur.rowcount > 0
    finally:
        conn.close()


def routeur_client(db_path, nom_wifi: str) -> dict:
    """Routeur enregistre pour ce client (mot de passe en clair), ou des champs vides."""
    fiche = client_wifi(db_path, nom_wifi) or {}
    hote = (fiche.get("mikrotik_hote") or "").strip()
    return {"hote": hote,
            "utilisateur": (fiche.get("mikrotik_utilisateur") or "").strip(),
            "mot_de_passe": dechiffrer(fiche.get("mikrotik_mdp") or ""),
            "configure": bool(hote)}


def mot_de_passe_mikrotik(db_path, nom_wifi: str) -> str:
    """Mot de passe du routeur du client : le premier des deux choix a la creation."""
    return routeur_client(db_path, nom_wifi)["mot_de_passe"]


def clients_routeurs(db_path, zone: str = "") -> list[dict]:
    """Tous les clients avec leur routeur et son mot de passe (page d'administration)."""
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT nom_wifi, COALESCE(ville, '') AS ville, COALESCE(pays, '') AS pays, "
            "COALESCE(nom_client, '') AS nom_client, COALESCE(prenom_client, '') AS prenom_client, "
            "COALESCE(mikrotik_hote, '') AS hote, "
            "COALESCE(mikrotik_utilisateur, '') AS utilisateur, "
            "COALESCE(mikrotik_mdp, '') AS mdp_chiffre "
            "FROM clients_wifi ORDER BY ville, nom_client, nom_wifi")]
    finally:
        conn.close()
    for ligne in lignes:
        ligne["mot_de_passe"] = dechiffrer(ligne.pop("mdp_chiffre") or "")
        ligne["configure"] = bool(ligne["hote"].strip())
    if zone:
        cle = slugifier(zone, 40)
        lignes = [l for l in lignes
                  if cle in slugifier(l["ville"], 40) or cle in slugifier(l["nom_client"], 40)]
    return lignes


def a_un_mot_de_passe_client(db_path, nom_wifi: str) -> bool:
    conn = connect(db_path)
    try:
        return conn.execute("SELECT 1 FROM comptes_client WHERE nom_wifi = ?",
                            (normaliser(nom_wifi, 24),)).fetchone() is not None
    finally:
        conn.close()


def mot_de_passe_client(db_path, nom_wifi: str) -> str:
    """Mot de passe en clair, POUR L'ADMINISTRATEUR uniquement (jamais une page client)."""
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT mdp_chiffre FROM comptes_client WHERE nom_wifi = ?",
                             (normaliser(nom_wifi, 24),)).fetchone()
    finally:
        conn.close()
    return dechiffrer(ligne["mdp_chiffre"] or "") if ligne else ""


def supprimer_mot_de_passe_client(db_path, nom_wifi: str) -> bool:
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM comptes_client WHERE nom_wifi = ?",
                               (normaliser(nom_wifi, 24),))
        return cur.rowcount > 0
    finally:
        conn.close()


# ------------------------------- reinitialisation du mot de passe client ---
# Trois etapes, aucune ne donne de privilege au navigateur du client :
#   1. le client DEMANDE (une ligne `en_attente`, limitee en frequence) ;
#   2. l'operateur APPROUVE depuis /comptes : un jeton aleatoire est affiche UNE fois,
#      seule son empreinte SHA-256 est stockee, validite 15 minutes ;
#   3. le client ouvre le lien et choisit son nouveau mot de passe ; le jeton est
#      consomme atomiquement (UPDATE conditionnel) : un lien ne sert qu'une fois.
# Une demande en attente ne touche a aucun mot de passe : sans approbation, elle ne
# permet rien. C'est ce qui evite un bouton public qui reprendrait les comptes.
DUREE_JETON_REINIT = 900          # 15 minutes
MAX_DEMANDES_HEURE = 3            # par Wi-Fi
MAX_DEMANDES_IP_HEURE = 5         # par adresse IP


def _empreinte_jeton(jeton: str) -> str:
    """Empreinte stockee du jeton : la base ne contient jamais le lien lui-meme."""
    return hashlib.sha256((jeton or "").encode("utf-8")).hexdigest()


def creer_demande_reinit(db_path, nom_wifi: str, ip: str = "") -> tuple[bool, str, int | None]:
    """Cree une demande de reinitialisation (ou rend celle deja en attente).

    Ne modifie jamais le mot de passe. Limite par Wi-Fi et par IP : un script ne peut
    ni inonder la file de l'operateur ni marteler un compte.
    """
    nom = normaliser(nom_wifi, 24)
    if not nom or not client_wifi(db_path, nom):
        return False, "Client inconnu.", None
    maintenant = int(time.time())
    conn = connect(db_path)
    try:
        with conn:
            attente = conn.execute(
                "SELECT id FROM demandes_reinit WHERE nom_wifi = ? AND statut = 'en_attente' "
                "ORDER BY id DESC LIMIT 1", (nom,)).fetchone()
            if attente:
                return True, "Une demande est déjà en attente pour ce service.", attente["id"]
            recentes = conn.execute(
                "SELECT COUNT(*) FROM demandes_reinit WHERE nom_wifi = ? AND demande_ts > ?",
                (nom, maintenant - 3600)).fetchone()[0]
            if recentes >= MAX_DEMANDES_HEURE:
                return False, ("Trop de demandes pour ce service : réessayez dans une heure."), None
            if ip:
                par_ip = conn.execute(
                    "SELECT COUNT(*) FROM demandes_reinit WHERE ip = ? AND demande_ts > ?",
                    (ip, maintenant - 3600)).fetchone()[0]
                if par_ip >= MAX_DEMANDES_IP_HEURE:
                    return False, ("Trop de demandes depuis cette adresse : réessayez dans "
                                   "une heure."), None
            cur = conn.execute(
                "INSERT INTO demandes_reinit (nom_wifi, demande_le, demande_ts, ip, statut) "
                "VALUES (?, ?, ?, ?, 'en_attente')",
                (nom, _now(), maintenant, (ip or "")[:45]))
            return True, "Demande transmise à l'administrateur.", cur.lastrowid
    finally:
        conn.close()


def demandes_reinit(db_path, statut: str = "en_attente", limite: int = 50) -> list[dict]:
    """Demandes de reinitialisation, avec l'identite lisible du client."""
    conn = connect(db_path)
    try:
        return [dict(l) for l in conn.execute(
            "SELECT d.*, COALESCE(c.nom_client, '') AS nom_client, "
            "COALESCE(c.prenom_client, '') AS prenom_client, "
            "COALESCE(c.civilite, '') AS civilite, COALESCE(c.ville, '') AS ville "
            "FROM demandes_reinit d LEFT JOIN clients_wifi c ON c.nom_wifi = d.nom_wifi "
            "WHERE d.statut = ? ORDER BY d.id DESC LIMIT ?",
            (statut, max(1, int(limite))))]
    finally:
        conn.close()


def approuver_demande_reinit(db_path, identifiant: int, par: str = "admin",
                             ttl: int = DUREE_JETON_REINIT) -> tuple[bool, str, dict | None]:
    """Approuve une demande et rend le jeton EN CLAIR une seule fois (jamais en base).

    Un seul lien vivant par client : les jetons non utilises d'une approbation
    precedente sont annules, pour qu'un ancien lien ne reste pas valable.
    """
    jeton = secrets.token_urlsafe(32)
    expire = int(time.time()) + max(60, int(ttl))
    conn = connect(db_path)
    try:
        with conn:
            ligne = conn.execute("SELECT nom_wifi, statut FROM demandes_reinit WHERE id = ?",
                                 (int(identifiant),)).fetchone()
            if not ligne:
                return False, "Demande introuvable.", None
            nom = ligne["nom_wifi"]
            if ligne["statut"] != "en_attente":
                return False, "Cette demande a déjà été traitée.", None
            conn.execute("UPDATE demandes_reinit SET statut = 'annulee' WHERE nom_wifi = ? "
                         "AND statut = 'approuvee' AND expire_ts > ?",
                         (nom, int(time.time())))
            conn.execute("UPDATE demandes_reinit SET statut = 'approuvee', jeton_hash = ?, "
                         "expire_ts = ?, traite_le = ?, traite_par = ? WHERE id = ?",
                         (_empreinte_jeton(jeton), expire, _now(), (par or "admin")[:40],
                          int(identifiant)))
    finally:
        conn.close()
    return True, "Lien de réinitialisation créé.", {
        "jeton": jeton, "expire_ts": expire, "nom_wifi": nom}


def reinitialiser_sous_approbation(db_path, identifiant: int, client: str, ip: str = "",
                                   par: str = "", ttl: int = DUREE_JETON_REINIT,
                                   limite_ip: bool = True
                                   ) -> tuple[bool, str, dict | None]:
    """Cree un lien de reinitialisation UNIQUEMENT sur une approbation humaine validee.

    L'approbation `REINITIALISER_CLIENT` doit exister, viser CE client, etre `valide` et
    ne pas avoir deja servi. La consommation (`applique_le`) et la creation du jeton sont
    dans la MEME transaction : une approbation ne produit qu'un lien, et un identifiant
    rejoue ne peut pas en fabriquer un second. Aucune autre route ne cree de lien sans un
    clic humain (le portail le fait depuis /comptes, le bot depuis ✅).
    `limite_ip=False` pour l'agent du bot : il est deja borne par son jeton et par
    l'approbation, et toutes ses demandes viennent de la boucle locale (127.0.0.1), ou
    elles se bloqueraient elles-memes au bout de cinq.
    """
    nom = normaliser(client, 24)
    if not nom or not client_wifi(db_path, nom):
        return False, "Client inconnu.", None
    maintenant = int(time.time())
    jeton = secrets.token_urlsafe(32)
    expire = maintenant + max(60, int(ttl))
    conn = connect(db_path)
    try:
        with conn:
            ligne = conn.execute("SELECT * FROM approbations WHERE id = ?",
                                 (int(identifiant),)).fetchone()
            if not ligne:
                return False, "Approbation introuvable.", None
            if ligne["action"] != "REINITIALISER_CLIENT":
                return False, "Cette approbation n'autorise pas une réinitialisation.", None
            if (ligne["cible"] or "") != nom:
                return False, "Approbation émise pour un autre client.", None
            if ligne["statut"] != "valide":
                return False, f"Approbation non validée ({ligne['statut']}).", None
            if (ligne["applique_le"] or "").strip():
                return False, "Approbation déjà utilisée.", None
            recentes = conn.execute(
                "SELECT COUNT(*) FROM demandes_reinit WHERE nom_wifi = ? AND demande_ts > ?",
                (nom, maintenant - 3600)).fetchone()[0]
            if recentes >= MAX_DEMANDES_HEURE:
                return False, "Trop de demandes pour ce service : réessayez dans une heure.", None
            if ip and limite_ip:
                par_ip = conn.execute(
                    "SELECT COUNT(*) FROM demandes_reinit WHERE ip = ? AND demande_ts > ?",
                    (ip, maintenant - 3600)).fetchone()[0]
                if par_ip >= MAX_DEMANDES_IP_HEURE:
                    return False, ("Trop de demandes depuis cette adresse : réessayez dans "
                                   "une heure."), None
            cur = conn.execute("UPDATE approbations SET applique_le = ? WHERE id = ? "
                               "AND statut = 'valide' AND COALESCE(applique_le, '') = ''",
                               (_now(), int(identifiant)))
            if cur.rowcount != 1:
                return False, "Approbation déjà utilisée.", None
            conn.execute("UPDATE demandes_reinit SET statut = 'annulee' WHERE nom_wifi = ? "
                         "AND statut = 'approuvee' AND expire_ts > ?", (nom, maintenant))
            cur = conn.execute(
                "INSERT INTO demandes_reinit (nom_wifi, demande_le, demande_ts, ip, statut, "
                "jeton_hash, expire_ts, traite_le, traite_par) "
                "VALUES (?, ?, ?, ?, 'approuvee', ?, ?, ?, ?)",
                (nom, _now(), maintenant, (ip or "")[:45], _empreinte_jeton(jeton), expire,
                 _now(), f"approbation:{int(identifiant)} {par}"[:40]))
            demande = cur.lastrowid
    finally:
        conn.close()
    return True, "Lien créé après validation humaine.", {
        "jeton": jeton, "expire_ts": expire, "nom_wifi": nom,
        "demande": demande, "approbation": int(identifiant)}


def refuser_demande_reinit(db_path, identifiant: int, par: str = "admin") -> bool:
    """Refuse une demande en attente : aucune suite, le client devra en refaire une."""
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE demandes_reinit SET statut = 'refusee', traite_le = ?, "
                               "traite_par = ? WHERE id = ? AND statut = 'en_attente'",
                               (_now(), (par or "admin")[:40], int(identifiant)))
        return cur.rowcount > 0
    finally:
        conn.close()


def jeton_reinit_valide(db_path, jeton: str) -> dict | None:
    """Jeton encore valable (sans le consommer) : nom du Wi-Fi et echeance.

    Sert a afficher le formulaire. Ne rend jamais un jeton expire, deja consomme, annule
    ou refuse — les trois cas sont indiscernables pour le client.
    """
    if not jeton:
        return None
    conn = connect(db_path)
    try:
        ligne = conn.execute(
            "SELECT nom_wifi, expire_ts FROM demandes_reinit WHERE jeton_hash = ? "
            "AND statut = 'approuvee' AND expire_ts > ?",
            (_empreinte_jeton(jeton), int(time.time()))).fetchone()
        return {"nom_wifi": ligne["nom_wifi"], "expire_ts": ligne["expire_ts"]} if ligne else None
    finally:
        conn.close()


def consommer_jeton_reinit(db_path, jeton: str) -> str | None:
    """Consomme le jeton atomiquement et rend le Wi-Fi concerne (None si deja servi).

    Deux clics simultanes sur le meme lien : un seul UPDATE conditionnel passe, donc un
    seul des deux peut changer le mot de passe. Le statut `utilisee` est ecrit AVANT la
    modification du mot de passe : un jeton ne peut jamais servir deux fois.
    """
    if not jeton:
        return None
    conn = connect(db_path)
    try:
        with conn:
            ligne = conn.execute(
                "SELECT id, nom_wifi FROM demandes_reinit WHERE jeton_hash = ? "
                "AND statut = 'approuvee' AND expire_ts > ?",
                (_empreinte_jeton(jeton), int(time.time()))).fetchone()
            if not ligne:
                return None
            cur = conn.execute("UPDATE demandes_reinit SET statut = 'utilisee', traite_le = ? "
                               "WHERE id = ? AND statut = 'approuvee'",
                               (_now(), ligne["id"]))
            if cur.rowcount != 1:
                return None
            return ligne["nom_wifi"]
    finally:
        conn.close()


def comptes_clients(db_path, zone: str = "") -> list[dict]:
    """Tous les clients avec leur mot de passe lisible, groupes par ville a l'affichage."""
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT c.nom_wifi, COALESCE(c.ville, '') AS ville, COALESCE(c.pays, '') AS pays, "
            "COALESCE(c.nom_client, '') AS nom_client, "
            "COALESCE(c.prenom_client, '') AS prenom_client, "
            "COALESCE(cc.empreinte, '') AS empreinte, COALESCE(cc.mdp_chiffre, '') AS mdp_chiffre, "
            "COALESCE(cc.maj_le, '') AS maj_le, COALESCE(cc.par, '') AS par "
            "FROM clients_wifi c LEFT JOIN comptes_client cc ON cc.nom_wifi = c.nom_wifi "
            "ORDER BY c.ville, c.nom_client, c.nom_wifi")]
    finally:
        conn.close()
    for ligne in lignes:
        ligne["mdp"] = dechiffrer(ligne["mdp_chiffre"] or "")
        ligne["a_un_mot_de_passe"] = bool(ligne["empreinte"])
        ligne.pop("mdp_chiffre", None)
        ligne.pop("empreinte", None)
    if zone:
        cle = slugifier(zone, 40)
        lignes = [l for l in lignes
                  if cle in slugifier(l["ville"], 40) or cle in slugifier(l["nom_client"], 40)]
    return lignes


# ---------------------------------------------------------- verrou du routeur ---
# La cle du routeur n'est jamais stockee en clair : seule son empreinte PBKDF2 vit dans le
# .env (MIKROTIK_CLE_HASH). Sans cle presentee, la plateforme ne touche pas au routeur :
# elle affiche VERROUILLE au lieu de se connecter. Toute ouverture est horodatee et tracee.
def cle_routeur_hash() -> str:
    return (os.environ.get("MIKROTIK_CLE_HASH", "") or "").strip()


def verrou_routeur(db_path) -> dict:
    """Etat du verrou : ouvert (jusqu'a quand, par qui) ou verrouille."""
    maintenant = int(time.time())
    conn = connect(db_path)
    try:
        ligne = conn.execute("SELECT ouvert_jusqua, ouvert_par, maj_le FROM verrou_routeur "
                             "WHERE id = 1").fetchone()
    finally:
        conn.close()
    jusqua = int(ligne["ouvert_jusqua"] or 0) if ligne else 0
    ouvert = jusqua > maintenant
    return {"configure": bool(cle_routeur_hash()), "ouvert": ouvert,
            "verrouille": not ouvert, "ouvert_jusqua": jusqua,
            "restant_s": max(0, jusqua - maintenant),
            "par": (ligne["ouvert_par"] or "") if ligne else "",
            "maj_le": (ligne["maj_le"] or "") if ligne else ""}


def ouvrir_routeur(db_path, cle: str, par: str = "",
                   duree_s: int = 1800) -> tuple[bool, str]:
    """Presente la cle du routeur : ouvre le verrou pour `duree_s` (30 min par defaut)."""
    import auth
    empreinte = cle_routeur_hash()
    if not empreinte:
        return False, ("Aucune clé de routeur n'est configurée "
                       "(MIKROTIK_CLE_HASH absent du .env).")
    if not cle or not auth.verifier(cle, empreinte):
        return False, "Clé refusée."
    duree = max(60, int(duree_s))
    jusqua = int(time.time()) + duree
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO verrou_routeur (id, ouvert_jusqua, ouvert_par, maj_le) "
                         "VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                         "ouvert_jusqua = excluded.ouvert_jusqua, "
                         "ouvert_par = excluded.ouvert_par, maj_le = excluded.maj_le",
                         (jusqua, (par or "")[:80], _now()))
    finally:
        conn.close()
    return True, f"Routeur déverrouillé pour {duree // 60} minutes."


def fermer_routeur(db_path, par: str = "") -> None:
    """Referme le verrou immediatement."""
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO verrou_routeur (id, ouvert_jusqua, ouvert_par, maj_le) "
                         "VALUES (1, 0, ?, ?) ON CONFLICT(id) DO UPDATE SET ouvert_jusqua = 0, "
                         "ouvert_par = excluded.ouvert_par, maj_le = excluded.maj_le",
                         ((par or "")[:80], _now()))
    finally:
        conn.close()


# ------------------------------------------------------------ routeurs par zone ---
# Un routeur par zone : le MikroTik d'une zone ne s'invente pas depuis un hote global.
# Le mot de passe reste global (MIKROTIK_PASS) ; ce qui change par zone c'est l'hote,
# le port et l'utilisateur. Aucune promesse de statut par client : le statut est par zone.
def routeurs(db_path) -> list[dict]:
    """Routeurs declares, une ligne par zone."""
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT zone, COALESCE(hote, '') AS hote, COALESCE(port, 8728) AS port, "
            "COALESCE(utilisateur, '') AS utilisateur, COALESCE(actifs, 0) AS actifs, "
            "COALESCE(dernier_battement, 0) AS dernier_battement, "
            "COALESCE(etat, 'INCONNU') AS etat, COALESCE(detail, '') AS detail, maj_le "
            "FROM routeurs ORDER BY zone")]
    finally:
        conn.close()
    return lignes


def definir_routeur(db_path, zone: str, hote: str, port: int = 8728,
                    utilisateur: str = "") -> tuple[bool, str]:
    """Declare (ou remplace) le routeur d'une zone."""
    zone = normaliser(zone, 40)
    hote = (hote or "").strip()
    if not zone:
        return False, "La zone est obligatoire."
    if not hote:
        return False, "L'hôte du routeur est obligatoire."
    try:
        port = int(port) if port not in (None, "") else 8728
    except (TypeError, ValueError):
        return False, "Port invalide."
    if not 1 <= port <= 65535:
        return False, "Port hors plage."
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO routeurs (zone, hote, port, utilisateur, maj_le) "
                         "VALUES (?, ?, ?, ?, ?) ON CONFLICT(zone) DO UPDATE SET "
                         "hote = excluded.hote, port = excluded.port, "
                         "utilisateur = excluded.utilisateur, maj_le = excluded.maj_le",
                         (zone, hote, port, (utilisateur or "").strip()[:40], _now()))
    finally:
        conn.close()
    return True, f"Routeur de {zone} enregistré ({hote}:{port})."


def supprimer_routeur(db_path, zone: str) -> bool:
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM routeurs WHERE zone = ?", (normaliser(zone, 40),))
        return cur.rowcount > 0
    finally:
        conn.close()


def battement_routeur(db_path, zone: str, joignable: bool, detail: str = "",
                      actifs: int = 0) -> bool:
    """Enregistre le resultat d'un test de routeur (appele par le bot de surveillance).

    Ne cree JAMAIS de ligne : une zone dont le routeur vient d'etre retire ne doit pas
    reapparaitre dans le tableau comme une zone sans hote. Rend False si la zone est inconnue.
    """
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE routeurs SET dernier_battement = ?, etat = ?, detail = ?, "
                               "actifs = ?, maj_le = ? WHERE zone = ?",
                               (int(time.time()), "ACTIF" if joignable else "HORS-LIGNE",
                                (detail or "")[:120], int(actifs or 0), _now(),
                                normaliser(zone, 40)))
        return cur.rowcount > 0
    finally:
        conn.close()


def etat_routeurs(db_path, verrou: dict | None = None,
                  fraicheur_s: int = 900) -> list[dict]:
    """Etat par zone : verrouille, non configure, actif, hors-ligne ou inconnu.

    Un routeur declare mais verrouille n'est pas « en panne » : c'est le verrou.
    Un battement plus vieux que `fraicheur_s` (15 min) rend l'etat INCONNU, jamais ACTIF.
    """
    maintenant = int(time.time())
    sortie = []
    for routeur in routeurs(db_path):
        battement = int(routeur["dernier_battement"] or 0)
        age = (maintenant - battement) if battement else None
        if verrou and verrou.get("verrouille"):
            etat, joignable, detail = "VERROUILLE", False, "Verrou fermé : clé du routeur requise."
        elif not routeur["hote"]:
            etat, joignable, detail = "NON CONFIGURE", False, "Aucun hôte déclaré pour cette zone."
        elif age is None or age > fraicheur_s:
            etat, joignable = "INCONNU", False
            detail = routeur["detail"] or "Aucun battement récent."
        else:
            etat = routeur["etat"] if routeur["etat"] in ("ACTIF", "HORS-LIGNE") else "INCONNU"
            joignable = etat == "ACTIF"
            detail = routeur["detail"]
        sortie.append({**routeur, "etat": etat, "joignable": joignable,
                       "detail": detail, "age_s": age})
    return sortie


# ---------------------------------------------------------------- triade CIA ---
# Controle en LECTURE SEULE : chaque valeur sort de monitor.db, de la base client ou
# des battements. Aucun indicateur n'est invente ; ce qui n'est pas mesurable est dit
# « non mesurable » plutôt que presente comme vert.
def etat_cia(db_client, db_monitor, agents: list[dict] | None = None,
             incidents: list[dict] | None = None, verrou: dict | None = None,
             routeurs: list[dict] | None = None, empreinte_code: str = "") -> dict:
    """Triade CIA mesuree sur la plateforme (confidentialite, integrite, disponibilite)."""
    maintenant = int(time.time())
    depuis_24h = maintenant - 86400
    refus = autorises = connexions = 0
    dernier_refus = 0
    try:
        conn = connect(db_monitor)
        try:
            refus, dernier_refus = conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(ts), 0) FROM events "
                "WHERE action = 'ACCES_REFUSE' AND ts >= ?", (depuis_24h,)).fetchone()
            autorises = conn.execute("SELECT COUNT(*) FROM events WHERE action = 'ACCES_AUTORISE' "
                                     "AND ts >= ?", (depuis_24h,)).fetchone()[0]
            connexions = conn.execute("SELECT COUNT(*) FROM events WHERE action = 'CONNEXION_CLIENT' "
                                      "AND ts >= ?", (depuis_24h,)).fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        pass

    comptes_clients = 0
    try:
        conn = connect(db_client)
        try:
            comptes_clients = conn.execute(
                "SELECT COUNT(*) FROM comptes_client WHERE COALESCE(empreinte, '') <> ''").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        pass

    agents = agents or []
    actifs = [a for a in agents if a.get("sante") == "actif"]
    # une brique "inactif" peut l'etre par choix (routeur verrouille) : ce n'est pas une panne
    inactifs = [a for a in agents if a.get("sante") != "actif"]
    verrouilles = [a for a in inactifs if "verrouill" in (a.get("detail") or "").lower()]
    en_panne = [a for a in inactifs if a not in verrouilles]
    ages = [a.get("age_s") for a in agents if isinstance(a.get("age_s"), (int, float))]
    age_max = max(ages) if ages else None
    incidents = incidents or []
    routeurs = routeurs or []
    routeurs_ok = [r for r in routeurs if r.get("etat") == "ACTIF"]
    routeurs_ko = [r for r in routeurs if r.get("etat") in ("HORS-LIGNE", "INCONNU")]
    en_attente = len(approbations(db_client, "en_attente"))

    confidentialite = {
        "titre": "Confidentialité",
        "etat": "ATTENTION" if refus else "OK",
        "lignes": [
            ("Accès refusés (24 h)", str(refus)),
            ("Dernier refus", time.strftime("%d/%m/%Y %H:%M", time.localtime(dernier_refus))
             if dernier_refus else "aucun"),
            ("Connexions admin acceptées (24 h)", str(autorises)),
            ("Connexions clients (24 h)", str(connexions)),
            ("Comptes clients avec mot de passe", str(comptes_clients)),
            ("Verrou du routeur", "OUVERT" if (verrou or {}).get("ouvert") else "FERMÉ"),
        ],
        "note": ("Les mots de passe clients sont chiffrés-réversibles pour que l'administrateur "
                 "puisse les relire : c'est un compromis assumé de confidentialité."),
    }
    integrite = {
        "titre": "Intégrité",
        "etat": "ATTENTION" if en_attente else "OK",
        "lignes": [
            ("Empreinte du code en service", empreinte_code or "non calculée"),
            ("Validations en attente", str(en_attente)),
            ("Agents suivis", str(len(agents))),
        ],
        "note": ("Toute action sensible passe par la table approbations : rien ne s'exécute "
                 "sans un ✅. L'empreinte du code permet de repérer qu'une machine ne tourne "
                 "pas sur la même version."),
    }
    if not agents:
        etat_dispo, motif = "INCONNU", "service de surveillance muet : aucun battement lisible"
    elif incidents:
        etat_dispo, motif = "ATTENTION", f"{len(incidents)} incident(s) ouvert(s)"
    elif routeurs_ko:
        etat_dispo, motif = "ATTENTION", f"{len(routeurs_ko)} routeur(s) non joignable(s)"
    elif en_panne:
        etat_dispo, motif = "ATTENTION", f"{len(en_panne)} brique(s) hors service"
    elif verrouilles:
        etat_dispo = "OK"
        motif = (f"{len(verrouilles)} brique(s) inactive(s) par choix : routeur verrouillé "
                 "(présente la clé avec /cle pour l'autoriser)")
    else:
        etat_dispo, motif = "OK", "toutes les briques battent"
    disponibilite = {
        "titre": "Disponibilité",
        "etat": etat_dispo,
        "lignes": [
            ("Briques actives", f"{len(actifs)}/{len(agents)}"),
            ("Inactives par choix (verrou)", str(len(verrouilles))),
            ("Battement le plus ancien", f"{age_max} s" if age_max is not None else "—"),
            ("Incidents ouverts", str(len(incidents))),
            ("Routeurs joignables", f"{len(routeurs_ok)}/{len(routeurs)}" if routeurs else "aucun déclaré"),
        ],
        "note": motif,
    }
    piliers = [confidentialite, integrite, disponibilite]
    etats = {p["etat"] for p in piliers}
    global_etat = "ATTENTION" if etats & {"ATTENTION", "INCONNU"} else "OK"
    return {"global": global_etat, "piliers": piliers, "horodatage": _now()}


# ----------------------------------------------------------------- jetons API ---
# Droits qu'un jeton d'API peut porter. Un jeton sans droit explicite est en LECTURE seule :
# `reinitialiser` doit etre demande nommement, il n'est jamais herite.
DROITS_API = {"etat", "vendeurs", "agents", "approbations", "historique", "rang", "zones",
              "reinitialiser"}
DROITS_API_LECTURE = DROITS_API - {"reinitialiser"}

# Un jeton par usage, avec expiration et revocation. L'empreinte est stockee (PBKDF2),
# jamais le jeton : on ne peut donc l'afficher qu'une fois, a sa creation.
def creer_jeton_api(db_path, nom: str, jours: int | str = 30,
                    par: str = "", portee: str = "",
                    droits: str = "") -> tuple[bool, str, str]:
    """Cree un jeton nomme, borne a un perimetre et a des droits.

    `portee` : '' (tous les clients), 'WIFI:<NOM>' ou 'ZONE:<ZONE>'.
    `droits` : liste separee par des virgules parmi DROITS_API ; vide = lecture seule.
    Le jeton en clair n'est rendu qu'ici : la base ne garde que son empreinte PBKDF2.
    """
    import auth
    nom = normaliser(nom, 24)
    if not nom:
        return False, "Le nom du jeton est obligatoire.", ""
    try:
        jours = max(1, int(jours))
    except (TypeError, ValueError):
        return False, "Duree invalide (en jours).", ""
    portee = (portee or "").strip().upper()
    genre, _, valeur = portee.partition(":")
    if portee and (genre not in ("WIFI", "ZONE") or not valeur.strip()):
        return False, "Perimetre invalide : vide, WIFI:<NOM> ou ZONE:<ZONE>.", ""
    demandes = {d.strip().lower() for d in (droits or "").split(",") if d.strip()}
    inconnus = demandes - DROITS_API
    if inconnus:
        return False, "Droit(s) inconnu(s) : " + ", ".join(sorted(inconnus)), ""
    jeton = secrets.token_urlsafe(24)
    expire = int(time.time()) + jours * 86400
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO jetons_api (nom, empreinte, expire_ts, cree_le, par, "
                         "portee, droits) VALUES (?, ?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(nom) DO UPDATE SET "
                         "empreinte = excluded.empreinte, expire_ts = excluded.expire_ts, "
                         "cree_le = excluded.cree_le, par = excluded.par, "
                         "portee = excluded.portee, droits = excluded.droits",
                         (nom, auth.hacher(jeton), expire, _now(), (par or "")[:40],
                          portee, ",".join(sorted(demandes))))
    finally:
        conn.close()
    return True, f"Jeton « {nom} » cree, valable {jours} jour(s).", jeton


def verifier_jeton_api(db_path, jeton: str) -> dict | None:
    """Rend {nom, expire_ts, portee, droits} si le jeton est valide, sinon None."""
    import auth
    if not jeton:
        return None
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT nom, empreinte, expire_ts, portee, droits FROM jetons_api")]
    finally:
        conn.close()
    maintenant = int(time.time())
    for ligne in lignes:
        if int(ligne["expire_ts"] or 0) <= maintenant:
            continue
        if auth.verifier(jeton, ligne["empreinte"]):
            return {"nom": ligne["nom"], "expire_ts": int(ligne["expire_ts"]),
                    "portee": ligne["portee"] or "", "droits": ligne["droits"] or ""}
    return None


def jetons_api(db_path) -> list[dict]:
    """Liste des jetons (jamais leur valeur) avec perimetre, droits, echeance et etat."""
    maintenant = int(time.time())
    conn = connect(db_path)
    try:
        lignes = [dict(l) for l in conn.execute(
            "SELECT nom, expire_ts, cree_le, par, portee, droits "
            "FROM jetons_api ORDER BY nom")]
    finally:
        conn.close()
    for ligne in lignes:
        ligne["expire_le"] = (time.strftime("%d/%m/%Y %H:%M",
                                            time.localtime(int(ligne["expire_ts"] or 0)))
                              if ligne["expire_ts"] else "—")
        ligne["actif"] = int(ligne["expire_ts"] or 0) > maintenant
    return lignes


def revoquer_jeton_api(db_path, nom: str) -> bool:
    conn = connect(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM jetons_api WHERE nom = ?", (normaliser(nom, 24),))
        return cur.rowcount > 0
    finally:
        conn.close()


# ------------------------------- perimetre et droits d'un agent (jeton API) ---
# Un agent ne doit recevoir QUE son perimetre et que les champs dont il a besoin. Un
# mot de passe vendeur, un code d'acces ou la liste des clients d'un autre perimetre ne
# sortent donc jamais par /api, meme si le jeton est valide.
CHAMPS_VENDEUR_PUBLICS = ("nom", "numero", "prenom", "telephone", "email", "zone", "wifi",
                          "tablette", "cree_le", "nb_tickets", "total_pris", "total_verse",
                          "dette", "ventes", "pertes")


def droits_jeton(fiche: dict) -> set[str]:
    """Droits effectifs d'un jeton : vide = lecture seule, jamais d'ecriture implicite."""
    brut = (fiche.get("droits") or "").strip()
    if not brut:
        return set(DROITS_API_LECTURE)
    return {d for d in (x.strip() for x in brut.split(",")) if d in DROITS_API}


def lignes_clients_wifi(db_path) -> list[dict]:
    """Clients Wi-Fi avec leur zone et leur contact (aucun secret)."""
    conn = connect(db_path)
    try:
        return [dict(l) for l in conn.execute(
            "SELECT nom_wifi, COALESCE(ville, '') AS ville, "
            "COALESCE(nom_client, '') AS nom_client, COALESCE(prenom_client, '') AS prenom_client, "
            "COALESCE(telephone, '') AS telephone FROM clients_wifi")]
    finally:
        conn.close()


def perimetre_clients(db_path, portee: str) -> list[str] | None:
    """Clients autorises par un perimetre : None = tous, [] = aucun (perimetre vide).

    '' (tous) | 'WIFI:<NOM>' | 'ZONE:<ZONE>'. Une portee qui ne correspond a rien rend
    une liste vide, jamais l'ensemble : une faute de frappe ferme l'acces au lieu de
    l'ouvrir.
    """
    portee = (portee or "").strip().upper()
    if not portee:
        return None
    genre, _, valeur = portee.partition(":")
    valeur = valeur.strip()
    lignes = lignes_clients_wifi(db_path)
    if genre == "WIFI":
        nom = normaliser(valeur, 24)
        return [l["nom_wifi"] for l in lignes if l["nom_wifi"] == nom]
    if genre == "ZONE":
        cle = normaliser(valeur, 30)
        return [l["nom_wifi"] for l in lignes if normaliser(l["ville"], 30) == cle]
    return []


def fiche_vendeur_publique(fiche: dict) -> dict:
    """La fiche vendeur telle qu'un agent peut la voir : sans mot de passe ni code d'acces."""
    return {cle: fiche.get(cle) for cle in CHAMPS_VENDEUR_PUBLICS}


def vendeurs_du_perimetre(db_path, perimetre: list[str] | None = None) -> list[dict]:
    autorises = None if perimetre is None else set(perimetre)
    return [fiche_vendeur_publique(f) for f in fiches_tous(db_path)
            if autorises is None or (f.get("wifi") or "") in autorises]


def historique_vendeurs(db_path, perimetre: list[str] | None = None) -> list[dict]:
    """Ventes cumulees par vendeur, dans le perimetre : ce que l'agent historique recoit.

    WifiBot ne stocke pas de date de fin de contrat : on rend la date de creation de la
    fiche (`debut`) et les totaux reellement en base, sans inventer de fin.
    """
    autorises = None if perimetre is None else set(perimetre)
    lignes = []
    for f in fiches_tous(db_path):
        wifi = f.get("wifi") or ""
        if autorises is not None and wifi not in autorises:
            continue
        ventes = f.get("ventes") or {}
        lignes.append({
            "client_wifi": wifi,
            "vendeur": f.get("nom") or "",
            "numero": f.get("numero") or "",
            "zone": f.get("zone") or "",
            "debut": f.get("cree_le") or "",
            "tickets": int(f.get("nb_tickets") or 0),
            "vendu": float(f.get("total_pris") or 0),
            "verse": float(f.get("total_verse") or 0),
            "reste": float(f.get("dette") or 0),
            "trente_jours": ventes.get("mois") or {},
        })
    return sorted(lignes, key=lambda x: (x["client_wifi"], x["debut"], x["vendeur"]))


def classement_agents(db_path, perimetre: list[str] | None = None) -> dict:
    """Classement clients et vendeurs par ventes cumulees, dans le perimetre."""
    autorises = None if perimetre is None else set(perimetre)
    fiches = [f for f in fiches_tous(db_path)
              if autorises is None or (f.get("wifi") or "") in autorises]
    clients: dict[str, dict] = {}
    for c in lignes_clients_wifi(db_path):
        if autorises is not None and c["nom_wifi"] not in autorises:
            continue
        clients[c["nom_wifi"]] = {"client_wifi": c["nom_wifi"], "zone": c["ville"],
                                  "client": " ".join(x for x in (c["nom_client"],
                                                                 c["prenom_client"]) if x).strip(),
                                  "vendeurs": 0, "tickets": 0, "vendu": 0.0, "reste": 0.0}
    for f in fiches:
        wifi = f.get("wifi") or ""
        ligne = clients.setdefault(wifi, {"client_wifi": wifi, "zone": f.get("zone") or "",
                                          "client": "", "vendeurs": 0, "tickets": 0,
                                          "vendu": 0.0, "reste": 0.0})
        ligne["vendeurs"] += 1
        ligne["tickets"] += int(f.get("nb_tickets") or 0)
        ligne["vendu"] += float(f.get("total_pris") or 0)
        ligne["reste"] += float(f.get("dette") or 0)
    classement_clients = sorted(clients.values(), key=lambda x: x["vendu"], reverse=True)
    classement_vendeurs = sorted(
        ({"vendeur": f.get("nom") or "", "numero": f.get("numero") or "",
          "client_wifi": f.get("wifi") or "", "zone": f.get("zone") or "",
          "tickets": int(f.get("nb_tickets") or 0), "vendu": float(f.get("total_pris") or 0),
          "reste": float(f.get("dette") or 0)} for f in fiches),
        key=lambda x: x["vendu"], reverse=True)
    for rang, ligne in enumerate(classement_clients, 1):
        ligne["rang"] = rang
    for rang, ligne in enumerate(classement_vendeurs, 1):
        ligne["rang"] = rang
    return {"classement_clients": classement_clients,
            "classement_vendeurs": classement_vendeurs}


def zones_du_perimetre(db_path, perimetre: list[str] | None = None) -> dict:
    """Clients groupes par zone, avec le nombre de vendeurs de chacun."""
    autorises = None if perimetre is None else set(perimetre)
    comptes: dict[str, int] = {}
    for f in fiches_tous(db_path):
        wifi = f.get("wifi") or ""
        if autorises is None or wifi in autorises:
            comptes[wifi] = comptes.get(wifi, 0) + 1
    zones: dict[str, list[dict]] = {}
    for c in lignes_clients_wifi(db_path):
        if autorises is not None and c["nom_wifi"] not in autorises:
            continue
        zone = (c["ville"] or "ZONE NON RENSEIGNEE").upper()
        zones.setdefault(zone, []).append({
            "client_wifi": c["nom_wifi"],
            "client": " ".join(x for x in (c["nom_client"], c["prenom_client"]) if x).strip(),
            "telephone": c["telephone"],
            "vendeurs": comptes.get(c["nom_wifi"], 0)})
    return zones


def coupures_tarifs(db_path) -> list[dict]:
    """Grille tarifaire en vigueur : coupure et duree, de la plus petite a la plus grande."""
    conn = connect(db_path)
    try:
        lignes = conn.execute("SELECT coupure, duree FROM tarifs ORDER BY coupure").fetchall()
    finally:
        conn.close()
    return [{"coupure": int(l["coupure"]), "duree": l["duree"] or ""} for l in lignes]


def solde_par_coupure(db_path, vendeur: str, periode: str = "mois") -> list[dict]:
    """Vendu, verse et solde d'un vendeur pour UNE periode, coupure par coupure.

    Le solde par coupure n'existe pas en base : les versements sont enregistres
    globalement par vendeur (table soldes, historique 'VERSER'). La part de chaque
    coupure est donc REPARTIE au prorata de ses ventes sur la periode. L'arrondi est
    fait au franc et le reste ajoute a la plus grosse ligne, pour que la somme des
    soldes egale exactement le solde du vendeur sur la meme fenetre.

    Aucune coupure du bareme n'est omise : celle qui n'a rien vendu s'affiche a zero,
    sinon une coupure nouvellement ajoutee aux tarifs resterait invisible.
    """
    bornes = bornes_periodes()
    if periode not in bornes:
        periode = "mois"
    depuis = bornes[periode]
    nom = normaliser(vendeur)
    conn = connect(db_path)
    try:
        lignes = conn.execute(
            "SELECT t.coupure AS coupure, COUNT(*) AS nb, COALESCE(SUM(t.coupure), 0) AS vendu "  # nosec B608
            "FROM tickets t WHERE t.vendeur = ? AND t.ts >= ? AND " + EST_VENTE +
            " GROUP BY t.coupure ORDER BY t.coupure", (nom, depuis)).fetchall()
        verse = float(conn.execute(
            "SELECT COALESCE(SUM(montant), 0) FROM historique "
            "WHERE vendeur = ? AND type_action = 'VERSER' AND ts >= ?",
            (nom, depuis)).fetchone()[0] or 0)
    finally:
        conn.close()

    durees = {t["coupure"]: t["duree"] for t in coupures_tarifs(db_path)}
    resultat = [{"coupure": int(l["coupure"]), "duree": durees.get(int(l["coupure"]), ""),
                 "tickets": int(l["nb"]), "vendu": float(l["vendu"])} for l in lignes]
    connues = {x["coupure"] for x in resultat}
    for coupure, duree in durees.items():
        if coupure not in connues:
            resultat.append({"coupure": coupure, "duree": duree, "tickets": 0, "vendu": 0.0})
    resultat.sort(key=lambda x: x["coupure"])

    vendu_total = sum(x["vendu"] for x in resultat)
    du = max(0.0, vendu_total - verse)
    for x in resultat:
        x["solde"] = float(round(du * x["vendu"] / vendu_total)) if vendu_total else 0.0
        x["verse"] = float(round(x["vendu"] - x["solde"], 2))
    # reste d'arrondi : la somme des soldes doit egaler le solde global, au franc pres
    if resultat:
        ecart = round(du - sum(x["solde"] for x in resultat))
        if ecart:
            gros = max(resultat, key=lambda x: x["vendu"])
            gros["solde"] = float(gros["solde"] + ecart)
            gros["verse"] = float(round(gros["vendu"] - gros["solde"], 2))
    return resultat


def total_solde_coupures(lignes: list[dict]) -> dict:
    """Ligne de totaux d'un `solde_par_coupure`, pour l'affichage."""
    return {"coupure": None, "duree": "",
            "tickets": sum(x["tickets"] for x in lignes),
            "vendu": sum(x["vendu"] for x in lignes),
            "verse": sum(x["verse"] for x in lignes),
            "solde": sum(x["solde"] for x in lignes)}


def soldes_groupe_par_coupure(db_path, vendeurs: list[str],
                              periodes: tuple[str, ...] = ("jour", "semaine", "mois")) -> dict:
    """Soldes par coupure d'un groupe de vendeurs (zone, service), plusieurs periodes.

    Rend {"total": {periode: solde}, "coupures": [{coupure, duree, periode: solde}]}.
    Chaque vendeur est calcule par `solde_par_coupure` (prorata de SES ventes), puis les
    lignes sont additionnees : la somme des coupures egale le solde du groupe.

    Une liste de vendeurs VIDE rend des zeros : sans ce garde-fou,
    `totaux_fenetre` additionnerait toute la base et une zone sans vendeur
    afficherait le chiffre d'une autre.
    """
    total = {p: 0.0 for p in periodes}
    par_coupure: dict[int, dict] = {}
    for nom in [v for v in vendeurs or [] if v]:
        for periode in periodes:
            for ligne in solde_par_coupure(db_path, nom, periode):
                case = par_coupure.setdefault(
                    ligne["coupure"], {"coupure": ligne["coupure"], "duree": ligne["duree"],
                                       **{p: 0.0 for p in periodes}})
                case[periode] += ligne["solde"]
                total[periode] += ligne["solde"]
    return {"total": total, "coupures": [par_coupure[k] for k in sorted(par_coupure)]}


def total_jour(db_path) -> tuple[int, float]:
    """Tickets vendus aujourd'hui, tous vendeurs confondus (pour comparer au routeur)."""
    depuis = bornes_periodes()["jour"]
    conn = connect(db_path)
    try:
        nb, montant = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(t.coupure), 0) FROM tickets t WHERE t.ts >= ? AND "  # nosec B608
            + EST_VENTE, (depuis,)).fetchone()
        return int(nb), float(montant)
    finally:
        conn.close()


def stats(db_path) -> dict:
    conn = connect(db_path)
    n_v = conn.execute("SELECT COUNT(*) FROM vendeurs WHERE actif = 1").fetchone()[0]
    n_t = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    dette = conn.execute("SELECT COALESCE(SUM(dette_actuelle), 0) FROM soldes").fetchone()[0]
    encaisse = conn.execute("SELECT COALESCE(SUM(total_verse), 0) FROM soldes").fetchone()[0]
    conn.close()
    return {"vendeurs": n_v, "tickets": n_t, "dette": float(dette or 0), "encaisse": float(encaisse or 0)}
