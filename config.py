"""Configuration du projet WifiBot - fichier prive, ne pas versionner.

Deux bots Telegram :
  - bot client      (@MILLION_WIFI_bot)          -> menus cliquables pour les vendeurs
  - bot surveillance(@SURVEILLANCE_WIFI_bot)     -> supervise tous les bots clients

Le bot client envoie un battement de coeur toutes les 60 s au service de
surveillance (monitor.py) qui ecoute sur PORT.
"""
from pathlib import Path
import os

from env import charger

BASE = Path(__file__).resolve().parent
charger(BASE / ".env")


def _secret(nom: str) -> str:
    """Secret obligatoire : environnement (ou .env). Aucune valeur en dur dans le code."""
    valeur = os.environ.get(nom, "").strip()
    if not valeur or "REMPLACER" in valeur:
        raise RuntimeError(
            f"{nom} manquant ou non renseigne.\n"
            f"  -> mets-le dans {BASE / '.env'} (modele : .env.example) ou dans l'environnement.\n"
            f"  -> VPS : /etc/wifibot/wifibot.env (EnvironmentFile systemd)."
        )
    return valeur


# --- Identite du bot client -------------------------------------------------
BOT_ID = os.environ.get("BOT_ID", "MILLION_WIFI")
BOT_LABEL = os.environ.get("BOT_LABEL", "MILLION_WIFI_0777643588")
TOKEN_CLIENT = _secret("BOT_TOKEN")
CLIENT_BOT_USERNAME = os.environ.get("CLIENT_BOT_USERNAME", "CLIENT_NOM_bot")

# --- Bot de surveillance -----------------------------------------------------
TOKEN_SURVEILLANCE = _secret("SURVEILLANCE_TOKEN")

# --- Droits ------------------------------------------------------------------
# Mot de passe administrateur : seul le HACHAGE vit ici (jamais le mot de passe).
# Sans hachage, l'authentification est desactivee (mode ouvert).
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
AUTH_REQUISE = bool(ADMIN_PASSWORD_HASH)

# Telegram user ids autorises a utiliser les menus. Vide = tout le monde
# (mode ouvert, pratique pour demarrer). Envoie /monid au bot pour connaitre ton id.
ADMIN_IDS: list[int] = [int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x]

# --- Technique ---------------------------------------------------------------
PORT = int(os.environ.get("WIFIBOT_PORT", "8099"))

# --- MikroTik (lecture seule, API 8728/8729) ---------------------------------
MIKROTIK_HOST = os.environ.get("MIKROTIK_HOST", "")
MIKROTIK_USER = os.environ.get("MIKROTIK_USER", "wifibot")
MIKROTIK_PASS = os.environ.get("MIKROTIK_PASS", "")
MIKROTIK_PORT = int(os.environ.get("MIKROTIK_PORT", "8728"))
MIKROTIK_TLS = os.environ.get("MIKROTIK_TLS", "0") == "1"
# Empreinte PBKDF2 de la cle du routeur. Jamais la cle en clair : sans elle, la
# plateforme ne se connecte pas au routeur (voir core.verrou_routeur).
MIKROTIK_CLE_HASH = os.environ.get("MIKROTIK_CLE_HASH", "")
BIND = os.environ.get("WIFIBOT_BIND", "127.0.0.1")   # local uniquement par defaut
MONITOR_URL = os.environ.get("WIFIBOT_MONITOR_URL", f"http://127.0.0.1:{PORT}")
PORTAL_URL = os.environ.get("PORTAL_URL", f"http://127.0.0.1:{os.environ.get('PORTAL_PORT', '8100')}")
# Adresse que le bot de surveillance utilise pour APPELER l'API du portail. Separée de
# PORTAL_URL (qui sert les liens envoyés aux clients) : un bot qui tourne sur la même
# machine doit passer par la boucle locale, même si l'IP LAN a changé.
PORTAL_API_URL = os.environ.get("WIFIBOT_PORTAL_API_URL",
                                f"http://127.0.0.1:{os.environ.get('PORTAL_PORT', '8100')}")
# Jeton nomme du bot de surveillance pour les commandes d'agent (/rang, /zones, /reset).
# Droits attendus : rang,zones,reinitialiser — jamais de lecture des vendeurs.
AGENT_TOKEN = os.environ.get("WIFIBOT_AGENT_TOKEN", "")
# 0 = le client ne voit qu'un compteur de vendeurs actifs ; 1 = la liste des noms
CLIENT_MONTRE_VENDEURS = os.environ.get("CLIENT_MONTRE_VENDEURS", "0") == "1"
# Nom de l'application installable (PWA), visible sur le telephone du client.
APP_CLIENT = os.environ.get("WIFIBOT_APP_CLIENT", "Million Wifi")
DB_CLIENT = BASE / "million_wifi.db"
DB_MONITOR = BASE / "monitor.db"
HEARTBEAT_SECONDS = int(os.environ.get("WIFIBOT_HEARTBEAT", "60"))
OFFLINE_AFTER_SECONDS = int(os.environ.get("WIFIBOT_OFFLINE_AFTER", "180"))
# Au demarrage du service, les battements en base viennent de la session precedente :
# pendant ce delai on ne les compte pas comme des pannes (voir monitor.DEMARRE_A).
GRACE_DEMARRAGE = int(os.environ.get("WIFIBOT_GRACE_DEMARRAGE", "120"))
# Purge des journaux archives : au demarrage, ceux qui datent de plus de N jours sont
# supprimes. Le journal actif n'est jamais touche, et 0 = garder sans purger.
JOURNAL_JOURS = int(os.environ.get("WIFIBOT_JOURNAL_JOURS", "7"))
