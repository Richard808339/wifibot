"""Portail d'administration WifiBot — lecture seule, accessible a distance.

Un seul mot de passe (celui de l'administration), une session signee, un limiteur de
tentatives par IP, et un journal de chaque requete. A placer DERRIERE HTTPS
(Caddy, Nginx ou Cloudflare Tunnel) : ce fichier parle HTTP en clair, il ne doit
jamais etre expose tel quel sur Internet.

    python portail.py                  # http://0.0.0.0:8100
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import audit_client
import auth
import core
import evts
import journal as journal_mod
import securite
import tableaux
from config import (ADMIN_PASSWORD_HASH, APP_CLIENT, BASE, BOT_LABEL, CLIENT_BOT_USERNAME,
                    CLIENT_MONTRE_VENDEURS, DB_CLIENT, DB_MONITOR, MIKROTIK_HOST, MIKROTIK_PORT,
                    MONITOR_URL, PORTAL_URL)

import verrou

PORT = int(os.environ.get("PORTAL_PORT", "8100"))
BIND = os.environ.get("PORTAL_BIND", "127.0.0.1")   # LAN/Tailscale : PORTAL_BIND dans .env
DUREE_SESSION = 12 * 3600
API_TOKEN = os.environ.get("PORTAL_API_TOKEN", "")
# Vitrines publiques generees par le reseau d'agents (dossier voisin, jamais ecrit ici).
VITRINE_DIR = Path(os.environ.get("VITRINE_DIR") or (BASE.parent / "SEOAgents" / "sorties" / "wifibot"))
# Application installable (PWA) : icones servies depuis static/, manifeste et service
# worker construits ici. Aucune dependance : trois routes publiques suffisent.
ICONES_DIR = BASE / "static"
DEMARRAGE_CLIENT = re.compile(r"/(?:s|client)/[A-Za-z0-9_-]{1,40}")
# Retour apres connexion client : uniquement un lien de service (jamais une URL libre).
SUITE_CLIENT = re.compile(r"^/s/[A-Za-z0-9_-]{4,40}(?:/(?:vendeurs|pdf))?$")


def suite_client(valeur: str) -> str:
    """Page de retour apres connexion : un lien /s/... seulement, sinon ma plateforme."""
    valeur = (valeur or "").strip()
    return valeur if SUITE_CLIENT.fullmatch(valeur) else "/mon-espace"


SERVICE_WORKER = (b"self.addEventListener('install',function(e){self.skipWaiting()});\n"
                  b"self.addEventListener('activate',function(e){self.clients.claim()});\n"
                  b"// aucun cache : les pages du portail doivent rester fraiches\n"
                  b"self.addEventListener('fetch',function(e){\n"
                  b"  e.respondWith(fetch(e.request).catch(function(){\n"
                  b"    return new Response('Hors connexion',{status:503,\n"
                  b"      headers:{'Content-Type':'text/plain;charset=utf-8'}});\n"
                  b"  }));\n"
                  b"});\n")

journal_mod.configurer("portail")
log = logging.getLogger("wifi.portail")


def manifeste(demarrer: str = "/") -> bytes:
    """Manifeste de l'application installable (PWA).

    `demarrer` = page ouverte par l'icone. Seuls les liens de lecture seule
    (/s/<code>, /client/<...>) sont acceptes : une valeur libre retombe sur
    l'accueil, elle n'entre jamais telle quelle dans le manifeste.
    """
    depart = demarrer if DEMARRAGE_CLIENT.fullmatch(demarrer or "") else "/"
    # Nom de l'application installable (PWA), réglable par WIFIBOT_APP_CLIENT.
    return json.dumps({
        "name": APP_CLIENT,
        "short_name": APP_CLIENT,
        "description": "Mon réseau Wi-Fi : mes vendeurs, mes tickets, mes ventes.",
        "lang": "fr",
        "start_url": depart,
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0b1020",
        "theme_color": "#0b1020",
        "icons": [
            {"src": "/icone-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icone-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/icone-512.png", "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ],
    }, ensure_ascii=False).encode()


def _secret() -> bytes:
    brut = os.environ.get("PORTAL_SECRET") or (ADMIN_PASSWORD_HASH + "|wifibot-portail")
    return hashlib.sha256(brut.encode()).digest()


# --------------------------------------------------------------- sessions ---
def signer(valeur: str) -> str:
    return hmac.new(_secret(), valeur.encode(), hashlib.sha256).hexdigest()


def jeton(chat: str = "admin") -> str:
    expiration = int(time.time()) + DUREE_SESSION
    charge = f"{chat}.{expiration}"
    return f"{charge}.{signer(charge)}"


def jeton_valide(valeur: str) -> bool:
    if not valeur or valeur.count(".") != 2:
        return False
    chat, expiration, signature = valeur.split(".")
    try:
        if int(expiration) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(signature, signer(f"{chat}.{expiration}"))


def jeton_admin_valide(valeur: str) -> bool:
    """Jeton de session ADMIN : signature valide ET sujet « admin ».

    Un jeton client (« client:WIFI_X ») est signe par la meme cle : sans ce controle il
    ouvrirait le tableau de bord et /comptes. La signature prouve l'origine, pas le role.
    """
    if not jeton_valide(valeur):
        return False
    return valeur.rsplit(".", 2)[0] == "admin"


# ------------------------------------------------------------ ip reelle ---
def _boucle_locale(ip: str) -> bool:
    """Vrai pour 127.0.0.0/8 et ::1 : la seule source d'ou vient un tunnel local."""
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def _ip_valide(valeur: str) -> bool:
    """Une IP, rien d'autre : l'en-tete finit dans le journal et dans les evenements."""
    try:
        ipaddress.IPv4Address(valeur)
        return True
    except ValueError:
        pass
    try:
        ipaddress.IPv6Address(valeur)
        return True
    except ValueError:
        return False


def _entete(entetes, nom: str) -> str:
    """Valeur d'un en-tete HTTP, casse ignoree (dict simple ou email.message)."""
    if entetes is None:
        return ""
    try:
        valeur = entetes.get(nom)
    except AttributeError:
        valeur = None
    if valeur:
        return str(valeur).strip()
    try:
        for cle, val in entetes.items():
            if str(cle).lower() == nom.lower() and val:
                return str(val).strip()
    except (AttributeError, TypeError):
        pass
    return ""


def ip_du_client(pair: str, entetes=None) -> str:
    """IP reelle du client derriere un tunnel, sans jamais croire un pair distant.

    cloudflared, Tailscale Funnel et ngrok livrent la requete depuis la boucle locale
    et posent l'IP d'origine dans CF-Connecting-IP (Cloudflare) puis X-Forwarded-For.
    Cet en-tete n'est lu QUE si le pair est local : accepte de partout, il laisserait
    n'importe qui choisir son IP et echapper au limiteur d'essais. Une valeur qui n'est
    pas une IP (texte, balise, liste incomplete) est ignoree et le pair reste la reponse.
    """
    pair = (pair or "").strip()
    if not _boucle_locale(pair):
        return pair
    for nom in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
        brut = _entete(entetes, nom).split(",")[0].strip()
        if brut:
            return brut if _ip_valide(brut) else pair
    return pair


# -------------------------------------------------------------- limiteur ---
class Limiteur:
    """Bloque une IP apres N echecs : defense simple contre le bourrage de mot de passe."""

    def __init__(self, max_echecs: int = 5, fenetre: int = 600, blocage: int = 900):
        self.max_echecs, self.fenetre, self.blocage = max_echecs, fenetre, blocage
        self._echecs: dict[str, list[float]] = {}
        self._bloques: dict[str, float] = {}
        self._verrou = threading.Lock()

    def bloque(self, ip: str) -> bool:
        with self._verrou:
            fin = self._bloques.get(ip)
            if fin and fin > time.time():
                return True
            if fin:
                self._bloques.pop(ip, None)
            return False

    def echec(self, ip: str) -> int:
        with self._verrou:
            maintenant = time.time()
            recents = [t for t in self._echecs.get(ip, []) if maintenant - t < self.fenetre]
            recents.append(maintenant)
            self._echecs[ip] = recents
            if len(recents) >= self.max_echecs:
                self._bloques[ip] = maintenant + self.blocage
                self._echecs.pop(ip, None)
            return len(recents)

    def reussite(self, ip: str) -> None:
        with self._verrou:
            self._echecs.pop(ip, None)


LIMITEUR = Limiteur()
# Codes de lien client/service : 16,7 M de combinaisons a 6 caracteres se laissaient
# enumerer. 10 essais rates par 10 min suffisent a rendre l'attaque inutile.
LIMITEUR_CODES = Limiteur(max_echecs=10, fenetre=600, blocage=900)

# ----------------------------------------------------------- rendu HTML ---
STYLE = """
:root{--fond:#0f1420;--carte:#171d2b;--trait:#26304a;--texte:#e8edf7;--gris:#94a3b8;
--vert:#22c55e;--rouge:#ef4444;--or:#fbbf24;--bleu:#38bdf8}
*{box-sizing:border-box}
body{margin:0;background:var(--fond);color:var(--texte);
font:15px/1.5 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;
padding:16px 24px;border-bottom:1px solid var(--trait);background:#12182899;position:sticky;top:0;
backdrop-filter:blur(6px)}
h1{font-size:17px;margin:0;letter-spacing:.3px}
h2{font-size:15px;margin:24px 0 10px;color:var(--gris);text-transform:uppercase;letter-spacing:.8px}
main{padding:24px;max-width:1200px;margin:0 auto}
table{width:100%;border-collapse:collapse;background:var(--carte);border:1px solid var(--trait);
border-radius:10px;overflow:hidden}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--trait);font-size:14px}
th{background:#131a28;color:var(--gris);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.6px}
tr:last-child td{border-bottom:none}
tr:hover td{background:#1b2233}
a{color:var(--bleu);text-decoration:none}
a:hover{text-decoration:underline}
.num{color:var(--or);font-weight:700;font-variant-numeric:tabular-nums}
.on{color:var(--vert)}.off{color:var(--rouge)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px;margin-bottom:8px}
.card{background:var(--carte);border:1px solid var(--trait);border-radius:10px;padding:16px}
.card b{display:block;font-size:22px;margin-top:6px;font-variant-numeric:tabular-nums}
.card span{color:var(--gris);font-size:12px;text-transform:uppercase;letter-spacing:.6px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;
background:#0c1220;border:1px solid var(--trait);border-radius:8px;padding:10px 12px;
display:block;overflow-x:auto}
.horloge{font-variant-numeric:tabular-nums;color:var(--gris);font-size:13px}
.horloge span{color:var(--or);font-weight:700}
.barre{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.barre .bouton{flex:0 0 auto}
.barre button.bouton{width:auto;margin:0;border:none;font-weight:700;cursor:pointer}
.form-fiche{display:grid;gap:12px;background:var(--carte);border:1px solid var(--trait);
border-radius:12px;padding:16px;margin-bottom:8px}
.bouton{display:inline-block;padding:10px 16px;border-radius:8px;background:var(--bleu);
color:#04121c;font-weight:700;text-decoration:none;border:none;cursor:pointer}
.bouton:hover{filter:brightness(1.08);text-decoration:none}
.carreaux{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,170px),1fr));gap:12px}
.tableau{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;border-radius:10px}
.tableau table{min-width:440px}
.acces{display:grid;gap:12px;background:var(--carte);border:1px solid var(--trait);
border-radius:12px;padding:18px;margin-bottom:10px}
.acces .ligne{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.acces .cle{color:var(--gris);font-size:12px;text-transform:uppercase;letter-spacing:.8px}
.acces .val{font-size:21px;font-weight:700;word-break:break-word;text-align:right}
.acces .wifi .val{font-size:26px;color:var(--bleu)}
.mdp{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:22px;letter-spacing:2px;
background:#0c1220;border:1px dashed var(--trait);border-radius:8px;padding:10px 14px;
display:inline-block;user-select:all;word-break:break-all}
button.copier{width:auto;margin:0;padding:9px 14px;font-size:14px}
.maj{color:var(--gris);font-size:12px;margin:4px 0 18px}
.maj b{color:var(--vert);font-weight:600}
.indice{display:none;color:var(--gris);font-size:12px;margin:-4px 0 8px}
@media (max-width:560px){
  .indice{display:block}
  main{padding:14px}h1{font-size:15px}h2{font-size:13px;margin:20px 0 8px}
  th,td{padding:8px 9px;font-size:13px}.acces{padding:14px}.acces .val{font-size:18px;text-align:left}
  .acces .wifi .val{font-size:22px}.mdp{font-size:19px;letter-spacing:1px}
  .barre .bouton{flex:1 1 100%;text-align:center}
  footer{font-size:11px;padding:16px 14px}
}
.carreau{background:var(--carte);border:1px solid var(--trait);border-radius:12px;padding:14px 16px}
.carreau span{display:block;color:var(--gris);font-size:11px;text-transform:uppercase;
letter-spacing:.7px;margin-bottom:6px}
.carreau b{font-size:19px;font-variant-numeric:tabular-nums;word-break:break-word}
.carreau small{display:block;color:var(--gris);font-size:12px;margin-top:2px}
@media print{.barre,header a{display:none}body{background:#fff;color:#111}
header{border:none}.carreau,table{border-color:#ccc;background:#fff}}
@media print{.carreau b,table td,table th{color:#111}}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;border:1px solid var(--trait)}
.login{max-width:360px;margin:12vh auto;background:var(--carte);border:1px solid var(--trait);
border-radius:12px;padding:26px}
.liste-services{display:grid;gap:10px;margin-bottom:8px}
.lien-service{display:flex;justify-content:space-between;align-items:center;gap:14px;
background:var(--carte);border:1px solid var(--trait);border-radius:12px;padding:16px;
color:var(--texte);text-decoration:none}
.lien-service:hover{border-color:var(--bleu);text-decoration:none}
.lien-service .nom{font-size:18px;font-weight:700;display:block}
.lien-service .url{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;
color:var(--bleu)}
.lien-service .info{color:var(--gris);font-size:12px;text-align:right;white-space:nowrap}
.crud{display:grid;gap:12px;background:var(--carte);border:1px solid var(--trait);
border-radius:12px;padding:16px;margin-bottom:10px}
.crud .rangee{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:12px}
.form-fiche .rangee{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:12px}
.crud label,.form-fiche label{display:block;color:var(--gris);font-size:12px;
text-transform:uppercase;letter-spacing:.6px}
.form-fiche input{width:100%;margin-top:4px}
.crud .actions{display:flex;gap:10px;flex-wrap:wrap}
.crud .actions button{width:auto;flex:1 1 auto;min-width:140px;margin:0}
.btn-danger{background:var(--rouge);color:#fff}
.recherche{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.recherche input{flex:1 1 240px}
.recherche button{width:auto;padding:11px 18px;margin:0}
.flash{background:#12281a;border:1px solid var(--vert);color:#a7f3c0;padding:11px 14px;
border-radius:8px;margin-bottom:14px;display:flex;justify-content:space-between;gap:12px;
flex-wrap:wrap;align-items:center;font-size:14px}
.flash.err{background:#2b1414;border-color:var(--rouge);color:#fca5a5}
.flash form{display:inline}
.flash button{width:auto;margin:0;padding:7px 12px;font-size:13px;background:#2b3346;color:#fff}
.pill.ok{color:#86efac;border-color:#166534;background:#0f2a18}
.pill.warn{color:#fde68a;border-color:#78350f;background:#2a1f0b}
.pill.na{color:var(--gris)}
.garantie{background:var(--carte);border:1px solid var(--trait);border-radius:12px;
padding:16px;margin-bottom:10px}
.garantie b{display:block;font-size:15px;margin-bottom:5px}
.garantie span{color:#cbd5e1;font-size:14px;line-height:1.55}
.risque td{vertical-align:top}
.risque .nom{font-weight:700;display:block}
.risque .pourquoi{color:var(--gris);font-size:12px;display:block;margin-top:3px}
.risque .verif{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;
color:#a5b4fc;word-break:break-word}
.legende{color:var(--gris);font-size:13px;margin:6px 0 16px}
.liste-fiche{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:5px;color:#cbd5e1;
font-size:13px;line-height:1.5}
.acces.fiche .ligne{display:grid;grid-template-columns:150px 1fr;gap:14px;align-items:start}
.acces.fiche .val{text-align:left}
@media (max-width:560px){.acces.fiche .ligne{grid-template-columns:1fr}}
input,button{width:100%;padding:11px 12px;border-radius:8px;border:1px solid var(--trait);
background:#0c1220;color:var(--texte);font-size:15px;margin-top:10px}
button{background:var(--bleu);color:#04121c;font-weight:700;border:none;cursor:pointer}
button:hover{filter:brightness(1.08)}
.err{color:var(--rouge);margin-top:10px;font-size:13px}
.fait{color:#86efac;margin-top:10px;font-size:13px}
.identite{color:#e2e8f0;font-size:15px;margin:0 0 10px}
footer{color:var(--gris);font-size:12px;padding:22px 24px;text-align:center;
overflow-wrap:anywhere}
"""


def _page(titre: str, corps: str, connecte: bool = True, entete: str = "📶 WifiBot — Administration",
          pied: bool = True, demarrer: str = "") -> bytes:
    liens = []
    if connecte:
        liens.append('<a href="/logout">Sortir</a>')
        liens.append('<a href="/">Tableau de bord</a>')
    suffixe = (" · " + " · ".join(liens)) if liens else ""
    horloge = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    # le pied de page nomme la base et le service : jamais sur une page anonyme
    bas = (f"<footer>Données : {html.escape(str(DB_CLIENT))} · service "
           f"{html.escape(MONITOR_URL)}</footer>" if pied and connecte else "")
    # application installable : le lien de service garde sa page comme point de depart
    manifeste_lien = "/manifest.webmanifest" + (f"?demarrer={quote(demarrer, safe='')}" if demarrer else "")
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1020">
<link rel="manifest" href="{html.escape(manifeste_lien)}">
<link rel="apple-touch-icon" href="/icone-192.png">
<title>{html.escape(titre)}</title><style>{STYLE}</style></head><body>
<header><h1>{html.escape(entete)}</h1>
<div class="horloge">🕓 <span id="horloge">{horloge}</span>{suffixe}</div></header>
<main>{corps}</main>
{bas}
<script>
function imprimer_page(bouton) {{
  // Dans un navigateur integre (Telegram) javascript: et window.print n'existent pas :
  // le PDF de la page est alors la seule sortie qui marche.
  var pdf = bouton ? bouton.getAttribute('data-pdf') : '';
  var webview = (typeof window.TelegramWebviewProxy !== 'undefined') ||
                (typeof window.print !== 'function');
  if (webview && pdf) {{ window.location.href = pdf; return; }}
  try {{
    if (typeof window.print === 'function') {{ window.print(); return; }}
  }} catch (e) {{}}
  if (pdf) {{ window.location.href = pdf; return; }}
  alert("Impression indisponible dans ce navigateur : ouvre la page dans Chrome.");
}}
(function () {{
  var cible = document.getElementById('horloge');
  function tic() {{
    var d = new Date();
    var p = function (n) {{ return (n < 10 ? '0' : '') + n; }};
    cible.textContent = p(d.getDate()) + '/' + p(d.getMonth() + 1) + '/' + d.getFullYear() + ' ' +
                        p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }}
  tic(); setInterval(tic, 1000);
  // application installable : le service worker ne met rien en cache (pages toujours fraiches)
  if ('serviceWorker' in navigator) {{
    navigator.serviceWorker.register('/sw.js').catch(function () {{}});
  }}
}})();
</script>
</body></html>""".encode()


def bouton_imprimer(pdf: str = "") -> str:
    """Bouton d'impression qui marche AUSSI dans le navigateur integre de Telegram.

    `href="javascript:window.print()"` ne fait RIEN dans la WebView de Telegram (les URL
    javascript: y sont bloquees, window.print n'y existe pas) : le bouton paraissait mort.
    On passe par `imprimer_page()`, qui tente l'impression puis retombe sur le PDF, seule
    voie disponible partout. `pdf` = adresse du PDF de la meme page (facultative).
    """
    attribut = f' data-pdf="{html.escape(pdf)}"' if pdf else ""
    return ('<button type="button" class="bouton" onclick="imprimer_page(this)"'
            f'{attribut}>🖨️ Imprimer</button>')


def page_login(erreur: str = "") -> bytes:
    corps = f"""<div class="login"><h2 style="margin-top:0">Connexion</h2>
<form method="post" action="/login">
<input type="password" name="mot_de_passe" placeholder="Mot de passe administrateur"
autocomplete="current-password" autofocus required>
<button type="submit">Entrer</button></form>
{f'<p class="err">{html.escape(erreur)}</p>' if erreur else ''}
<p style="color:#94a3b8;font-size:13px;margin-top:14px">5 essais ratés = blocage temporaire de
l'adresse IP, journalisé.</p></div>"""
    return _page("Connexion", corps, connecte=False)


def donnees_client(nom: str) -> dict:
    """Tout ce qui est autorise cote client, en un seul endroit (HTML et PDF)."""
    fiche = core.fiche_vendeur(DB_CLIENT, nom)
    ventes = core.ventes_periodes(DB_CLIENT, nom)
    verse30 = core.versements_periode(DB_CLIENT, nom, 30)
    petit_nom = f"{fiche['civilite_longue']} {fiche['nom']} {fiche['prenom']}".strip()
    return {
        "nom": fiche["nom"],
        "fiche": fiche,
        "civilite": fiche["civilite_longue"],
        "petit_nom": petit_nom,
        "wifi": fiche["wifi"] or BOT_LABEL,
        "zone": fiche["zone"],
        "tablette": fiche["tablette"],
        "mot_de_passe": fiche["mot_de_passe"],
        "mdp_maj_le": fiche["mdp_maj_le"],
        "etiquette": core.libelle(fiche["wifi"] or BOT_LABEL, fiche["zone"],
                                  fiche["nom"], fiche["prenom"]),
        "tarifs": core.tarifs(DB_CLIENT),
        "ventes": ventes,
        "verse30": verse30,
        "verse_total": fiche["total_verse"],
        "dette": fiche["dette"],
        "vendu30": ventes["mois"]["montant"],
        "manque30": max(0.0, ventes["mois"]["montant"] - verse30),
        "tickets": core.derniers_tickets(DB_CLIENT, nom, 12),
        "actifs": core.vendeurs_actifs(DB_CLIENT),
        "code": core.code_acces(DB_CLIENT, nom),
    }


def empreinte_client(d: dict) -> str:
    """Empreinte de ce qui est affiche : le navigateur recharge des qu'elle change."""
    matiere = json.dumps({
        "wifi": d["wifi"], "zone": d["zone"], "tablette": d["tablette"],
        "mot_de_passe": d["mot_de_passe"], "mdp_maj_le": d["mdp_maj_le"],
        "civilite": d["civilite"], "vendeur": d["fiche"]["nom"],
        "prenom": d["fiche"].get("prenom"), "telephone": d["fiche"].get("telephone"),
        "email": d["fiche"].get("email"),
        "tickets": [t["code"] for t in d["tickets"]],
        "ventes": d["ventes"], "dette": d["dette"], "verse30": d["verse30"],
        "tarifs": d["tarifs"],
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(matiere.encode()).hexdigest()[:12]


def lignes_rapport(d: dict) -> list[str]:
    """Version texte du rapport client : sert au PDF."""
    v, f = d["ventes"], d["fiche"]
    lignes = [
        f"Wi-Fi          : {d['wifi']}",
        f"Zone           : {d['zone'] or '-'}",
        f"Vendeur        : {f['nom']} {f['prenom']}",
        f"Client         : {d['petit_nom']}",
        f"Tablette       : {d['tablette'] or '-'}",
        f"Mot de passe   : {d['mot_de_passe'] or '-'}",
        f"Telephone      : {f['telephone'] or '-'}",
        f"E-mail         : {f['email'] or '-'}",
        "",
        "IDENTITE TECHNIQUE",
        f"Identifiant    : {d['etiquette']}",
        "",
        "VENTES",
        f"1 jour         : {v['jour']['tickets']} ticket(s) - {v['jour']['montant']:.0f} F",
        f"7 jours        : {v['semaine']['tickets']} ticket(s) - {v['semaine']['montant']:.0f} F",
        f"30 jours       : {v['mois']['tickets']} ticket(s) - {v['mois']['montant']:.0f} F",
        "",
        "ARGENT",
        f"Montant vendu 30 j : {d['vendu30']:.0f} F",
        f"Montant verse 30 j : {d['verse30']:.0f} F",
        f"Total verse        : {d['verse_total']:.0f} F",
        f"Reste a verser     : {d['dette']:.0f} F",
        f"Manque sur 30 j    : {d['manque30']:.0f} F",
        "",
        "TARIFS",
    ]
    lignes += [f"{t['coupure']} F".ljust(12) + f": {t['duree']}" for t in d["tarifs"]]
    lignes += ["", "DERNIERS TICKETS"]
    if d["tickets"]:
        lignes += [f"{t['code']}  {t['coupure']} F  {t['duree']}  {t['heure']}" for t in d["tickets"]]
    else:
        lignes.append("Aucun ticket emis.")
    lignes += ["", f"Document genere le {datetime.now().strftime('%d/%m/%Y a %H:%M')}",
               "Lecture seule : aucune modification possible depuis cet espace."]
    return lignes


def lignes_rapport_service(s: dict) -> list[str]:
    v = s["ventes"]
    lignes = [
        f"Service        : {s['wifi']}",
        f"Zone           : {s['zone'] or '-'}",
        f"Vendeurs       : {len(s['vendeurs'])}",
        "",
        "VENTES DU SERVICE",
        f"1 jour         : {v['jour']['tickets']} ticket(s) - {v['jour']['montant']:.0f} F",
        f"7 jours        : {v['semaine']['tickets']} ticket(s) - {v['semaine']['montant']:.0f} F",
        f"30 jours       : {v['mois']['tickets']} ticket(s) - {v['mois']['montant']:.0f} F",
        "",
        "ARGENT",
        f"Montant vendu 30 j : {s['vendu30']:.0f} F",
        f"Montant verse 30 j : {s['verse30']:.0f} F",
        f"Reste a verser     : {s['dette']:.0f} F",
        f"Manque sur 30 j    : {s['manque30']:.0f} F",
        "",
        "DETAIL PAR VENDEUR",
    ]
    for x in s["vendeurs"]:
        lignes.append(f"{x['numero']} {x['nom']} {x['prenom']}".strip())
        lignes.append(f"    aujourd'hui {x['ventes']['jour']['tickets']} ticket(s), "
                      f"7 j {x['ventes']['semaine']['tickets']}, "
                      f"30 j {x['ventes']['mois']['tickets']} - dette {x['dette']:.0f} F")
    lignes += ["", f"Document genere le {datetime.now().strftime('%d/%m/%Y a %H:%M')}",
               "Lecture seule : aucune modification possible depuis cet espace."]
    return lignes


def identite_client(nom_wifi: str) -> str:
    """Ligne d'identite du client (civilite + nom + prenom), vide si non renseignee.

    La fiche client est celle du Wi-Fi du service : c'est la seule cle commune entre
    un service et sa fiche. Sans civilite en base, rien ne s'affiche (pas de tiret).
    """
    fiche = core.client_wifi(DB_CLIENT, nom_wifi or "") or {}
    texte = " ".join(x.strip() for x in (core.civilite_courte(fiche.get("civilite")),
                                         fiche.get("nom_client"),
                                         fiche.get("prenom_client")) if (x or "").strip())
    return f'<p class="identite">{html.escape(texte)}</p>' if texte else ""


def page_vendeurs_service(s: dict, retour: str = "", connecte: bool = False) -> bytes:
    """Annuaire des vendeurs d'un service : noms, coordonnées, date d'ajout.

    Même contenu pour les deux entrées du client : le lien jeton /s/<code> et la page
    /service/<slug> ouverte par session. Aucune tablette, aucun mot de passe : ils
    restent sur la fiche personnelle de chaque vendeur (/client/<code>).
    """
    ordonnes = sorted(s["vendeurs"],
                      key=lambda x: (core.slugifier(x["nom"], 32), str(x["numero"])))
    lignes = ""
    for rang, x in enumerate(ordonnes, start=1):
        tel = (x.get("telephone") or "").strip()
        courriel = (x.get("email") or "").strip()
        tel_cellule = (f'<a href="tel:{html.escape(re.sub(r"[^0-9+]", "", tel))}">'
                       f'{html.escape(tel)}</a>' if tel else "—")
        mail_cellule = (f'<a href="mailto:{html.escape(courriel)}">{html.escape(courriel)}</a>'
                        if courriel else "—")
        lignes += (f'<tr><td>{rang}</td>'
                   f'<td class="num">{html.escape(str(x["numero"]))}</td>'
                   f'<td><b>{html.escape(x["nom"])}</b></td>'
                   f'<td>{html.escape(x.get("prenom") or "—")}</td>'
                   f'<td>{html.escape(core.civilite_courte(x.get("civilite")) or "—")}</td>'
                   f'<td>{tel_cellule}</td>'
                   f'<td>{mail_cellule}</td>'
                   f'<td>{html.escape(x.get("cree_le") or "—")}</td></tr>')
    retour_lien = (f'<p><a class="bouton" href="{html.escape(retour)}">⬅️ Mon service</a></p>'
                   if retour else "")
    corps = f"""
{retour_lien}
<h2>Mes vendeurs — {html.escape(s['wifi'] or '—')} · {html.escape(s['zone'] or '—')}</h2>
<p class="maj">{len(ordonnes)} vendeur(s) enregistré(s) · triés par nom · coordonnées et date d'ajout</p>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>N°</th><th>Identifiant</th><th>Nom</th><th>Prénom</th>
<th>Civilité</th><th>Téléphone</th><th>E-mail</th><th>Ajouté le</th></tr>
{(lignes or '<tr><td colspan="8">Aucun vendeur enregistré dans ce service.</td></tr>')}
</table></div>
<p style="color:#94a3b8;font-size:13px;margin-top:22px">
Lecture seule : ni mot de passe ni numéro de tablette n'apparaissent ici — ils restent sur la
page personnelle de chaque vendeur.</p>"""
    return _page(f"Mes vendeurs — {s['libelle']}", corps,
                 connecte=connecte, entete=f"👥 Vendeurs — {s['libelle'] or 'Mon service'}",
                 pied=False, demarrer=f"/s/{s['code']}")


def page_service(s: dict) -> bytes:
    """Plateforme d'un client : tout son service (Wi-Fi + zone) et ses vendeurs."""
    v = s["ventes"]
    cartes = "".join(
        f'<div class="carreau"><span>{libelle}</span><b>{v[cle]["tickets"]}</b>'
        f'<small>{v[cle]["montant"]:,.0f} F</small></div>'
        for cle, libelle in (("jour", "1 jour"), ("semaine", "7 jours"), ("mois", "30 jours")))
    argent = (
        f'<div class="carreau"><span>Montant vendu 30 j</span><b>{s["vendu30"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Montant versé 30 j</span><b>{s["verse30"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Reste à verser</span><b>{s["dette"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Manque sur 30 j</span><b>{s["manque30"]:,.0f} F</b></div>')
    lignes = "".join(
        f"<tr><td class='num'>{html.escape(x['numero'])}</td>"
        f"<td><b>{html.escape(x['nom'])}</b> {html.escape(x['prenom'] or '')}</td>"
        f"<td>{html.escape(core.civilite_courte(x.get('civilite')) or '—')}</td>"
        f"<td>{x['ventes']['jour']['tickets']} / {x['ventes']['semaine']['tickets']} / "
        f"{x['ventes']['mois']['tickets']}</td>"
        f"<td>{x['dette']:,.0f} F</td></tr>" for x in s["vendeurs"]
    ) or "<tr><td colspan='5'>Aucun vendeur rattaché.</td></tr>"

    corps = f"""
<div class="barre">
  <a class="bouton" href="/s/{html.escape(s['code'])}/vendeurs">👥 Mes vendeurs</a>
  <a class="bouton" href="/mes-tickets">🎟 Mes tickets</a>
  {bouton_imprimer(f"/s/{s['code']}/pdf")}
  <a class="bouton" href="/s/{html.escape(s['code'])}/pdf">📄 Télécharger / Sauvegarder en PDF</a>
  {f'<a class="bouton" href="/vitrine/{html.escape(s["slug"])}">🌐 Voir la vitrine</a>'
   if (VITRINE_DIR / f"{s['slug']}.html").exists() else ''}
</div>

<h2>Mon service</h2>
{identite_client(s['wifi'])}
<div class="carreaux">
  <div class="carreau"><span>Service</span><b>{html.escape(s['wifi'] or '—')}</b></div>
  <div class="carreau"><span>Zone</span><b>{html.escape(s['zone'] or '—')}</b></div>
  <div class="carreau"><span>Vendeurs</span><b>{len(s['vendeurs'])}</b></div>
  <div class="carreau"><span>Tickets (total)</span><b>{s['tickets']}</b></div>
</div>

<h2>Ventes du service</h2>
<div class="carreaux">{cartes}</div>

<h2>Argent</h2>
<div class="carreaux">{argent}</div>

<h2>Mes vendeurs</h2>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>N°</th><th>Vendeur</th><th>Civilité</th><th>Tickets 1 j / 7 j / 30 j</th>
<th>Solde</th></tr>{lignes}</table></div>

<p style="color:#94a3b8;font-size:13px;margin-top:22px">
Lecture seule : aucune modification n'est possible depuis cette page.</p>
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page(f"Mon service — {s['libelle']}", corps, connecte=False,
                 entete=f"📶 {s['libelle'] or 'Mon service'}", pied=False,
                 demarrer=f"/s/{s['code']}")


def _flash(texte: str, erreur: bool = False, bouton: str = "") -> str:
    """Bandeau de message. Le texte est TOUJOURS echappe : il vient souvent de l'URL.

    Sans cela, `/client/login?...&err=<script>` reflechissait le parametre tel quel. Les
    messages sont du texte, jamais du HTML ; les liens passent par `bouton` (interne).
    """
    if not texte:
        return ""
    return (f'<div class="flash{" err" if erreur else ""}">'
            f'<span>{html.escape(str(texte))}</span>{bouton}</div>')


def page_portail_client(client: dict, connecte: bool = False) -> bytes:
    """Ecran 1 : uniquement les services du client, chacun lien vers sa page.

    Aucun identifiant, aucun mot de passe, aucune tablette : ces informations
    vivent sur la page personnelle de chaque vendeur (/client/<CODE>).
    """
    lignes = "".join(
        f'<a class="lien-service" href="/service/{html.escape(s["slug"])}">'
        f'<span><span class="nom">{html.escape(s["zone"] or s["wifi"] or "Service")}</span>'
        f'<span class="url">/service/{html.escape(s["slug"])}</span></span>'
        f'<span class="info">{len(s["vendeurs"])} vendeur(s)<br>'
        f'{s["ventes"]["mois"]["tickets"]} ticket(s) sur 30 j</span></a>'
        for s in client["services"]) or '<p style="color:#94a3b8">Aucun service rattaché.</p>'
    identite = " ".join(x for x in (core.civilite_courte(client.get("civilite")),
                                    client.get("nom_client"),
                                    client.get("prenom_client")) if x).strip()
    zone = (client.get("ville") or "").strip()
    bloc_identite = ""
    if identite or zone:
        bloc_identite = (f'<p class="identite">{html.escape(identite)}'
                         + (f' · {html.escape(zone)}' if zone else '') + '</p>')
    corps = f"""
{bloc_identite}
<h2>Mes services</h2>
<div class="liste-services">{lignes}</div>
<p><a class="bouton" href="/client/{html.escape(client['slug'])}/securite">🔒 Sécurité de vos données</a></p>
<p style="color:#94a3b8;font-size:13px;margin-top:18px">
Chaque service ouvre sa propre page. Aucun mot de passe ni numéro de tablette n'apparaît ici :
ils restent sur la page personnelle de chaque vendeur.</p>"""
    return _page(f"Portail {client['wifi']}", corps, connecte=connecte,
                 entete=f"📶 {client['wifi']} — Portail client", pied=False)


def page_service_web(service: dict, connecte: bool, flash: str = "", erreur: bool = False,
                     motif: str = "", resultats: list[dict] | None = None,
                     bouton_flash: str = "", modif: dict | None = None) -> bytes:
    """Ecran 2 : page du service. CRUD vendeurs (session) et recherche directe."""
    slug = html.escape(service["slug"])
    v = service["ventes"]
    client_slug = html.escape(core.slug_client(service["wifi"]))
    resume = (
        f'<div class="carreaux">'
        f'<div class="carreau"><span>Vendeurs</span><b>{len(service["vendeurs"])}</b></div>'
        f'<div class="carreau"><span>Tickets jour</span><b>{v["jour"]["tickets"]}</b>'
        f'<small>{v["jour"]["montant"]:,.0f} F</small></div>'
        f'<div class="carreau"><span>Tickets 7 jours</span><b>{v["semaine"]["tickets"]}</b>'
        f'<small>{v["semaine"]["montant"]:,.0f} F</small></div>'
        f'<div class="carreau"><span>Tickets 30 jours</span><b>{v["mois"]["tickets"]}</b>'
        f'<small>{v["mois"]["montant"]:,.0f} F</small></div></div>')
    fen = core.totaux_service(DB_CLIENT, service, (2, 5, 7, 30))
    argent = (
        '<div class="carreaux">'
        + "".join(
            f'<div class="carreau"><span>Total vendu ({lib})</span>'
            f'<b>{fen[j]["vendu"]:,.0f} F</b>'
            f'<small>{fen[j]["tickets"]} ticket(s)</small></div>'
            for j, lib in ((2, "2 jours"), (5, "5 jours"), (30, "30 jours")))
        + "".join(
            f'<div class="carreau"><span>Total avancé ({lib})</span>'
            f'<b>{fen[j]["avance"]:,.0f} F</b></div>'
            for j, lib in ((2, "2 jours"), (5, "5 jours"), (30, "30 jours")))
        + "".join(
            f'<div class="carreau"><span>Total manquant ({lib})</span>'
            f'<b>{fen[j]["manquant"]:,.0f} F</b></div>'
            for j, lib in ((2, "2 jours"), (7, "7 jours"), (30, "1 mois / 30 jours")))
        + '</div>'
        '<p class="maj" style="margin:.4rem 0 1rem">Manquant = Total vendu − Total avancé '
        'sur la même fenêtre. Avancé = versements enregistrés sur la fenêtre.</p>')
    lien_client = f"{PORTAL_URL}/s/{service['code']}"
    bloc_lien = (
        '<div class="carte-lien">'
        f'<p>🔗 <b>Lien à envoyer au client</b><br><code>{html.escape(lien_client)}</code></p>'
        f'<p class="maj" style="margin:.4rem 0 0">Lecture seule, limité à '
        f'{html.escape(service["wifi"])} · {html.escape(service["zone"] or "toutes zones")}. '
        'Aucun autre service, aucun identifiant de vendeur n\'apparaît.</p></div>')

    if connecte:
        valeurs = modif or {}
        def val(champ: str) -> str:
            return html.escape(str(valeurs.get(champ) or ""))
        lecture = " readonly" if modif else ""
        if modif:
            boutons = (f'<button name="action" value="sauvegarder">💾 Modifier</button>'
                       f'<a class="bouton" href="/service/{slug}">➕ Nouveau vendeur</a>')
        else:
            boutons = ('<button name="action" value="enregistrer">➕ Enregistrer</button>'
                       '<button name="action" value="sauvegarder">💾 Mettre à jour</button>'
                       '<button name="action" value="supprimer" class="btn-danger">🗑 Supprimer</button>')
        titre_form = (f"Modifier {val('nom')}" if modif else "actions rapides")
        gestion = f"""
<h2>Vendeurs — {titre_form}</h2>
<form class="crud" method="post" action="/service/{slug}">
  <div class="rangee">
    <label>Nom du vendeur<input name="nom" value="{val('nom')}" placeholder="KOUAME" required{lecture}></label>
    <label>Prénom<input name="prenom" value="{val('prenom')}" placeholder="Alain"></label>
    <label>Téléphone<input name="telephone" value="{val('telephone')}" placeholder="0707070707"></label>
    <label>E-mail<input name="email" type="email" value="{val('email')}" placeholder="nom@exemple.com"></label>
    <label>Numéro de tablette<input name="tablette" value="{val('tablette')}" placeholder="TAB-014"></label>
  </div>
  <div class="actions">{boutons}</div>
  <p class="maj" style="margin:0">Enregistrer crée la fiche dans ce service.
  Modifier (ou Mettre à jour) écrit sur la fiche qui porte ce nom, sans doublon.
  Supprimer la désactive tout de suite (un bouton Rétablir apparaît juste après).</p>
</form>

<h2>Nom des vendeurs</h2>
<form class="recherche" method="get" action="/service/{slug}">
  <input name="q" value="{html.escape(motif)}" placeholder="Quel vendeur voulez-vous chercher ?">
  <button type="submit">🔎 Ouvrir la fiche</button>
</form>"""
    else:
        gestion = ('<h2>Vendeurs</h2><p style="color:#94a3b8;font-size:13px">La gestion des '
                   'vendeurs (créer, modifier, supprimer, rechercher) est réservée à '
                   'l\'administration. <a href="/">Se connecter</a>.</p>')

    if connecte and motif:
        resultats = resultats or []
        if len(resultats) == 1:
            pass    # la redirection a deja eu lieu cote serveur
        elif resultats:
            lien = "".join(
                f'<a class="lien-service" href="/vendeur/{html.escape(x["numero"])}">'
                f'<span><span class="nom">{html.escape(x["nom"])} {html.escape(x.get("prenom") or "")}</span>'
                f'<span class="url">/vendeur/{html.escape(x["numero"])}</span></span>'
                f'<span class="info">→</span></a>' for x in resultats)
            gestion += f'<div class="liste-services">{lien}</div>'
        else:
            gestion += _flash(f"Aucun vendeur ne correspond à « {motif} » dans ce "
                              f"service.", erreur=True)

    lignes_vendeurs = "".join(
        f'<tr><td class="num">{html.escape(x["numero"])}</td>'
        f'<td><a href="/vendeur/{html.escape(x["numero"])}"><b>{html.escape(x["nom"])}</b></a> '
        f'<a href="/service/{slug}?modifier={html.escape(x["nom"])}" title="Modifier cette fiche">✏️</a> '
        f'{html.escape(x.get("prenom") or "")}</td>'
        f'<td>{html.escape(x.get("tablette") or "—")}</td>'
        f'<td>{x["ventes"]["jour"]["tickets"]} / {x["ventes"]["semaine"]["tickets"]} / '
        f'{x["ventes"]["mois"]["tickets"]}</td>'
        f'<td>{x["dette"]:,.0f} F</td></tr>'
        for x in service["vendeurs"]) or "<tr><td colspan='5'>Aucun vendeur dans ce service.</td></tr>"

    if connecte:
        bloc_vendeurs = f"""
<h2>Vendeurs du service</h2>
<p><a class="bouton" href="/service/{slug}/vendeurs">👥 Mes vendeurs —
coordonnées et dates d'ajout</a></p>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>N°</th><th>Vendeur</th><th>Tablette</th>
<th>Tickets 1 j / 7 j / 30 j</th><th>Solde</th></tr>{lignes_vendeurs}</table></div>"""
    else:
        # l'adresse d'un service est devinable : sans session, aucun nom de vendeur
        bloc_vendeurs = ""

    corps = f"""
<p><a href="/client/{client_slug}">⬅️ Portail {html.escape(service["wifi"])}</a></p>
{_flash(flash, erreur, bouton_flash)}
<h2>Service {html.escape(service["zone"] or service["wifi"])}</h2>
{identite_client(service["wifi"])}
<p class="mono">/service/{html.escape(service["slug"])}</p>
{resume}
{argent}
{bloc_lien}
{(f'<p><a class="bouton" href="/vitrine/{slug}">🌐 Voir la vitrine publique</a> '
  f'<span class="maj">page générée pour ce service</span></p>')
 if (VITRINE_DIR / f"{service['slug']}.html").exists() else ''}
{gestion}
{bloc_vendeurs}
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page(f"Service {service['zone'] or service['wifi']}", corps, connecte=connecte,
                 entete=f"📶 {service['wifi']} — {service['zone'] or 'service'}", pied=connecte)


def page_securite(connecte: bool = True) -> bytes:
    """Referentiel des 34 risques, avec le statut reel de WifiBot pour chacun."""
    r = securite.resume()
    classes = {"couvert": "ok", "partiel": "warn", "sans_objet": "na"}
    cartes = (
        f'<div class="carreaux">'
        f'<div class="carreau"><span>Référentiel</span><b>{r["total"]}</b></div>'
        f'<div class="carreau"><span>Couverts</span><b class="on">{r["couvert"]}</b></div>'
        f'<div class="carreau"><span>Partiels</span>'
        f'<b style="color:var(--or)">{r["partiel"]}</b></div>'
        f'<div class="carreau"><span>Sans objet</span><b>{r["sans_objet"]}</b></div></div>')

    blocs = ""
    for _cle, libelle, risques in securite.par_famille():
        lignes = "".join(
            f'<tr class="risque"><td class="num">{x["n"]}</td>'
            f'<td><span class="nom">{html.escape(x["nom"])}</span>'
            f'<span class="pourquoi">{html.escape(x["pourquoi"])}</span></td>'
            f'<td><span class="pill {classes[x["statut"]]}">'
            f'{html.escape(securite.STATUTS[x["statut"]])}</span></td>'
            f'<td>{html.escape(x["chez_nous"])}</td>'
            f'<td><span class="verif">{html.escape(x["verifier"])}</span></td></tr>'
            for x in risques)
        blocs += (f'<h2>{html.escape(libelle)}</h2>'
                  f'<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>'
                  f'<div class="tableau"><table><tr><th>#</th><th>Vulnérabilité</th>'
                  f'<th>Chez nous</th><th>Défense appliquée / écart</th><th>Comment vérifier</th>'
                  f'</tr>{lignes}</table></div>')

    corps = f"""
{cartes}
<p class="legende">Référentiel « vulnérabilités des agents IA » (34 lignes) confronté au code
réel. WifiBot n'embarque aucun modèle de langage : les lignes marquées <b>sans objet</b>
visent des briques qui n'existent pas ici (prompt, RAG, mémoire conversationnelle, outils
LLM). Les autres sont vérifiables par un test ou une commande.</p>
{blocs}
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page("Sécurité — référentiel", corps, connecte=connecte)


def page_securite_client(client: dict, connecte: bool = False) -> bytes:
    """Ce que le client doit retenir, sans détail technique exploitable."""
    r = securite.resume()
    cartes = "".join(f'<div class="garantie"><b>{html.escape(titre)}</b>'
                     f'<span>{html.escape(detail)}</span></div>'
                     for titre, detail in securite.GARANTIES)
    corps = f"""
<p><a href="/client/{html.escape(client['slug'])}">⬅️ Portail {html.escape(client['wifi'])}</a></p>
<h2>Sécurité de vos données</h2>
{cartes}
<p class="legende">Le portail a été confronté aux {r['total']} risques du référentiel
« agents IA ». Aucun modèle d'intelligence artificielle n'est utilisé : {r['sans_objet']} de
ces risques ne concernent pas ce service. Les {r['couvert']} autres sont couverts et
vérifiables par un test. Les {r['partiel']} points restants sont des améliorations en cours,
sans effet sur vos accès.</p>
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page(f"Sécurité — {client['wifi']}", corps, connecte=connecte,
                 entete=f"🔒 {client['wifi']} — sécurité", pied=False)


def page_agent(connecte: bool = True) -> bytes:
    """Fiche « Mon Agent » : capacités réelles, accès, limites, positionnement."""
    import fiche_agent as fa
    ident = fa.IDENTITE
    entete = (
        f'<div class="acces fiche">'
        f'<div class="ligne wifi"><span class="cle">Nom</span>'
        f'<span class="val">{html.escape(ident["nom"])}</span></div>'
        f'<div class="ligne"><span class="cle">Type</span>'
        f'<span class="val" style="font-size:15px">{html.escape(ident["type"])}</span></div>'
        f'<div class="ligne"><span class="cle">Rôle</span>'
        f'<span class="val" style="font-size:15px">{html.escape(ident["role"])}</span></div>'
        f'<div class="ligne"><span class="cle">Utilisateurs</span>'
        f'<span class="val" style="font-size:15px">{html.escape(ident["utilisateurs"])}</span></div>'
        f'<div class="ligne"><span class="cle">Hébergement</span>'
        f'<span class="val" style="font-size:15px">{html.escape(ident["hebergement"])}</span></div>'
        f'</div>')

    briques = ""
    for b in fa.BRIQUES:
        peut = "".join(f'<li>✅ {html.escape(x)}</li>' for x in b["peut"])
        non = "".join(f'<li>⛔ {html.escape(x)}</li>' for x in b["ne_peut_pas"])
        briques += (f'<div class="garantie"><b>{html.escape(b["nom"])} '
                    f'<span class="verif">{html.escape(b["fichier"])}</span></b>'
                    f'<span>{html.escape(b["role"])}</span>'
                    f'<ul class="liste-fiche">{peut}{non}</ul></div>')

    lignes_conn = "".join(
        f'<tr><td><b>{html.escape(c["nom"])}</b></td><td>{html.escape(c["sens"])}</td>'
        f'<td>{html.escape(c["portee"])}</td><td>{html.escape(c["note"])}</td></tr>'
        for c in fa.CONNECTEURS)

    acces = ""
    for a in fa.ACCES:
        peut = "".join(f'<li>✅ {html.escape(x)}</li>' for x in a["peut"])
        non = "".join(f'<li>⛔ {html.escape(x)}</li>' for x in a["ne_peut_pas"])
        acces += (f'<div class="garantie"><b>{html.escape(a["role"])}</b>'
                  f'<span class="verif">{html.escape(a["acces"])}</span>'
                  f'<ul class="liste-fiche">{peut}{non}</ul></div>')

    regles = "".join(f"<li>{html.escape(r)}</li>" for r in fa.REGLES)
    jamais = "".join(f"<li>{html.escape(x)}</li>" for x in fa.JAMAIS)

    tests = "".join(
        f'<tr><td><b>{html.escape(t[0])}</b></td><td>{html.escape(t[1])}</td>'
        f'<td>{html.escape(t[2])}</td></tr>' for t in fa.TESTS)

    classes = {"oui": "ok", "partiel": "warn", "non": "na"}
    position = ""
    for nom, verdict, pourquoi in fa.POSITIONNEMENT:
        cle = "oui" if verdict.startswith("oui") else verdict
        position += (f'<tr><td><b>{html.escape(nom)}</b></td>'
                     f'<td><span class="pill {classes.get(cle, "na")}">'
                     f'{html.escape(verdict)}</span></td>'
                     f'<td>{html.escape(pourquoi)}</td></tr>')

    corps = f"""
<div class="barre">
  <a class="bouton" href="/agent.md">📄 Télécharger la fiche (.md)</a>
  {bouton_imprimer()}
</div>
<h2>Identité</h2>
{entete}

<h2>Briques et pouvoirs</h2>
{briques}

<h2>Connecteurs</h2>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>Connecteur</th><th>Sens</th><th>Portée</th><th>Note</th></tr>
{lignes_conn}</table></div>

<h2>Accès par rôle</h2>
{acces}

<h2>Règles</h2>
<ol style="padding-left:22px;margin:8px 0 0;color:#cbd5e1;font-size:13.5px;line-height:1.6">{regles}</ol>

<h2>Ce que l'agent ne fait jamais</h2>
<ul class="liste-fiche" style="padding-left:20px">{jamais}</ul>

<h2>Tests de conformité</h2>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>Test</th><th>Scénario</th><th>Attendu</th></tr>{tests}</table></div>

<h2>Positionnement par rapport aux archétypes</h2>
<p class="legende">Verdicts donnés à partir des étiquettes citées, faute de disposer du tableau
complet : « oui » seulement si la brique existe réellement dans le code.</p>
<div class="tableau"><table><tr><th>Archétype</th><th>Verdict</th><th>Pourquoi</th></tr>
{position}</table></div>

<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page("Fiche agent", corps, connecte=connecte)


def page_client(d: dict, noms: list[str] | None = None) -> bytes:
    """Plateforme dediee du vendeur : acces en tete, puis les chiffres. Lecture seule."""
    f, v = d["fiche"], d["ventes"]
    mail = (f'<a href="mailto:{html.escape(f["email"])}">{html.escape(f["email"])}</a>'
            if f["email"] else "—")
    cartes_ventes = "".join(
        f'<div class="carreau"><span>{libelle}</span><b>{v[cle]["tickets"]}</b>'
        f'<small>{v[cle]["montant"]:,.0f} F</small></div>'
        for cle, libelle in (("jour", "1 jour"), ("semaine", "7 jours"), ("mois", "30 jours")))
    cartes_argent = (
        f'<div class="carreau"><span>Montant vendu 30 j</span><b>{d["vendu30"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Montant versé 30 j</span><b>{d["verse30"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Reste à verser</span><b>{d["dette"]:,.0f} F</b></div>'
        f'<div class="carreau"><span>Manque sur 30 j</span><b>{d["manque30"]:,.0f} F</b></div>')
    lignes_tickets = "".join(
        f"<tr><td><code>{html.escape(t['code'])}</code></td><td>{t['coupure']} F</td>"
        f"<td>{html.escape(t['duree'])}</td><td>{html.escape(t['heure'])}</td></tr>"
        for t in d["tickets"]) or "<tr><td colspan='4'>Aucun ticket émis.</td></tr>"
    lignes_tarifs = "".join(f"<tr><td>{t['coupure']} F</td><td>{html.escape(t['duree'])}</td></tr>"
                            for t in d["tarifs"]) or "<tr><td colspan='2'>Aucun tarif.</td></tr>"
    mdp_present = bool(d["mot_de_passe"])
    maj_mdp = (f'<div class="maj">Mot de passe défini le <b>{html.escape(d["mdp_maj_le"])}</b>'
               '</div>' if d["mdp_maj_le"] and mdp_present else "")

    corps = f"""
<div class="barre">
  {bouton_imprimer(f"/client/{d['code']}/pdf")}
  <a class="bouton" href="/client/{html.escape(d['code'])}/pdf">📄 Télécharger / Sauvegarder en PDF</a>
</div>

<h2>Mon accès Wi-Fi</h2>
<div class="acces">
  <div class="ligne wifi"><span class="cle">Nom du Wi-Fi</span>
    <span class="val">{html.escape(d['wifi'] or '—')}</span></div>
  <div class="ligne"><span class="cle">Vendeur</span>
    <span class="val">{html.escape(f['nom'])} {html.escape(f.get('prenom') or '')}</span></div>
  <div class="ligne"><span class="cle">Numéro de tablette</span>
    <span class="val">{html.escape(d['tablette'] or '—')}</span></div>
  <div class="ligne"><span class="cle">Mot de passe</span>
    <span class="val"><span class="mdp" id="mdp">{html.escape(d['mot_de_passe'] or '—')}</span></span></div>
  {f'<div class="ligne"><span></span><button type="button" class="copier" '
   f'onclick="copier()">📋 Copier le mot de passe</button></div>' if mdp_present else ''}
</div>
{maj_mdp}

<h2>Identité</h2>
<div class="carreaux">
  <div class="carreau"><span>Civilité</span><b>{html.escape(core.civilite_courte(d['civilite']) or '—')}</b></div>
  <div class="carreau"><span>Zone</span><b>{html.escape(d['zone'] or '—')}</b></div>
  <div class="carreau"><span>Téléphone</span><b>{html.escape(f['telephone'] or '—')}</b></div>
  <div class="carreau"><span>E-mail</span><b>{mail}</b></div>
</div>

<h2>Ventes</h2>
<div class="carreaux">{cartes_ventes}</div>

<h2>Argent</h2>
<div class="carreaux">{cartes_argent}</div>

<h2>Tickets pris</h2>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>Code</th><th>Coupure</th><th>Durée</th><th>Émis le</th></tr>
{lignes_tickets}</table></div>

<h2>Tarifs</h2>
<div class="tableau"><table><tr><th>Coupure</th><th>Durée</th></tr>{lignes_tarifs}</table></div>

<p style="color:#94a3b8;font-size:13px;margin-top:22px">
Lecture seule : aucune modification n'est possible depuis cette page.</p>
<div class="maj" id="maj" data-code="{html.escape(d['code'])}"
     data-empreinte="{html.escape(empreinte_client(d))}">
  🟢 À jour · <span id="vue">--:--:--</span></div>
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>
<script>
function copier() {{
  var el = document.getElementById('mdp'), texte = el.textContent.trim();
  var fin = function () {{
    var b = document.querySelector('.copier'); if (!b) return;
    var avant = b.textContent;
    b.textContent = '✅ Copié';
    setTimeout(function () {{ b.textContent = avant; }}, 1800);
  }};
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(texte).then(fin, function () {{ secours(); }});
  }} else {{
    secours();
  }}
  function secours() {{
    // WebView sans presse-papiers : on selectionne et on DIT que la copie a echoue,
    // plutot que d'afficher « Copie » quand rien n'a ete copie.
    var r = document.createRange(); r.selectNodeContents(el);
    var s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
    var ok = false;
    try {{ ok = document.execCommand('copy'); }} catch (e) {{ ok = false; }}
    if (ok) {{ fin(); return; }}
    var b = document.querySelector('.copier');
    if (b) {{
      var avant = b.textContent;
      b.textContent = '✂️ Sélectionné — copie manuelle';
      setTimeout(function () {{ b.textContent = avant; }}, 2500);
    }}
  }}
}}
(function () {{
  var el = document.getElementById('maj'); if (!el || !window.fetch) return;
  var code = el.dataset.code, empreinte = el.dataset.empreinte;
  function tic() {{
    var s = document.getElementById('vue'); if (!s) return;
    var d = new Date(), p = function (n) {{ return (n < 10 ? '0' : '') + n; }};
    s.textContent = p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }}
  tic(); setInterval(tic, 1000);
  function verifier() {{
    fetch('/client/' + code + '/etat', {{cache: 'no-store'}})
      .then(function (r) {{ return r.ok ? r.json() : null; }})
      .then(function (j) {{
        if (j && j.empreinte && j.empreinte !== empreinte) window.location.reload();
      }})
      .catch(function () {{}});
  }}
  setInterval(verifier, 15000);
  document.addEventListener('visibilitychange', function () {{
    if (!document.hidden) verifier();
  }});
}})();
</script>"""
    return _page(f"Accès {f['nom']} — {d['wifi']}", corps, connecte=False,
                 entete=f"📶 {d['wifi'] or 'Mon service'}", pied=False)


def _lien_vendeur(code: str) -> str:
    return f"https://t.me/{CLIENT_BOT_USERNAME}?start={code}"


def page_client_nouveau(valeurs: dict | None = None, erreur: str = "") -> bytes:
    """Formulaire de creation d'un client (Wi-Fi + zone), gabarit d'un service."""
    v = valeurs or {}

    def val(cle: str) -> str:
        return html.escape(str(v.get(cle) or ""))

    corps = f"""<h2>➕ Nouveau client</h2>
<p class="maj">Un client = un nom de Wi-Fi + sa ville/zone. Il apparaît aussitôt dans
l'arborescence client → service, avec 0 vendeur ; le premier vendeur enregistré remplit
la fiche. Les champs du client sont les mêmes que pour MILLION_WIFI.</p>
<form class="crud" method="post" action="/client/nouveau">
  <div class="rangee">
    <label>Civilité<select name="civilite" required>{options_civilite(v.get('civilite'))}</select></label>
    <label>Nom du client<input name="nom_client" value="{val('nom_client')}"
      placeholder="KOUASSI" maxlength="24"></label>
    <label>Prénom du client<input name="prenom_client" value="{val('prenom_client')}"
      placeholder="Jean" maxlength="16"></label>
  </div>
  <div class="rangee">
    <label>Nom du Wi-Fi<input name="nom_wifi" value="{val('nom_wifi')}"
      placeholder="MILLION_WIFI" required maxlength="24"></label>
    <label>Ville / zone<input name="ville" value="{val('ville')}"
      placeholder="Soubré" required maxlength="30" list="zones-connues"></label>
    <label>Numéro du client<input name="telephone" value="{val('telephone')}"
      placeholder="0704963142" maxlength="20" inputmode="tel"></label>
  </div>
  <datalist id="zones-connues">{options_zones()}</datalist>
  <div class="actions"><button type="submit">✅ Créer le client</button>
  <a class="bouton" href="/dashboard">⬅️ Tableau de bord</a></div>
  {f'<p class="err">{html.escape(erreur)}</p>' if erreur else ''}
</form>
<p class="maj">Le code du service (lien de lecture seule /s/…) est calculé à partir du
Wi-Fi et de la zone, comme pour les autres clients.</p>"""
    return _page("Nouveau client", corps)


def options_civilite(choisie: str = "") -> str:
    """Les trois civilités (Mr / Mme / Mlle), celle de la fiche preselectionnee."""
    voulue = core.normaliser_civilite(choisie)
    options = []
    for valeur, libelle in core.CIVILITES_CHOIX:
        marque = " selected" if valeur == voulue else ""
        options.append(f'<option value="{valeur}"{marque}>{libelle}</option>')
    return "".join(options)


def options_zones() -> str:
    """Datalist : les zones deja connues (villes clients + zones vendeurs)."""
    return "".join(f'<option value="{html.escape(z)}"></option>' for z in core.zones_connues(DB_CLIENT))


def _cle_alpha(texte) -> str:
    """Cle de tri alphabetique insensible aux accents et a la casse."""
    return core.slugifier(str(texte or ""), 40)


def page_annuaire(annuaire: list[dict], sans_client: list[dict] | None = None) -> bytes:
    """Annuaire : clients regroupes par pays puis par ville, avec nom, prenom et numero.

    Chaque client porte ses vendeurs (nom, prenom, numero). Un vendeur dont le Wi-Fi ne
    correspond a aucune fiche client est liste a part : il est a rattacher, pas a deviner.
    """
    def ligne_client(client: dict) -> str:
        nom = " ".join(x for x in (core.civilite_courte(client.get("civilite")) or "",
                                   client.get("nom_client") or "",
                                   client.get("prenom_client") or "") if x).strip() or "—"
        numero = client.get("numero") or ""
        vendeurs = client.get("vendeurs") or []
        liste = "<br>".join(
            "• " + f"{v['nom'] or ''} {v['prenom'] or ''}".strip()
            + (f" · {html.escape(v['telephone'])}" if v.get("telephone") else "")
            + ("" if v.get("actif") else " <small>(inactif)</small>")
            for v in vendeurs) or "<i>aucun vendeur rattaché</i>"
        petite_ligne = f"<br><small>{html.escape(numero)}</small>" if numero else ""
        return (f"<tr><td><b>{html.escape(nom)}</b>{petite_ligne}</td>"
                f"<td><code>{html.escape(client['nom_wifi'])}</code></td>"
                f"<td>{len(vendeurs)}</td><td>{liste}</td></tr>")

    blocs = []
    for pays in annuaire:
        blocs.append(f"<h2>{html.escape(pays['pays'])} — {pays['clients']} client(s), "
                     f"{pays['vendeurs']} vendeur(s) actif(s)</h2>")
        for ville in pays["villes"]:
            lignes = "".join(ligne_client(c) for c in ville["clients"])
            blocs.append(f"<h3>{html.escape(ville['ville'])} — "
                         f"{len(ville['clients'])} client(s)</h3>"
                         "<table><tr><th>Client</th><th>Wi-Fi</th><th>Vendeurs</th>"
                         f"<th>Nom, prénom, numéro des vendeurs</th></tr>{lignes}</table>")
    if not blocs:
        blocs.append("<p>Aucun client déclaré.</p>")
    if sans_client:
        lignes = "".join(
            f"<tr><td><b>{html.escape((v['nom'] or '') + ' ' + (v['prenom'] or '')).strip()}</b></td>"
            f"<td>{html.escape(v.get('telephone') or '—')}</td>"
            f"<td>{html.escape(v.get('zone') or '—')}</td>"
            f"<td><code>{html.escape(v.get('wifi') or 'aucun')}</code></td></tr>"
            for v in sans_client)
        blocs.append("<h2>Vendeurs sans client</h2><table>"
                     "<tr><th>Vendeur</th><th>Téléphone</th><th>Zone</th><th>Wi-Fi</th></tr>"
                     f"{lignes}</table>"
                     "<p style='color:#94a3b8;font-size:13px'>Ces vendeurs sont actifs mais "
                     "aucune fiche client ne porte leur Wi-Fi : ils n'apparaissent donc dans "
                     "aucun regroupement par ville.</p>")
    corps = ("<p class='barre'><a class='bouton' href='/dashboard'>⬅️ Tableau de bord</a>"
             "</p>" + "".join(blocs))
    return _page("Annuaire clients", corps)


def page_routeurs(etats: list[dict], zones: list[str], flash: str = "",
                  erreur: bool = False) -> bytes:
    """Routeurs par zone : etat, dernier battement, et declaration d'un nouveau routeur."""
    lignes = "".join(
        f"<tr><td><b>{html.escape(r['zone'])}</b></td>"
        f"<td>{html.escape(r['hote'] or '—')}:{r['port']}</td>"
        f"<td>{html.escape(r['utilisateur'] or '(global)')}</td>"
        f"<td><b>{html.escape(r['etat'])}</b></td>"
        f"<td>{'—' if r['age_s'] is None else str(r['age_s']) + ' s'}</td>"
        f"<td>{html.escape(r['detail'] or '')}</td>"
        f"<td><form method='post' action='/routeurs' style='margin:0'>"
        f"<input type='hidden' name='zone' value='{html.escape(r['zone'])}'>"
        f"<button name='action' value='supprimer' class='btn-danger'>🗑</button></form></td></tr>"
        for r in etats) or "<tr><td colspan='7'>Aucun routeur déclaré.</td></tr>"
    options = "".join(f"<option value='{html.escape(z)}'>{html.escape(z)}</option>"
                      for z in zones)
    corps = f"""{_flash(flash, erreur)}
<h2>Routeurs par zone</h2>
<table>
<tr><th>Zone</th><th>Hôte</th><th>Utilisateur</th><th>État</th><th>Battement</th>
<th>Détail</th><th></th></tr>{lignes}</table>
<p style="color:#94a3b8;font-size:13px">Le mot de passe RouterOS reste global
(<code>MIKROTIK_PASS</code>) : ce qui change par zone, c'est l'hôte, le port et l'utilisateur.
Sans la clé du routeur (<code>/cle</code> dans le bot de surveillance), aucune connexion n'est
tentée : l'état affiché est VERROUILLE.</p>
<h2>Déclarer ou modifier le routeur d'une zone</h2>
<form class="crud" method="post" action="/routeurs">
  <div class="rangee">
    <label>Zone<select name="zone" required>{options}</select></label>
    <label>Hôte (IP du MikroTik)<input name="hote" required placeholder="10.10.10.1"></label>
    <label>Port<input name="port" type="number" value="8728"></label>
    <label>Utilisateur<input name="utilisateur" placeholder="wifibot"></label>
  </div>
  <button name="action" value="enregistrer">💾 Enregistrer</button>
</form>
<p style="color:#94a3b8;font-size:13px">Côté RouterOS : <code>/ip service enable api-ssl</code>,
<code>/ip service set api-ssl address=&lt;IP du serveur&gt;/32</code>, un utilisateur dédié en
lecture, et jamais l'API ouverte à Internet.</p>"""
    return _page("Routeurs par zone", corps)


def jeton_client(nom_wifi: str) -> str:
    """Jeton de session pour UN client : Wi-Fi + etiquette de session courante.

    L'etiquette vient de `comptes_client.session_tag` et change a chaque mot de passe :
    une reinitialisation (ou une regeneration admin) coupe donc la session ouverte.
    """
    nom = core.normaliser(nom_wifi, 24)
    return jeton(f"client:{nom}:{core.tag_session_client(DB_CLIENT, nom)}")


def session_client(valeur: str) -> tuple[str, str] | None:
    """(Wi-Fi, etiquette) d'un jeton client valide, sinon None. Un jeton admin est refuse."""
    if not jeton_valide(valeur):
        return None
    charge = valeur.rsplit(".", 2)[0]
    if not charge.startswith("client:"):
        return None
    nom, _, etiquette = charge[len("client:"):].partition(":")
    nom = nom.strip()
    return (nom, etiquette.strip()) if nom else None


def wifi_de_session_client(valeur: str) -> str | None:
    """Rend le Wi-Fi porte par un jeton client valide, sinon None (sans l'etiquette)."""
    sess = session_client(valeur)
    return sess[0] if sess else None


def page_client_login(client: dict, creation: bool = False, erreur: str = "",
                      flash: str = "", suite: str = "") -> bytes:
    """Connexion du client a SA plateforme : creation du mot de passe ou saisie."""
    nom = client["nom_wifi"]
    civ = core.civilite_courte(client.get("civilite"))
    identite = " ".join(x for x in (civ, client.get("nom_client"), client.get("prenom_client"))
                        if x).strip() or nom
    if creation:
        titre = "Créer votre mot de passe"
        aide = ("Première connexion : deux choix possibles — garder le mot de passe de votre "
                "routeur MikroTik (ou celui de votre Wi-Fi), ou en créer un nouveau "
                "(8 caractères minimum). Il est le vôtre : personne d'autre ne l'utilise.")
        mdp_wifi = core.mot_de_passe_wifi(DB_CLIENT, nom)
        mdp_routeur = core.mot_de_passe_mikrotik(DB_CLIENT, nom)

        def apercu(valeur: str) -> str:
            return valeur[:2] + "•" * max(0, min(len(valeur) - 2, 6)) if valeur else ""

        options = []
        if mdp_routeur:
            options.append(
                '<label class="choix"><input type="radio" name="source" value="routeur" checked>'
                f' Utiliser le mot de passe de mon routeur MikroTik '
                f'<code>{html.escape(apercu(mdp_routeur))}</code></label>')
        if mdp_wifi:
            coche = "" if mdp_routeur else " checked"
            options.append(
                f'<label class="choix"><input type="radio" name="source" value="wifi"{coche}>'
                f' Utiliser le mot de passe de mon Wi-Fi <code>{html.escape(apercu(mdp_wifi))}</code>'
                '</label>')
        if not options:
            options.append(
                '<label class="choix"><input type="radio" name="source" value="wifi" disabled>'
                ' Utiliser le mot de passe de mon Wi-Fi '
                '<i>— aucun mot de passe Wi-Fi ni de routeur enregistré pour ce service</i></label>')
        options.append('<label class="choix"><input type="radio" name="source" value="nouveau">'
                       ' Créer un nouveau mot de passe</label>')
        choix = ('<div class="rangee" style="flex-direction:column;gap:8px">'
                 + "".join(options) + '</div>')
        champs = ('<label>Nouveau mot de passe<input type="password" name="mdp" minlength="8" '
                  'autocomplete="new-password" placeholder="obligatoire si vous créez"></label>'
                  '<label>Confirmation<input type="password" name="mdp2" minlength="8" '
                  'autocomplete="new-password"></label>')
        action = "creer"
    else:
        titre = "Connexion à votre plateforme"
        aide = ("Entrez le mot de passe de votre plateforme. Cinq essais ratés bloquent le "
                "compte 15 minutes.")
        champs = ('<label>Mot de passe<input type="password" name="mdp" required '
                  'autocomplete="current-password"></label>')
        choix = ""
        action = "entrer"
    # Reinitialisation en libre-service : le client DEMANDE, l'operateur approuve. Le
    # bouton ne change aucun mot de passe — il cree une demande en attente.
    lien_oubli = ""
    if not creation:
        lien_oubli = (f'<p style="color:#94a3b8;font-size:13px">Mot de passe oublié ? '
                      f'<a href="/client/reinit?wifi={quote(nom)}">Demander une réinitialisation</a> '
                      f'— l\'administrateur approuve, puis vous choisissez un nouveau mot de '
                      f'passe.</p>')
    corps = f"""{_flash(erreur or flash, bool(erreur))}
<h2>{titre}</h2>
<p class="identite">{html.escape(identite)} · <code>{html.escape(nom)}</code></p>
<p style="color:#94a3b8;font-size:13px">{aide}</p>
<form class="crud" method="post" action="/client/login">
  <input type="hidden" name="wifi" value="{html.escape(nom)}">
  <input type="hidden" name="action" value="{action}">
  {f'<input type="hidden" name="suite" value="{html.escape(suite)}">' if suite else ''}
  {choix}
  <div class="rangee">{champs}</div>
  <button type="submit">🔓 {"Créer et entrer" if creation else "Entrer"}</button>
</form>
{lien_oubli}
<p style="color:#94a3b8;font-size:13px">Vous verrez uniquement vos vendeurs, vos tickets et vos
propres clients — jamais les données d'un autre client.</p>"""
    return _page("Plateforme client", corps, connecte=False,
                 entete=f"📶 {nom} — Plateforme client")


def _identite_client(client: dict) -> str:
    """Nom lisible du client (civilite + nom + prenom), sinon son nom de Wi-Fi."""
    civ = core.civilite_courte(client.get("civilite") or "")
    return " ".join(x for x in (civ, client.get("nom_client"), client.get("prenom_client"))
                    if x).strip() or client["nom_wifi"]


def page_client_reinit(client: dict, fait: str = "", erreur: str = "") -> bytes:
    """Demande de reinitialisation vue par le client : un clic, aucun mot de passe touche.

    La page ne promet pas un lien immediat : elle dit que l'administrateur doit approuver.
    C'est la contrepartie du fait que n'importe qui connaissant le nom du Wi-Fi peut
    ouvrir cette page — sans approbation, la demande ne donne aucun droit.
    """
    nom = client["nom_wifi"]
    if fait:
        corps = f"""{_flash(fait)}
<h2>Demande transmise</h2>
<p>L'administrateur de la plateforme a été prévenu. S'il approuve la demande, vous recevrez
un lien valable <b>15 minutes</b> pour choisir un nouveau mot de passe.</p>
<p style="color:#94a3b8;font-size:13px">Aucun mot de passe n'a été modifié : tant que la
demande n'est pas approuvée, votre mot de passe actuel reste le seul qui ouvre votre
plateforme.</p>
<p><a class="bouton" href="/client/login?wifi={quote(nom)}">← Revenir à la connexion</a></p>"""
    else:
        corps = f"""{_flash(erreur, True)}
<h2>Réinitialiser mon mot de passe</h2>
<p class="identite">{html.escape(_identite_client(client))} · <code>{html.escape(nom)}</code></p>
<p>Votre demande sera envoyée à l'administrateur. S'il l'approuve, vous recevrez un lien
valable <b>15 minutes</b> pour choisir vous-même un nouveau mot de passe.</p>
<form class="crud" method="post" action="/client/reinit">
  <input type="hidden" name="wifi" value="{html.escape(nom)}">
  <button type="submit">🔑 Demander la réinitialisation</button>
</form>
<p><a href="/client/login?wifi={quote(nom)}">← Revenir à la connexion</a></p>
<p style="color:#94a3b8;font-size:13px">Le lien est à usage unique. Sans l'accord de
l'administrateur, cette demande ne change rien : personne ne peut prendre votre compte avec
ce bouton.</p>"""
    return _page("Réinitialisation", corps, connecte=False,
                 entete=f"📶 {nom} — Réinitialisation")


def page_nouveau_mdp_reinit(client: dict, jeton: str, minutes: int = 15,
                            erreur: str = "") -> bytes:
    """Formulaire du lien a usage unique : le client choisit son nouveau mot de passe."""
    nom = client.get("nom_wifi") or ""
    corps = f"""{_flash(erreur, True)}
<h2>Choisir un nouveau mot de passe</h2>
<p class="identite">{html.escape(_identite_client(client))} · <code>{html.escape(nom)}</code></p>
<p>Lien valable encore <b>{max(1, int(minutes))} minute(s)</b>, à usage unique.</p>
<form class="crud" method="post" action="/client/reinit/{quote(jeton, safe='')}">
  <label>Nouveau mot de passe<input type="password" name="mdp" minlength="8" required
    autocomplete="new-password" autofocus placeholder="8 caractères minimum"></label>
  <label>Confirmation<input type="password" name="mdp2" minlength="8" required
    autocomplete="new-password"></label>
  <button type="submit">💾 Enregistrer et me connecter</button>
</form>
<p style="color:#94a3b8;font-size:13px">Après l'enregistrement, ce lien ne fonctionne plus.
Votre ancien mot de passe est immédiatement refusé.</p>"""
    return _page("Nouveau mot de passe", corps, connecte=False,
                 entete=f"📶 {nom} — Nouveau mot de passe")


def page_lien_expire() -> bytes:
    """Jeton inconnu, expire ou deja consomme : meme reponse pour les trois cas."""
    corps = """<h2>Lien expiré</h2>
<p>Ce lien de réinitialisation est expiré, a déjà servi, ou n'a jamais existé. Un lien ne
vaut que <b>15 minutes</b> et ne sert qu'une fois.</p>
<p>Refaites une demande depuis la page de connexion de votre plateforme, puis demandez à
l'administrateur de l'approuver.</p>"""
    return _page("Lien expiré", corps, connecte=False)


def page_compte_bloque(nom_wifi: str, secondes: int) -> bytes:
    """Cinq essais rates : le COMPTE est suspendu, pas seulement l'adresse IP."""
    minutes = max(1, (int(secondes) + 59) // 60)
    corps = f"""<h2>Connexion bloquée</h2>
<p>Après {core.MAX_ECHECS_COMPTE} essais ratés, la connexion à ce compte est suspendue
pendant <b>{minutes} minute(s)</b>.</p>
<p style="color:#94a3b8;font-size:13px">Le blocage porte sur le compte, pas seulement sur
cette adresse : changer de réseau ne le contourne pas. Mot de passe oublié ?
<a href="/client/reinit?wifi={quote(nom_wifi)}">Demandez une réinitialisation</a> —
l'administrateur devra l'approuver.</p>"""
    return _page("Connexion bloquée", corps, connecte=False,
                 entete=f"📶 {nom_wifi} — Plateforme client")


def page_lien_reinit(lien: str, nom_wifi: str, expire_txt: str, message: str = "") -> bytes:
    """Administrateur : le lien apparait UNE fois, pret a etre transmis au client."""
    corps = f"""{_flash(message)}
<h2>Lien de réinitialisation — {html.escape(nom_wifi)}</h2>
<p>Transmettez ce lien au client par le canal habituel (téléphone, WhatsApp, Telegram).
Il ne s'affichera plus ensuite : la base n'en garde que l'empreinte.</p>
<p><input id="lien" readonly value="{html.escape(lien)}" onclick="this.select()"
  style="width:100%;padding:10px;border-radius:8px;border:1px solid var(--trait);
  background:#0f1420;color:var(--texte);font-family:ui-monospace,monospace"></p>
<p><button type="button" class="bouton" onclick="copier_lien()">📋 Copier le lien</button>
<a class="bouton" href="/comptes">← Retour aux comptes</a></p>
<p style="color:#94a3b8;font-size:13px">Valable jusqu'à <b>{html.escape(expire_txt)}</b>
(15 minutes), à usage unique. Passé ce délai, le client doit refaire une demande.</p>
<script>
function copier_lien() {{
  var champ = document.getElementById('lien');
  champ.select();
  try {{ navigator.clipboard.writeText(champ.value); }} catch (e) {{}}
  try {{ document.execCommand('copy'); }} catch (e) {{}}
}}
</script>"""
    return _page("Lien de réinitialisation", corps)


def page_mes_tickets(nom_wifi: str, lignes: list[dict], comptes: dict) -> bytes:
    """Les tickets du client : numéros, coupure, durée, vendeur, dates, état.

    Lecture seule et strictement limitée à SES tickets (aucun ticket d'un autre client,
    aucun V/A/M, aucun agent interne). Chaque numéro de ticket est copiable d'un appui.
    """
    etats = {"disponible": ("🟢", "disponible", "on"), "utilise": ("✅", "utilisé", "on"),
             "vendu": ("✅", "vendu", "on"), "expire": ("⚠️", "expiré", "off")}
    rangees = ""
    for rang, t in enumerate(lignes, start=1):
        icone, libelle, classe = etats.get(t["statut"], ("•", t["statut"] or "—", ""))
        rangees += (f"<tr><td>{rang}</td>"
                    f"<td><code>{html.escape(t['code'])}</code></td>"
                    f"<td>{int(t['coupure'])} F</td>"
                    f"<td>{html.escape(t['duree'] or '—')}</td>"
                    f"<td>{html.escape(t['vendeur'] or '—')}</td>"
                    f"<td>{html.escape(t['emis'] or '—')}</td>"
                    f"<td>{html.escape(t['utilise_le'] or '—')}</td>"
                    f"<td class='{classe}'>{icone} {html.escape(libelle)}</td></tr>")
    fiche = core.client_wifi(DB_CLIENT, nom_wifi) or {}
    lieu = ", ".join(x for x in ((fiche.get("ville") or ""), (fiche.get("pays") or "")) if x)
    corps = f"""<p class="barre">
<a class="bouton" href="/mon-espace">⬅️ Ma plateforme</a>
<a class="bouton" href="/client/logout">🚪 Quitter</a></p>
<h2>Mes tickets — {html.escape(nom_wifi)}{f' · {html.escape(lieu)}' if lieu else ''}</h2>
<div class="grid">
<div class="card"><span>Disponibles</span><b>{comptes.get('disponible', 0)}</b></div>
<div class="card"><span>Utilisés</span><b>{comptes.get('utilise', 0)}</b></div>
<div class="card"><span>Expirés</span><b>{comptes.get('expire', 0)}</b></div>
<div class="card"><span>Total</span><b>{comptes.get('total', 0)}</b></div>
</div>
<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>
<div class="tableau"><table><tr><th>N°</th><th>Ticket</th><th>Coupure</th><th>Durée</th>
<th>Vendeur</th><th>Émis le</th><th>Utilisé le</th><th>État</th></tr>
{(rangees or '<tr><td colspan="8">Aucun ticket pour le moment.</td></tr>')}
</table></div>
<p style="color:#94a3b8;font-size:13px">{len(lignes)} ticket(s) affiché(s) — les plus récents
d'abord. Vous ne voyez que les tickets de votre Wi-Fi ; aucune donnée d'un autre client,
aucun tableau de bord interne.</p>"""
    return _page(f"Mes tickets — {nom_wifi}", corps, connecte=False,
                 entete=f"🎟 {nom_wifi} — Mes tickets")


def resume_client(nom_wifi: str) -> dict:
    """Tout ce qu'un client a le droit de voir : SES services, SES vendeurs, SES chiffres."""
    nom = core.normaliser(nom_wifi, 24)
    fiche = core.client_wifi(DB_CLIENT, nom) or {}
    services = [s for s in core.services(DB_CLIENT) if s["wifi"] == nom]
    vendeurs = [f for f in core.fiches_tous(DB_CLIENT) if (f.get("wifi") or "") == nom]
    zones = {}
    for f in vendeurs:
        zone = (f.get("zone") or "NON RENSEIGNEE").upper()
        case = zones.setdefault(zone, {"zone": zone, "vendeurs": [], "tickets": 0, "vendu": 0.0})
        case["vendeurs"].append({"nom": f["nom"], "prenom": f.get("prenom") or "",
                                 "telephone": f.get("telephone") or "",
                                 "tablette": f.get("tablette") or "",
                                 "actif": f.get("actif", 1),
                                 "tickets": f["ventes"]["mois"]["tickets"],
                                 "vendu": f["ventes"]["mois"]["montant"],
                                 "dette": f.get("dette", 0.0)})
        case["tickets"] += f["ventes"]["mois"]["tickets"]
        case["vendu"] += f["ventes"]["mois"]["montant"]
    return {"nom_wifi": nom, "fiche": fiche, "services": services,
            "vendeurs": vendeurs, "zones": [zones[z] for z in sorted(zones)]}


def page_mon_espace(resume: dict) -> bytes:
    """Plateforme du client : uniquement ses données. Aucune donnée d'un autre client."""
    fiche = resume["fiche"]
    civ = core.civilite_courte(fiche.get("civilite"))
    identite = " ".join(x for x in (civ, fiche.get("nom_client"), fiche.get("prenom_client"))
                        if x).strip() or resume["nom_wifi"]
    total_tickets = sum(z["tickets"] for z in resume["zones"])
    total_vendu = sum(z["vendu"] for z in resume["zones"])
    total_dette = sum(v["dette"] for v in resume["vendeurs"])
    blocs = []
    for zone in resume["zones"]:
        lignes = "".join(
            f"<tr><td><b>{html.escape(v['nom'])}</b></td><td>{html.escape(v['prenom'] or '—')}</td>"
            f"<td>{html.escape(v['telephone'] or '—')}</td>"
            f"<td>{html.escape(v['tablette'] or '—')}</td>"
            f"<td>{v['tickets']}</td><td>{v['vendu']:,.0f} F</td>"
            f"<td>{v['dette']:,.0f} F</td></tr>"
            for v in zone["vendeurs"])
        blocs.append(f"<h2>{html.escape(zone['zone'])} — {len(zone['vendeurs'])} vendeur(s)</h2>"
                     "<table><tr><th>Nom</th><th>Prénom</th><th>Téléphone</th><th>Tablette</th>"
                     f"<th>Tickets 30 j</th><th>Vendu 30 j</th><th>Solde à verser</th></tr>"
                     f"{lignes}</table>")
    if not blocs:
        blocs.append("<p>Aucun vendeur rattaché à votre Wi-Fi pour le moment.</p>")
    corps = f"""<p class="barre">
<a class="bouton" href="/mes-tickets">🎟 Mes tickets</a>
<a class="bouton" href="/client/login?wifi={html.escape(resume['nom_wifi'])}">🔓 Changer de compte</a>
<a class="bouton" href="/client/logout">🚪 Quitter</a></p>
<p class="identite">{html.escape(identite)} · <code>{html.escape(resume['nom_wifi'])}</code>
{f" · {html.escape(fiche.get('ville'))}" if fiche.get("ville") else ""}</p>
<div class="grid">
<div class="card"><span>Tickets 30 j</span><b>{total_tickets}</b></div>
<div class="card"><span>Vendu 30 j</span><b>{total_vendu:,.0f} F</b></div>
<div class="card"><span>Solde à verser</span><b>{total_dette:,.0f} F</b></div>
<div class="card"><span>Vendeurs</span><b>{len(resume['vendeurs'])}</b></div>
</div>
{"".join(blocs)}
<p style="color:#94a3b8;font-size:13px">Vous voyez uniquement votre Wi-Fi et vos vendeurs.
Les mots de passe des tablettes ne sont jamais affichés ici.</p>"""
    return _page("Ma plateforme", corps, connecte=False,
                 entete=f"📶 {resume['nom_wifi']} — Ma plateforme")


def page_comptes_clients(lignes: list[dict], flash: str = "", erreur: bool = False,
                         zone: str = "", demandes: list[dict] | None = None) -> bytes:
    """Administrateur : les mots de passe de tous les clients, groupés par ville.

    En tête, les demandes de réinitialisation EN ATTENTE : chacune s'approuve (lien à usage
    unique, 15 min) ou se refuse. Une demande non traitée ne change aucun mot de passe.
    """
    par_ville: dict[str, list[dict]] = {}
    for ligne in lignes:
        par_ville.setdefault(ligne["ville"] or "VILLE NON RENSEIGNEE", []).append(ligne)
    blocs = []

    def cellule_mdp(ligne: dict) -> str:
        # le mot de passe en clair n'apparait que sur cette page d'administration
        return (f'<span class="mdp">{html.escape(ligne["mdp"])}</span>' if ligne["mdp"]
                else "<i>aucun</i>")

    for ville in sorted(par_ville):
        rangees = "".join(
            f"<tr><td><b>{html.escape(l['nom_client'] or l['nom_wifi'])}</b> "
            f"{html.escape(l['prenom_client'] or '')}<br>"
            f"<small><code>{html.escape(l['nom_wifi'])}</code></small></td>"
            f"<td>{cellule_mdp(l)}</td>"
            f"<td>{html.escape(l['maj_le'] or '—')}</td>"
            f"<td><a class='bouton' href='/client/login?wifi={quote(l['nom_wifi'])}' "
            f"target='_blank' title='Ouvrir sa plateforme'>🔗</a></td>"
            f"<td><form method='post' action='/comptes' style='margin:0'>"
            f"<input type='hidden' name='wifi' value='{html.escape(l['nom_wifi'])}'>"
            f"<button name='action' value='regenerer'>🔁 Nouveau</button></form></td>"
            f"<td><form method='post' action='/comptes' style='margin:0'>"
            f"<input type='hidden' name='wifi' value='{html.escape(l['nom_wifi'])}'>"
            f"<button name='action' value='retirer' class='btn-danger'>🗑</button></form></td></tr>"
            for l in par_ville[ville])
        blocs.append(f"<h2>{html.escape(ville)} — {len(par_ville[ville])} client(s)</h2>"
                     "<div class=\"tableau\"><table><tr><th>Client</th><th>Mot de passe</th>"
                     "<th>Modifié le</th><th>Sa plateforme</th><th>Nouveau</th><th>Retirer</th></tr>"
                     f"{rangees}</table></div>")
    if not blocs:
        blocs.append("<p>Aucun client déclaré.</p>")
    # demandes de reinitialisation : visibles AVANT les mots de passe, car ce sont elles
    # qui demandent une action. Aucune ne s'applique sans ce clic.
    demandes = demandes or []
    if demandes:
        rangees_d = "".join(
            f"<tr><td><b>{html.escape(d.get('nom_client') or d['nom_wifi'])}</b> "
            f"{html.escape(d.get('prenom_client') or '')}<br>"
            f"<small><code>{html.escape(d['nom_wifi'])}</code></small></td>"
            f"<td>{html.escape(d.get('ville') or '—')}</td>"
            f"<td>{html.escape(d.get('demande_le') or '—')}<br>"
            f"<small>{html.escape(d.get('ip') or '')}</small></td>"
            f"<td><form method='post' action='/comptes' style='margin:0'>"
            f"<input type='hidden' name='id' value='{int(d['id'])}'>"
            f"<button name='action' value='approuver_reinit'>✅ Approuver</button></form></td>"
            f"<td><form method='post' action='/comptes' style='margin:0'>"
            f"<input type='hidden' name='id' value='{int(d['id'])}'>"
            f"<button name='action' value='refuser_reinit' class='btn-danger'>✕ Refuser</button>"
            f"</form></td></tr>"
            for d in demandes)
        bloc_demandes = (f"<h2>Réinitialisations demandées — {len(demandes)} en attente</h2>"
                         "<div class=\"tableau\"><table><tr><th>Client</th><th>Zone</th>"
                         "<th>Demandé le</th><th>Approuver</th><th>Refuser</th></tr>"
                         f"{rangees_d}</table></div>"
                         "<p style=\"color:#94a3b8;font-size:13px\">« ✅ Approuver » crée un lien "
                         "à usage unique de 15 minutes, affiché une seule fois : transmettez-le "
                         "au client. « ✕ Refuser » ne change rien à son mot de passe.</p>")
    else:
        bloc_demandes = ""
    corps = f"""{_flash(flash, erreur)}
{bloc_demandes}
<h2>Mots de passe des clients</h2>
<p style="color:#94a3b8;font-size:13px">Le mot de passe est chiffré en base et déchiffré
uniquement pour cette page d'administration : c'est ce qui permet de le redonner au client
qui l'a oublié. « 🔁 Nouveau » génère un mot de passe neuf et l'affiche ici ; « 🗑 » le retire
(le client devra en créer un à sa prochaine visite).</p>
<form class="recherche" method="get" action="/comptes">
  <input name="zone" value="{html.escape(zone)}" placeholder="Filtrer par zone (Soubré, Cocody…)"
    list="zones-connues">
  <button type="submit">Filtrer</button>
</form>
<datalist id="zones-connues">{options_zones()}</datalist>
<p><a class="bouton" href="/comptes/routeurs">📡 Routeurs des clients</a></p>
{"".join(blocs)}"""
    return _page("Mots de passe clients", corps)


def page_routeurs_clients(lignes: list[dict], zone: str = "", flash: str = "",
                          erreur: bool = False) -> bytes:
    """Administrateur : le routeur MikroTik de chaque client, groupé par zone.

    Le mot de passe est montré en clair pour la même raison que celui du client : le
    redonner quand il est oublié. Un mot de passe vide à l'enregistrement laisse
    l'ancien en place.
    """
    par_zone: dict[str, list[dict]] = {}
    for ligne in lignes:
        par_zone.setdefault((ligne["ville"] or "ZONE NON RENSEIGNEE").upper(), []).append(ligne)
    blocs = []
    for nom_zone in sorted(par_zone):
        rangees = "".join(
            f"<tr><td><b>{html.escape(l['nom_client'] or l['nom_wifi'])}</b> "
            f"{html.escape(l['prenom_client'] or '')}<br>"
            f"<small><code>{html.escape(l['nom_wifi'])}</code></small></td>"
            "<td><form method='post' action='/comptes/routeurs' "
            "style='display:flex;gap:6px;flex-wrap:wrap;margin:0'>"
            f"<input type='hidden' name='wifi' value='{html.escape(l['nom_wifi'])}'>"
            f"<input name='hote' value='{html.escape(l['hote'])}' placeholder='192.168.88.1' "
            "style='flex:0 1 150px;min-width:0' aria-label='Hote'>"
            f"<input name='utilisateur' value='{html.escape(l['utilisateur'])}' "
            "placeholder='api' style='flex:0 1 90px;min-width:0' aria-label='Compte'>"
            f"<input name='mot_de_passe' value='{html.escape(l['mot_de_passe'])}' "
            "placeholder='mot de passe' style='flex:1 1 150px;min-width:0' "
            "aria-label='Mot de passe'>"
            "<button type='submit' name='action' value='enregistrer' "
            "style='width:auto;padding:8px 14px'>💾 Enregistrer</button>"
            "<button type='submit' name='action' value='retirer' class='btn-danger' "
            "style='width:auto;padding:8px 12px' title='Retirer ce routeur'>🗑</button>"
            "</form></td>"
            for l in par_zone[nom_zone])
        blocs.append(f"<h2>{html.escape(nom_zone)} — {len(par_zone[nom_zone])} client(s)</h2>"
                     "<div class=\"tableau\"><table><tr><th>Client</th>"
                     "<th>Routeur — hôte · compte · mot de passe</th></tr>"
                     f"{rangees}</table></div>")
    if not blocs:
        blocs.append("<p>Aucun client déclaré.</p>")
    corps = f"""{_flash(flash, erreur)}
<h2>Routeurs des clients</h2>
<p style="color:#94a3b8;font-size:13px">Chaque client peut avoir SON routeur MikroTik
(hôte, compte API, mot de passe). Le mot de passe est chiffré en base et n'est déchiffré que
pour cette page : il sert au premier choix proposé au client (« garder le mot de passe de mon
routeur »). Laisser le champ vide conserve le mot de passe déjà enregistré.</p>
<p><a class="bouton" href="/comptes">🔑 Mots de passe clients</a></p>
<form class="recherche" method="get" action="/comptes/routeurs">
  <input name="zone" value="{html.escape(zone)}" placeholder="Filtrer par zone (Soubré, Cocody…)"
    list="zones-connues">
  <button type="submit">Filtrer</button>
</form>
<datalist id="zones-connues">{options_zones()}</datalist>
{"".join(blocs)}"""
    return _page("Routeurs des clients", corps)


def page_conformite(tableau: dict) -> bytes:
    """Administrateur : chaque client face au contrat commun (l'« Etos » du projet).

    Le contrat est défini dans le code (`core.CONTRAT_CLIENT`) : son empreinte change
    dès qu'une règle change, sans fichier maître à maintenir.
    """
    par_zone: dict[str, list[dict]] = {}
    for client in tableau.get("clients", []):
        par_zone.setdefault(client["ville"] or "ZONE NON RENSEIGNEE", []).append(client)
    blocs = []
    for nom_zone in sorted(par_zone):
        rangees = ""
        for client in par_zone[nom_zone]:
            au_niveau = client["statut"] == "au_niveau"
            etat = "✅ Au niveau" if au_niveau else "⚠️ En retard"
            motifs = "—" if au_niveau else html.escape(" · ".join(client["motifs"]))
            rangees += (f"<tr><td><b>{html.escape(client['nom_client'] or '—')}</b><br>"
                        f"<small><code>{html.escape(client['nom_wifi'])}</code></small></td>"
                        f"<td class='{'on' if au_niveau else 'off'}'>{etat}</td>"
                        f"<td>{motifs}</td></tr>")
        blocs.append(f"<h2>{html.escape(nom_zone)} — {len(par_zone[nom_zone])} client(s)</h2>"
                     "<div class=\"tableau\"><table><tr><th>Client</th><th>Statut</th>"
                     f"<th>Motifs</th></tr>{rangees}</table></div>")
    if not blocs:
        blocs.append("<p>Aucun client déclaré.</p>")
    corps = f"""<p class="barre">
<a class="bouton" href="/dashboard">⬅️ Tableau de bord</a>
<a class="bouton" href="/comptes">🔑 Mots de passe clients</a></p>
<h2>Conformité des clients au contrat</h2>
<p class="maj">Contrat {html.escape(tableau.get('empreinte', ''))} ·
{tableau.get('au_niveau', 0)}/{tableau.get('total', 0)} au niveau ·
{tableau.get('en_retard', 0)} en retard</p>
<p style="color:#94a3b8;font-size:13px">Le contrat est défini une seule fois dans le code
(<code>core.CONTRAT_CLIENT</code>) : civilité renseignée, nom du client, ville/zone, accès à sa
plateforme. La synchronisation globale (bot de surveillance → « 🔄 Synchroniser les clients »)
n'applique que des corrections sûres : elle ne devine jamais une civilité et ne crée jamais de
mot de passe.</p>
{"".join(blocs)}"""
    return _page("Conformité des clients", corps)


def empreinte_code() -> str:
    """Empreinte courte du code qui tourne (core.py + portail.py) : repere une version differente."""
    import hashlib
    morceaux = []
    for nom in ("core.py", "portail.py"):
        try:
            morceaux.append((BASE / nom).read_bytes())
        except OSError:
            continue
    if not morceaux:
        return ""
    return hashlib.sha256(b"|".join(morceaux)).hexdigest()[:12]


def etat_incidents() -> list[dict]:
    """Incidents ouverts publies par la surveillance (jamais bloquant)."""
    try:
        import httpx
        reponse = httpx.get(f"{MONITOR_URL}/incidents", timeout=1.5)
        if reponse.status_code == 200:
            return reponse.json().get("incidents", [])
    except Exception:
        pass
    return []


def page_cia(etat: dict) -> bytes:
    """Triade CIA en lecture seule, calculee sur les donnees reelles."""
    icone = {"OK": "🟢", "ATTENTION": "🟠", "INCONNU": "⚪"}
    cartes = "".join(
        f"<div class='card'><span>{icone.get(p['etat'], '⚪')} {html.escape(p['titre'])}</span>"
        f"<b>{html.escape(p['etat'])}</b></div>" for p in etat["piliers"])
    blocs = []
    for pilier in etat["piliers"]:
        lignes = "".join(
            f"<tr><th>{html.escape(cle)}</th><td>{html.escape(valeur)}</td></tr>"
            for cle, valeur in pilier["lignes"])
        blocs.append(f"<h2>{icone.get(pilier['etat'], '⚪')} {html.escape(pilier['titre'])} — "
                     f"{html.escape(pilier['etat'])}</h2><table>{lignes}</table>"
                     f"<p class='maj'>{html.escape(pilier['note'])}</p>")
    corps = f"""<div class="grid">{cartes}</div>
<p style="color:#94a3b8;font-size:13px">Relevé du {html.escape(etat['horodatage'])} —
lecture seule, aucun indicateur n'est calculé à partir d'autre chose que monitor.db,
la base client et les battements. Ce qui n'est pas mesurable est affiché INCONNU.</p>
{"".join(blocs)}"""
    return _page("Contrôle CIA", corps)


def audit_pages_client(db_path) -> dict:
    """Rend les pages client depuis CE module et les relit (lecture seule, rien n'est ecrit)."""
    import sys
    return audit_client.auditer_pages(sys.modules[__name__], db_path)


def page_audit(rapport: dict, isolation: list[dict],
               acces: list[dict] | None = None) -> bytes:
    """Administrateur : rapport de non-fuite côté client (lecture seule).

    Le rapport rejoue sur les vraies pages client les contrôles des tests : marqueurs
    internes (V/A/M, agents, liens d'administration) et données d'un autre client.
    `acces=None` = sonde d'accès impossible : le rapport l'affiche, il ne prétend pas
    être propre. Aucun correctif n'est appliqué ici.
    """
    chiffres = audit_client.resume(rapport, isolation, acces)
    etats = {"ok": ("on", "tout est propre"),
             "anomalie": ("off", "à vérifier"),
             "partiel": ("off", "accès non vérifié")}
    classe, libelle = etats[chiffres["statut"]]
    lignes = ""
    for client in rapport.get("clients", []):
        propre = client["statut"] == "ok"
        detail = ("—" if propre else html.escape(
            " · ".join(f"{a['page']} : {a['detail']}" for a in client["anomalies"])))
        lignes += (f"<tr><td><code>{html.escape(client['nom_wifi'])}</code></td>"
                   f"<td>{client['pages']} page(s)</td>"
                   f"<td class='{'on' if propre else 'off'}'>"
                   f"{'✅ aucun signe interne' if propre else '⚠️ ' + str(len(client['anomalies'])) + ' anomalie(s)'}</td>"
                   f"<td>{detail}</td></tr>")
    toutes = list(isolation or []) + list(acces or [])
    anomalies_html = ""
    if toutes:
        anomalies_html = ("<h2>Anomalies détectées</h2><table><tr><th>Type</th><th>Détail</th></tr>"
                          + "".join(f"<tr><td class='off'>{html.escape(a['type'])}</td>"
                                    f"<td>{html.escape(a['detail'])}</td></tr>" for a in toutes)
                          + "</table>")
    corps = f"""<p class="barre">
<a class="bouton" href="/dashboard">⬅️ Tableau de bord</a>
<a class="bouton" href="/conformite">✅ Conformité</a></p>
<h2>Non-fuite côté client</h2>
<p class="maj">{chiffres['clients']} client(s) · {chiffres['pages']} page(s) rendues ·
{chiffres['anomalies']} anomalie(s) · <b class="{classe}">{libelle}</b></p>
<p style="color:#94a3b8;font-size:13px">Chaque page client est rendue en mémoire et relue :
aucun tableau V/A/M, aucun agent interne, aucun lien vers l'administration, aucune donnée d'un
autre client. Audit en <b>lecture seule</b> : rien n'est corrigé automatiquement.
{"<br><b>Accès :</b> la sonde n'a pas pu joindre le portail — les pages client ne sont donc " + "pas confirmées comme protégées." if acces is None else ""}</p>
<div class="tableau"><table><tr><th>Client</th><th>Portée</th><th>Résultat</th><th>Détail</th></tr>
{(lignes or '<tr><td colspan="4">Aucun service déclaré.</td></tr>')}</table></div>
{anomalies_html}"""
    return _page("Audit côté client", corps)


def page_zones(zone: str = "", resultats: list[dict] | None = None,
               etat_service: dict | None = None) -> bytes:
    """Recherche par zone : la zone, puis la liste numerotee de ses clients.

    Le tableau est trie par nom (sans accents), numerote de 1 a N, et porte le
    numero de chaque client : la fiche si elle en a un, sinon celui que porte le
    nom du Wi-Fi. Un client sans numero affiche un tiret, jamais un vide.
    """
    zones = core.zones_connues(DB_CLIENT)
    liste_zones = "".join(
        f'<a class="bouton" href="/zones?zone={quote(z)}">{html.escape(z)}</a> '
        for z in zones)
    lignes = ""
    ordonnes = sorted(
        resultats or [],
        key=lambda c: (0 if (c.get("nom_client") or "").strip() else 1,
                       _cle_alpha(c.get("nom_client")), _cle_alpha(c.get("prenom_client")),
                       _cle_alpha(c.get("wifi"))))
    for rang, c in enumerate(ordonnes, start=1):
        services = " ".join(
            f'<a href="/service/{html.escape(s["slug"])}">{html.escape(s["zone"] or s["wifi"])}</a>'
            for s in c["services"]) or "—"
        lignes += (f'<tr><td>{rang}</td>'
                   f'<td><b>{html.escape(c.get("nom_client") or "—")}</b></td>'
                   f'<td>{html.escape(c.get("prenom_client") or "—")}</td>'
                   f'<td>{html.escape(core.civilite_courte(c.get("civilite")) or "—")}</td>'
                   f'<td>{html.escape(c.get("numero") or "—")}</td>'
                   f'<td>{html.escape(c["wifi"])}</td>'
                   f'<td>{html.escape(", ".join(c.get("zones_trouvees") or [c.get("ville") or "—"]))}</td>'
                   f'<td>{services}</td>'
                   f'<td>{c["vendeurs"]}</td></tr>')
    tableau = ""
    if resultats is not None:
        vendeurs = sum(int(c["vendeurs"]) for c in ordonnes)
        resume = (f'{len(ordonnes)} client(s) · {vendeurs} vendeur(s) actif(s) · '
                  f'trié(s) par nom')
        tableau = (f'<h2>Clients de la zone « {html.escape(zone)} » — '
                   f'{len(ordonnes)} trouvé(s)</h2>'
                   f'<p class="maj">{resume}</p>'
                   '<p class="indice">↔️ Fais glisser le tableau pour voir toutes les colonnes.</p>'
                   '<div class="tableau"><table><tr><th>N°</th><th>Nom</th><th>Prénom</th>'
                   '<th>Civilité</th><th>Numéro</th><th>Nom du Wi-Fi</th>'
                   '<th>Zone</th><th>Services</th><th>Vendeurs</th></tr>'
                   + (lignes or '<tr><td colspan="9">Aucun client dans cette zone.</td></tr>')
                   + '</table></div>')
    corps = f"""<h2>🔎 Rechercher par zone</h2>
<p class="maj">Saisis une zone (ex. Soubré) : la liste ne montre que les clients et services
de cette zone, avec leur nom et leur numéro, numérotés de 1 à N.</p>
<form class="recherche" method="get" action="/zones">
  <input name="zone" value="{html.escape(zone)}" placeholder="Soubré, Bouaké, Korhogo…"
    list="zones-connues" autofocus>
  <button type="submit">Rechercher</button>
</form>
<datalist id="zones-connues">{options_zones()}</datalist>
<p class="maj">Zones connues : {liste_zones or 'aucune pour le moment'}</p>
{tableau}
{bloc_etat_consolide(etat_service, zone) if etat_service is not None else ''}
<p><a class="bouton" href="/dashboard">⬅️ Tableau de bord</a></p>"""
    return _page("Recherche par zone", corps)


# ------------------------------ etat consolide demande au service (/etat) ---
# Le portail DEMANDE l'etat au service de surveillance au lieu de le recalculer :
# premier usage reel de la requete / reponse entre briques. Une liaison coupee
# n'empeche jamais le tableau de bord local de s'afficher.
def etat_consolide(zone: str = "", delai: float = 1.5) -> dict | None:
    """Etat d'une zone lu par requete au service ; None s'il ne repond pas.

    Ne leve jamais : le tableau de bord doit s'afficher meme si la liaison casse.
    """
    try:
        return evts.interroger(zone, delai)
    except Exception as exc:
        log.debug("etat consolide indisponible : %s", exc)
        return None


def _montant(valeur) -> str:
    return f"{float(valeur or 0):,.0f}".replace(",", " ")


def _tronque(texte, largeur: int) -> str:
    """Coupe avec une ellipse : jamais un mot tranche net, jamais de virgule orpheline."""
    texte = str(texte or "—")
    return texte if len(texte) <= largeur else texte[:largeur - 1].rstrip(" ,;:|/-") + "…"


def _tableau_etat(groupes: list[tuple[str, int]], entetes: list[str],
                  lignes: list[list[str]], numeriques: set[int]) -> list[str]:
    """Tableau monospace a largeurs calculees (aucune colonne figee).

    Les colonnes de `numeriques` sont alignees a droite : un montant a sept ou neuf
    chiffres ne decale plus les voisines. Les groupes donnent une premiere ligne
    d'en-tete (2 JOURS, 5 JOURS, 30 JOURS) au-dessus des colonnes V/A/M.
    """
    largeurs = [max([len(entetes[i])] + [len(ligne[i]) for ligne in lignes])
                for i in range(len(entetes))]

    def cellule(valeur: str, i: int) -> str:
        return valeur.rjust(largeurs[i]) if i in numeriques else valeur.ljust(largeurs[i])

    haut, position = [], 0
    for libelle, nombre in groupes:
        largeur = sum(largeurs[position:position + nombre]) + nombre - 1
        # un titre de groupe d'une seule colonne reste a gauche, comme sa colonne
        haut.append(libelle.ljust(largeur) if nombre == 1 else libelle.center(largeur))
        position += nombre
    sortie = [" ".join(haut), " ".join(entetes[i].rjust(largeurs[i]) if i in numeriques
                                       else entetes[i].ljust(largeurs[i])
                                       for i in range(len(entetes)))]
    sortie.append("-" * len(sortie[0]))
    for ligne in lignes:
        sortie.append(" ".join(cellule(ligne[i], i) for i in range(len(entetes))))
    return sortie


def bloc_etat_consolide(etat: dict | None, zone: str = "") -> str:
    """Bloc monospace du tableau de bord. Ne leve jamais : une panne devient une phrase.

    `zone` ne filtre rien ici : le filtrage est fait par le service (`/etat?zone=`) et
    le libelle rappelle la demande, pour qu'une vue vide ne passe pas pour une panne.
    """
    filtre = (zone or "").strip()
    titre = ("<h2>État consolidé" + (f" — {html.escape(filtre)}" if filtre else "")
             + " <small style='font-weight:400;color:#94a3b8'>"
               "(lu par requête au service — GET /etat)</small></h2>")
    if not etat or not etat.get("ok"):
        motif = (etat or {}).get("erreur") or "service de surveillance injoignable"
        return (titre + f"<p class='maj'>État consolidé non lu : {html.escape(str(motif))}. "
                "Les tableaux ci-dessous restent calculés en local.</p>")
    if not (etat.get("services") or []) and filtre:
        return (titre + f"<p class='maj'>Aucun service pour « {html.escape(filtre)} » dans "
                "l'état publié par le service de surveillance. Vérifier l'orthographe de la "
                "zone ou le nom du Wi-Fi.</p>")

    entetes = ["ZONE", "WI-FI", "VENDEURS", "V", "A", "M", "V", "A", "M", "V", "A", "M"]
    # seuls les groupes de plusieurs colonnes portent un titre : inutile de repeter
    # ZONE / WI-FI / VENDEURS sur deux lignes d'en-tete.
    groupes = [("", 1), ("", 1), ("", 1),
               ("2 JOURS", 3), ("5 JOURS", 3), ("30 JOURS", 3)]
    numeriques = set(range(3, 12))

    def ligne_service(zone: str, wifi: str, vendeurs: str, fenetres: dict) -> list[str]:
        cellules = [_tronque(zone, 16), _tronque(wifi, 26), _tronque(vendeurs, 24)]
        for cle in ("2", "5", "30"):
            fenetre = fenetres.get(cle) or {}
            cellules += [_montant(fenetre.get("vendu")), _montant(fenetre.get("avance")),
                         _montant(fenetre.get("manquant"))]
        return cellules

    lignes = [ligne_service(s.get("zone"), s.get("wifi"),
                            ", ".join(s.get("vendeurs") or []),
                            s.get("fenetres") or {})
              for s in (etat.get("services") or [])]
    if not lignes:
        lignes.append(["Aucun service enregistré."] + [""] * 11)
    total = ligne_service("TOTAL", "", "", etat.get("totaux") or {})
    total[1:3] = ["", ""]          # pas de tiret sur une ligne de total

    mikrotik = etat.get("mikrotik") or {}
    age = mikrotik.get("age_s")
    texte_mk = str(mikrotik.get("etat") or "INCONNU")
    if age is not None:
        texte_mk += f" (dernier battement il y a {age} s)"
    horodatage = datetime.fromtimestamp(int(etat.get("ts") or time.time())).strftime("%H:%M:%S")
    corps = _tableau_etat(groupes, entetes, lignes + [[""] * 12, total], numeriques)
    corps += ["", f"MIKROTIK : {texte_mk}", f"lu via GET /etat à {horodatage}"]
    bloc = "\n".join(corps)
    return titre + ("<pre style='font-family:ui-monospace,Consolas,monospace;font-size:12px;"
                    "line-height:1.45;overflow:auto;background:#0f172a;color:#e2e8f0;"
                    f"padding:12px;border-radius:8px'>{html.escape(bloc)}</pre>"
                    "<p style='color:#94a3b8;font-size:13px'>V/A/M = vendu / avancé / manquant, "
                    "manquant recalculé sur la même fenêtre. Lecture seule : ce bloc ne modifie rien.</p>")


def page_bord(fiches: list[dict], etat_bots: list[dict], alertes: list[str],
              etat_agents: list[dict] | None = None, les_zones: list[dict] | None = None,
              attente: list[dict] | None = None, les_services: list[dict] | None = None,
              flash: str = "", etat_service: dict | None = None, zone_etat: str = "") -> bytes:
    total_jour = sum(f["ventes"]["jour"]["tickets"] for f in fiches)
    clients_du_parc = core.clients_detail(DB_CLIENT)
    etats_routeurs = core.etat_routeurs(DB_CLIENT, core.verrou_routeur(DB_CLIENT))
    total_semaine = sum(f["ventes"]["semaine"]["tickets"] for f in fiches)
    total_mois = sum(f["ventes"]["mois"]["tickets"] for f in fiches)
    dette = sum(f["dette"] for f in fiches)
    pertes_mois = sum(f["pertes"]["mois"] for f in fiches)
    cartes = f"""<div class="grid">
<div class="card"><span>Tickets aujourd'hui</span><b>{total_jour}</b></div>
<div class="card"><span>Tickets 7 jours</span><b>{total_semaine}</b></div>
<div class="card"><span>Tickets 30 jours</span><b>{total_mois}</b></div>
<div class="card"><span>Non encaissé (solde)</span><b>{dette:,.0f} F</b></div>
<div class="card"><span>Pertes 30 jours</span><b>{pertes_mois:,.0f} F</b></div>
<div class="card"><span>Vendeurs actifs</span><b>{len(fiches)}</b></div>
</div>"""
    lignes_bots = "".join(
        f"<tr><td>{html.escape(b['name'])}</td>"
        f"<td class=\"{'on' if b['online'] else 'off'}\">{'En ligne' if b['online'] else 'Hors ligne'}</td>"
        f"<td>{b['age_s'] if b['age_s'] is not None else '—'} s</td>"
        f"<td>{b['vendeurs']}</td><td>{b['tickets']}</td></tr>"
        for b in etat_bots) or "<tr><td colspan='5'>Aucun bot enregistré.</td></tr>"
    # Solde et ventes du jour par vendeur, plus le detail par coupure (30 j).
    # Une seule passe par vendeur : solde_par_coupure est appele pour les 3 periodes.
    soldes_vendeurs: dict[str, dict] = {}
    for f in fiches:
        par_periode = {p: core.solde_par_coupure(DB_CLIENT, f["nom"], p)
                       for p in ("jour", "semaine", "mois")}
        soldes_vendeurs[f["nom"]] = {
            "solde": {p: sum(l["solde"] for l in detail) for p, detail in par_periode.items()},
            "coupures": par_periode["mois"],
        }

    def _cellule_coupures(lignes_coupures: list[dict]) -> str:
        if not lignes_coupures:
            return "—"
        return "<br>".join(
            f"<b>{c['coupure']} F</b> : {c['tickets']} ticket(s) · {c['vendu']:,.0f} F"
            f" · reste {c['solde']:,.0f} F" for c in lignes_coupures)

    lignes = "".join(
        f"""<tr>
<td class="num">{html.escape(f['numero'])}</td>
<td><a href="/vendeur/{quote(f['nom'])}"><b>{html.escape(f['nom'])}</b></a></td>
<td>{html.escape(f['prenom'] or '—')}</td>
<td>{html.escape(f['telephone'] or '—')}</td>
<td>{html.escape(f['email'] or '—')}</td>
<td>{f['ventes']['jour']['tickets']}</td>
<td>{f['ventes']['jour']['montant']:,.0f} F</td>
<td>{soldes_vendeurs[f['nom']]['solde']['jour']:,.0f} F</td>
<td>{soldes_vendeurs[f['nom']]['solde']['semaine']:,.0f} F</td>
<td>{soldes_vendeurs[f['nom']]['solde']['mois']:,.0f} F</td>
<td>{_cellule_coupures(soldes_vendeurs[f['nom']]['coupures'])}</td>
</tr>""" for f in fiches) or "<tr><td colspan='11'>Aucun vendeur actif.</td></tr>"
    bloc_alertes = ""
    if alertes:
        bloc_alertes = ("<h2>Alertes</h2><ul>" +
                        "".join(f"<li>{html.escape(a)}</li>" for a in alertes) + "</ul>")

    icone = {"actif": "🟢", "inactif": "🔴", "erreur": "🟠", "demarrage": "🔄"}
    lignes_agents = "".join(
        f"<tr><td>{html.escape(a.get('nom') or a['agent_id'])}</td>"
        f"<td>{icone.get(a.get('sante'), '⚪')} {html.escape(a.get('sante', '?'))}</td>"
        f"<td>{a['age_s'] if a.get('age_s') is not None else '—'} s</td>"
        f"<td>{html.escape(a.get('detail') or '')}</td></tr>"
        for a in (etat_agents or [])) or "<tr><td colspan='4'>Aucun agent enregistré.</td></tr>"

    lignes_zones = "".join(
        f"<tr><td><b>{html.escape(z['zone'])}</b></td><td>{z['vendeurs']}</td></tr>"
        for z in (les_zones or [])) or "<tr><td colspan='2'>Aucune zone renseignée.</td></tr>"

    lignes_routeurs = "".join(
        f"<tr><td><b>{html.escape(r['zone'])}</b></td>"
        f"<td>{html.escape(r['hote'] or '—')}</td>"
        f"<td>{html.escape(r['etat'])}</td>"
        f"<td>{'—' if r['age_s'] is None else str(r['age_s']) + ' s'}</td>"
        f"<td>{html.escape(r['detail'] or '')}</td></tr>"
        for r in etats_routeurs) or ("<tr><td colspan='5'>Aucun routeur déclaré — "
                                     "voir 📡 Routeurs par zone.</td></tr>")

    def _vendeur_cellule(vendeur: dict) -> str:
        nom = f"{vendeur.get('nom') or ''} {vendeur.get('prenom') or ''}".strip() or "—"
        numero = f" · {html.escape(vendeur['telephone'])}" if vendeur.get("telephone") else ""
        inactif = "" if vendeur.get("actif") else " <small>(inactif)</small>"
        return f"• {html.escape(nom)}{numero}{inactif}"

    def _client_cellule(client: dict) -> str:
        nom = " ".join(x for x in ((core.civilite_courte(client.get("civilite")) or ""),
                                   client.get("nom_client") or "",
                                   client.get("prenom_client") or "") if x).strip() or "—"
        petit = f" · {html.escape(client['numero'])}" if client.get("numero") else ""
        return (f"<b>{html.escape(nom)}</b><br><small>"
                f"{html.escape(client['nom_wifi'])}{petit}</small>")

    lignes_clients = "".join(
        f"<tr><td>{html.escape(c['ville'] or '—')}</td>"
        f"<td>{_client_cellule(c)}</td>"
        f"<td>{c['nb_vendeurs_actifs']}/{len(c['vendeurs'])}</td>"
        f"<td>{'<br>'.join(_vendeur_cellule(v) for v in c['vendeurs']) or '<i>aucun</i>'}</td>"
        f"</tr>"
        for c in (clients_du_parc or [])) or "<tr><td colspan='4'>Aucun client déclaré.</td></tr>"

    def _ligne_zone_coupure(z: dict, c: dict) -> str:
        duree = f" <small>{html.escape(c['duree'])}</small>" if c.get("duree") else ""
        return (f"<tr><td>{html.escape(z['zone'])}</td>"
                f"<td><b>{c['coupure']} F</b>{duree}</td>"
                f"<td>{c['jour']:,.0f} F</td><td>{c['semaine']:,.0f} F</td>"
                f"<td>{c['mois']:,.0f} F</td></tr>")

    lignes_zones_coupures = ("".join(_ligne_zone_coupure(z, c) for z in (les_zones or [])
                                     for c in (z.get("coupures") or []))
                             or "<tr><td colspan='5'>Aucun tarif en base.</td></tr>")

    lignes_attente = "".join(
        f"<tr><td class='num'>#{a['id']}</td><td>{html.escape(a['action'])}</td>"
        f"<td>{html.escape(a['cible'])}</td><td>{html.escape(a.get('cree_le') or '')}</td></tr>"
        for a in (attente or [])) or "<tr><td colspan='4'>Aucune demande en attente.</td></tr>"

    lignes_services = "".join(
        f"<tr><td><b>{html.escape(s['wifi'] or '—')}</b></td><td>{html.escape(s['zone'] or '—')}</td>"
        f"<td>{len(s['vendeurs'])}</td><td>{s['ventes']['mois']['tickets']}</td>"
        f"<td><a href=\"/client/{html.escape(core.slug_client(s['wifi']))}\">portail</a> · "
        f"<a href=\"/service/{html.escape(s['slug'])}\">/service/{html.escape(s['slug'])}</a></td>"
        f"<td><a href=\"/s/{s['code']}\" target=\"_blank\">/s/{s['code']}</a></td></tr>"
        for s in (les_services or [])) or "<tr><td colspan='6'>Aucun service.</td></tr>"

    corps = f"""{cartes}
<p class="barre"><a class="bouton" href="/client/nouveau">➕ Nouveau client</a>
<a class="bouton" href="/zones">🔎 Rechercher par zone</a>
<a class="bouton" href="/annuaire">📇 Clients par ville et pays</a>
<a class="bouton" href="/rapports">📊 Rapports clients</a>
<a class="bouton" href="/routeurs">📡 Routeurs par zone</a>
<a class="bouton" href="/comptes">🔑 Mots de passe clients</a>
<a class="bouton" href="/comptes/routeurs">📡 Routeurs des clients</a>
<a class="bouton" href="/conformite">✅ Conformité des clients</a>
<a class="bouton" href="/audit">🔍 Audit côté client</a>
<a class="bouton" href="/cia">🛡 Contrôle CIA</a>
<a class="bouton" href="/securite">🔒 Sécurité — référentiel des 34 risques</a>
<a class="bouton" href="/agent">🤖 Fiche agent</a></p>
{f'<p class="fait">{html.escape(flash)}</p>' if flash else ''}
<h2>Arborescence client → service</h2>
<table>
<tr><th>Client</th><th>Zone</th><th>Vendeurs</th><th>Tickets 30 j</th><th>Gestion</th>
<th>Lien lecture seule</th></tr>
{lignes_services}</table>
<p style="color:#94a3b8;font-size:13px">« portail » ouvre la liste des services du client ;
la page du service donne les actions (créer, modifier, supprimer) quand la session est ouverte.
« /s/… » reste le lien de lecture seule, à code secret, à envoyer au client.</p>
<h2>Agents</h2><table>
<tr><th>Agent</th><th>État</th><th>Dernier battement</th><th>Détail</th></tr>{lignes_agents}</table>
{bloc_etat_consolide(etat_service, zone_etat)}
<h2>Zones</h2><table>
<tr><th>Zone</th><th>Vendeurs</th></tr>{lignes_zones}</table>
<h2>Routeurs par zone</h2><table>
<tr><th>Zone</th><th>Hôte</th><th>État</th><th>Battement</th><th>Détail</th></tr>
{lignes_routeurs}</table>
<p style="color:#94a3b8;font-size:13px">Chaque zone a son routeur : un MikroTik muet à Soubré
n'affecte pas l'état d'une autre zone. VERROUILLE = la clé du routeur n'a pas été présentée
(<code>/cle</code> dans le bot de surveillance) ; aucune connexion n'est tentée.</p>
<h2>Clients et leurs vendeurs</h2><table>
<tr><th>Zone</th><th>Client (nom, prénom, numéro)</th><th>Vendeurs actifs</th>
<th>Vendeurs (nom, prénom, numéro)</th></tr>{lignes_clients}</table>
<p style="color:#94a3b8;font-size:13px">Le rattachement se fait par le Wi-Fi du vendeur :
un vendeur dont le Wi-Fi ne correspond à aucune fiche client n'apparaît pas ici — voir
l'annuaire, section « Vendeurs sans client ».</p>
<h2>Solde par zone et par coupure — jour / semaine / mois</h2><table>
<tr><th>Zone</th><th>Coupure</th><th>Jour</th><th>Semaine</th><th>Mois</th></tr>
{lignes_zones_coupures}</table>
<p style="color:#94a3b8;font-size:13px">Solde = ce qui reste à verser sur la fenêtre
(max(0, vendu − versé)). Les versements étant globaux par vendeur, la part de chaque coupure
est répartie au prorata de ses ventes : la somme des coupures égale le solde de la zone.</p>
<h2>Validations en attente</h2><table>
<tr><th>#</th><th>Action</th><th>Cible</th><th>Demandée le</th></tr>{lignes_attente}</table>
<p style="color:#94a3b8;font-size:13px">Ces demandes ne s'exécutent que sur <b>✅ Valider</b>
dans le bot de surveillance : le portail les montre, il ne les applique pas.</p>
<h2>Services</h2><table>
<tr><th>Bot</th><th>État</th><th>Dernier contact</th><th>Vendeurs</th><th>Tickets</th></tr>
{lignes_bots}</table>
{bloc_alertes}
<h2>Vendeurs</h2><table>
<tr><th>N°</th><th>Nom</th><th>Prénom</th><th>Téléphone</th><th>E-mail</th>
<th>Tickets jour</th><th>Montant jour</th><th>Solde jour</th><th>Solde semaine</th>
<th>Solde mois</th><th>Total par coupure (30 j)</th></tr>{lignes}</table>
<p style="color:#94a3b8;font-size:13px">Solde = ce qui reste à verser sur la fenêtre
(jour depuis minuit, semaine 7 jours glissants, mois 30 jours glissants). Le détail par coupure
répartit les versements au prorata des ventes : la somme des coupures égale le solde du vendeur.</p>"""
    return _page("Tableau de bord", corps)


def donnees_rapports_clients() -> dict:
    """Assemble les cinq blocs. L'etat MikroTik vient du battement de l'agent,
    jamais d'une sonde RouterOS dans la requete HTTP (elle bloquerait la page)."""
    etat = core.etat_reseau(etat_agents(), MIKROTIK_HOST, core.verrou_routeur(DB_CLIENT))
    return {"etat": etat,
            "groupes": core.vendeurs_par_zone(DB_CLIENT),
            "clients": core.rapport_clients(DB_CLIENT, etat),
            "ventes": core.ventes_par_zone(DB_CLIENT),
            "encaissements": core.encaissements_par_zone(DB_CLIENT)}


def page_rapports_clients(donnees: dict | None = None) -> bytes:
    """Rapport monospace : MikroTik, vendeurs par zone, clients, ventes, encaissements.

    Tout est calcule a l'ouverture : rien n'est stocke ni envoye. La page est en
    lecture seule, comme le tableau de bord ; la validation humaine ne concerne
    que les actions qui ecrivent (elle s'appliquera au bouton du bot, tache 2).
    """
    donnees = donnees if donnees is not None else donnees_rapports_clients()
    blocs = "".join(f'<pre class="mono">{html.escape(texte)}</pre>'
                    for texte in tableaux.sections(donnees))
    corps = f"""<p class="barre"><a class="bouton" href="/dashboard">⬅️ Tableau de bord</a>
{bouton_imprimer()}</p>
<p class="legende">Vendu = montant des tickets vendus ; avance = versements enregistres ;
manquant = vendu - avance sur la meme fenetre. Les codes en stock ne comptent pas.
Un seul routeur global est configure aujourd'hui : son etat est reporte sur chaque client,
jamais invente par zone.</p>
{blocs}"""
    return _page("Rapports clients", corps)


def ip_locale() -> str:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def infos_service(fiches: list[dict]) -> dict:
    """Le bloc unifie : service, port, Wi-Fi, vendeurs, IP, forfaits."""
    return {
        "service": f"Hotspot {MIKROTIK_HOST}" if MIKROTIK_HOST else "Hotspot (routeur non configuré)",
        "port": str(MIKROTIK_PORT),
        "wifi": BOT_LABEL or "MILLION_WIFI",
        "ip": ip_locale(),
        "vendeurs": [f"{f['numero']} {f['nom']}" for f in fiches],
    }


def page_vendeur(f: dict, code: str, sessions: list[dict] | None = None,
                 infos: dict | None = None, identite: str = "",
                 tickets: list[dict] | None = None, flash: str = "", erreur: bool = False,
                 retour_service: str = "") -> bytes:
    v = f["ventes"]
    p = f["pertes"]
    infos = infos or {}
    stock = "".join(f"<li>{s['coupure']} F ({html.escape(s['duree'])}) : "
                    f"{s['quantite_donnee'] - s['quantite_coupee']} restant(s)</li>"
                    for s in f["stock"]) or "<li>Aucun lot attribué.</li>"

    sessions = sessions or []
    courant = next((s for s in sessions if s["en_cours"]), None)
    if courant:
        etat_session = (f"<b>Connexion :</b> {html.escape(courant['debut_txt'])} · "
                        f"<b>Déconnexion :</b> <i>En cours</i> · "
                        f"<b>Durée :</b> {html.escape(courant['duree'])}")
    elif sessions:
        d = sessions[0]
        etat_session = (f"<b>Connexion :</b> {html.escape(d['debut_txt'] or '—')} · "
                        f"<b>Déconnexion :</b> {html.escape(d['fin_txt'] or '—')} · "
                        f"<b>Durée :</b> {html.escape(d['duree'])}")
    else:
        etat_session = ("Aucune session enregistrée : le routeur n'est pas encore relié, "
                        "donc aucune connexion hotspot n'est mesurable.")

    lignes_sessions = "".join(
        f"<tr><td>{html.escape(s['code'])}</td><td>{html.escape(s['ip'] or '—')}</td>"
        f"<td>{html.escape(s['debut_txt'] or '—')}</td>"
        f"<td>{'<i>En cours</i>' if s['en_cours'] else html.escape(s['fin_txt'] or '—')}</td>"
        f"<td>{html.escape(s['duree'])}</td></tr>" for s in sessions[:10]
    ) or "<tr><td colspan='5'>Aucune session enregistrée.</td></tr>"

    lignes_tickets = "".join(
        f"<tr><td><code>{html.escape(t['code'])}</code></td><td>{t['coupure']} F</td>"
        f"<td>{html.escape(t['duree'])}</td><td>{html.escape(t['heure'])}</td></tr>"
        for t in (tickets or [])) or "<tr><td colspan='4'>Aucun ticket émis.</td></tr>"

    # Solde par coupure x periode (jour / semaine / mois). Le solde est reparti au
    # prorata des ventes : les versements sont globaux par vendeur en base.
    periodes = ("jour", "semaine", "mois")
    par_coupure = {cle: core.solde_par_coupure(DB_CLIENT, f["nom"], cle) for cle in periodes}
    bareme = sorted({c["coupure"] for cle in periodes for c in par_coupure[cle]})
    lignes_coupures = ""
    for coupure in bareme:
        cases = []
        for cle in periodes:
            ligne = next((c for c in par_coupure[cle] if c["coupure"] == coupure),
                         {"tickets": 0, "vendu": 0.0, "solde": 0.0, "duree": ""})
            cases.append(f"<td><b>{ligne['solde']:,.0f} F</b><br>"
                         f"<small>{ligne['tickets']} ticket(s) · vendu {ligne['vendu']:,.0f} F</small></td>")
        duree = next((c["duree"] for c in par_coupure["mois"]
                      if c["coupure"] == coupure and c["duree"]), "")
        lignes_coupures += (f"<tr><td><b>{coupure} F</b>"
                            f"{f' <small>{html.escape(duree)}</small>' if duree else ''}</td>"
                            + "".join(cases) + "</tr>")
    totaux_coupures = {cle: core.total_solde_coupures(par_coupure[cle]) for cle in periodes}
    total_coupures = "<tr><th>Total vendeur</th>" + "".join(
        f"<th>{totaux_coupures[cle]['solde']:,.0f} F<br>"
        f"<small>{totaux_coupures[cle]['tickets']} ticket(s) · vendu "
        f"{totaux_coupures[cle]['vendu']:,.0f} F</small></th>" for cle in periodes) + "</tr>"
    if not lignes_coupures:
        lignes_coupures = f"<tr><td colspan='4'>Aucun tarif en base.</td></tr>"

    corps = f"""<h2>Fiche vendeur <span class="num">{html.escape(f['numero'])}</span></h2>
<p class="mono">{html.escape(identite or f['nom'])}</p>
{_flash(flash, erreur)}
{f'<p><a href="/service/{html.escape(retour_service)}">⬅️ Service</a></p>' if retour_service else ''}
<form class="form-fiche" id="fiche" method="post" action="/vendeur/{html.escape(f['numero'])}">
  <div class="rangee">
    <label>Nom<input name="nom" value="{html.escape(f['nom'])}" required></label>
    <label>Prénom<input name="prenom" value="{html.escape(f['prenom'] or '')}"></label>
    <label>Téléphone<input name="telephone" value="{html.escape(f['telephone'] or '')}"></label>
    <label>E-mail<input name="email" type="email" value="{html.escape(f['email'] or '')}"></label>
    <label>Civilité<select name="civilite">{options_civilite(f.get('civilite') or '')}</select></label>
  </div>
</form>
<table>
<tr><th>Zone</th><td>{html.escape(f['zone'] or '—')}</td></tr>
<tr><th>Tablette</th><td><b>{html.escape(f['tablette'] or '—')}</b></td></tr>
<tr><th>Mot de passe</th><td><span class="mdp">{html.escape(f['mot_de_passe'] or '—')}</span>
  <div class="maj">{'⚠️ Illisible : clé de chiffrement changée, régénère-le.' if f.get('mdp_illisible')
  else f"Défini le {html.escape(f['mdp_maj_le'] or '—')} · chiffré en base"}</div></td></tr>
</table>

<h2>Bloc unifié</h2>
<table>
<tr><th>Service</th><td>{html.escape(infos.get('service', '—'))}</td></tr>
<tr><th>Port</th><td>{html.escape(infos.get('port', '—'))}</td></tr>
<tr><th>Wi-Fi</th><td>{html.escape(f.get('wifi') or infos.get('wifi', '—'))}</td></tr>
<tr><th>Zone</th><td>{html.escape(f['zone'] or '—')}</td></tr>
<tr><th>IP</th><td><code>{html.escape(infos.get('ip', '—'))}</code></td></tr>
<tr><th>Vendeurs</th><td>{html.escape(', '.join(infos.get('vendeurs', [])) or '—')}</td></tr>
<tr><th>Forfaits</th><td>{html.escape(infos.get('forfaits', '1 jour · 7 jours · 30 jours'))}</td></tr>
</table>

<h2>Session en cours</h2>
<p>{etat_session}</p>

<h2>Connexions / Déconnexions</h2>
<table>
<tr><th>Code</th><th>IP</th><th>Connexion</th><th>Déconnexion</th><th>Durée</th></tr>
{lignes_sessions}</table>

<h2>Activité</h2>
<div class="grid"><div class="card"><span>Tickets jour</span><b>{v['jour']['tickets']}</b>
<small>{v['jour']['montant']:,.0f} F</small></div>
<div class="card"><span>Tickets semaine</span><b>{v['semaine']['tickets']}</b>
<small>{v['semaine']['montant']:,.0f} F</small></div>
<div class="card"><span>Tickets mois</span><b>{v['mois']['tickets']}</b>
<small>{v['mois']['montant']:,.0f} F</small></div>
<div class="card"><span>Solde à verser</span><b>{f['dette']:,.0f} F</b>
<small>encaissé {f['total_verse']:,.0f} F</small></div>
</div>

<h2>Solde par coupure — jour / semaine / mois</h2>
<table>
<tr><th>Coupure</th><th>Jour</th><th>Semaine</th><th>Mois</th></tr>
{total_coupures}
{lignes_coupures}</table>
<p class="maj">Solde = ce qui reste à verser sur la fenêtre. Les versements sont enregistrés
globalement par vendeur : la part de chaque coupure est répartie au prorata de ses ventes,
et la somme des lignes égale le solde du vendeur sur la même fenêtre.</p>

<h2>Tickets émis (date et heure)</h2>
<table>
<tr><th>Code</th><th>Coupure</th><th>Durée</th><th>Émis le</th></tr>
{lignes_tickets}</table>

<h2>Pertes (non encaissé)</h2>
<table><tr><th>Jour</th><th>Semaine</th><th>Mois</th></tr>
<tr><td>{p['jour']:,.0f} F</td><td>{p['semaine']:,.0f} F</td><td>{p['mois']:,.0f} F</td></tr></table>

<h2>Stock</h2><ul>{stock}</ul>
<h2>Lien d'accès client</h2>
<code class="mono">{html.escape(_lien_vendeur(code))}</code>
<p style="color:#94a3b8;font-size:13px">À envoyer par WhatsApp, SMS ou e-mail : le client clique,
Telegram l'ouvre et le rattache automatiquement à son Wi-Fi.</p>

<form id="suppression" method="post" action="/vendeur/{html.escape(f['numero'])}"></form>
<div class="barre" style="margin-top:18px">
  {bouton_imprimer()}
  <button form="fiche" name="action" value="sauvegarder" class="bouton">💾 Sauvegarder</button>
  <button form="suppression" name="action" value="supprimer" class="bouton btn-danger">🗑 Supprimer</button>
</div>
<h2>Date</h2><p>{datetime.now().strftime('%d/%m/%Y %H:%M')}</p>"""
    return _page(f"Vendeur {f['numero']} — {f['nom']}", corps)


# ------------------------------------------------------------- serveur ---
class Portail(BaseHTTPRequestHandler):
    server_version = "WifiBotPortail/1.0"
    protocol_version = "HTTP/1.1"

    # -- utilitaires --
    def _ip(self) -> str:
        """IP du client : celle du tunnel quand la requete vient de la boucle locale.

        Un seul point de verite : journal, limiteur d'essais, limiteur de liens et bus
        d'evenements lisent tous cette methode. Derriere un tunnel, sans elle, tout le
        monde serait « 127.0.0.1 » et cinq erreurs de mot de passe bloqueraient la terre.
        """
        return ip_du_client(self.client_address[0], self.headers)

    def _adresse_publique(self) -> str:
        """Base d'URL pour un lien transmis au client (vide si l'hote est invalide).

        L'en-tete Host vient du navigateur : il n'est repris que s'il ressemble a un hote
        (nom ou IP, port facultatif). Sinon le lien reste relatif — jamais d'injection HTML
        ni de redirection vers un domaine choisi par l'appelant.
        """
        hote = (self.headers.get("Host") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9.\-]+(:[0-9]{1,5})?", hote):
            return ""
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return f"{'https' if proto == 'https' else 'http'}://{hote}"

    def handle_one_request(self) -> None:
        """Un navigateur qui ferme l'onglet laisse une connexion a moitie lue :
        sans cela socketserver imprime une trace complete dans le journal."""
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def _envoyer(self, code: int, corps: bytes, entetes: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for cle, valeur in (entetes or {}).items():
            self.send_header(cle, valeur)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    def _json(self, code: int, donnees: dict) -> None:
        corps = json.dumps(donnees, ensure_ascii=False, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)

    def _octets(self, code: int, corps: bytes, type_mime: str) -> None:
        """Reponse non HTML (manifeste, service worker, icone) : un seul Content-Type."""
        self.send_response(code)
        self.send_header("Content-Type", type_mime)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    def _rediriger(self, vers: str, cookie: str | None = None, nom_cookie: str = "sess") -> None:
        self.send_response(302)
        self.send_header("Location", vers)
        if cookie:
            self.send_header("Set-Cookie",
                             f"{nom_cookie}={cookie}; HttpOnly; SameSite=Strict; Path=/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _biscuit(self, nom: str) -> str:
        brut = self.headers.get("Cookie")
        if not brut:
            return ""
        try:
            biscuits = cookies.SimpleCookie(brut)
        except cookies.CookieError:
            return ""
        return biscuits[nom].value if nom in biscuits else ""

    def _wifi_client(self) -> str | None:
        """Wi-Fi du client connecte (cookie sesscli), ou None.

        Le jeton doit etre signe ET porter l'etiquette de session courante : un cookie
        emis avant un changement de mot de passe (reinitialisation, regeneration admin,
        suppression du compte) ne vaut plus rien. Sans cette comparaison, une
        reinitialisation laissait la session ouverte valable jusqu'a 12 h.
        """
        sess = session_client(self._biscuit("sesscli"))
        if not sess:
            return None
        nom, etiquette = sess
        if core.tag_session_client(DB_CLIENT, nom) != etiquette:
            return None
        return nom

    def _client_autorise(self, nom_wifi: str) -> bool:
        """Le cookie client porte-t-il bien CE Wi-Fi ? Un jeton admin ne compte pas."""
        wifi = self._wifi_client()
        if not wifi or not nom_wifi:
            return False
        return core.normaliser(wifi, 24) == core.normaliser(nom_wifi, 24)

    def _session(self) -> bool:
        brut = self.headers.get("Cookie")
        if not brut:
            return False
        try:
            biscuits = cookies.SimpleCookie(brut)
        except cookies.CookieError:
            return False
        if "sess" not in biscuits:
            return False
        return jeton_admin_valide(biscuits["sess"].value)

    def log_message(self, fmt: str, *args) -> None:   # journal maison, sans bruit
        if log:
            log.info("%s %s -> %s", self._ip(), self.path, (args[1] if len(args) > 1 else fmt))

    # -- routes --
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        chemin = urlparse(self.path).path
        # La reinitialisation reste joignable apres cinq mauvais mots de passe : sinon le
        # client bloque 15 minutes ne pourrait pas demander d'aide. La demande a ses
        # propres limites (core.creer_demande_reinit) et ne change aucun mot de passe.
        reinit = chemin == "/client/reinit" or chemin.startswith("/client/reinit/")
        if LIMITEUR.bloque(self._ip()) and not reinit:
            return self._envoyer(429, page_login("Adresse bloquée après trop d'essais."))

        if chemin == "/":
            if self._session():
                return self._rediriger("/dashboard")
            return self._envoyer(200, page_login())

        # application installable : manifeste, service worker et icones sont publics
        # (le navigateur les demande hors session ; ils ne portent aucune donnee).
        if chemin == "/manifest.webmanifest":
            demarrer = (parse_qs(urlparse(self.path).query).get("demarrer") or ["/"])[0]
            return self._octets(200, manifeste(demarrer),
                                "application/manifest+json; charset=utf-8")

        if chemin == "/sw.js":
            return self._octets(200, SERVICE_WORKER, "text/javascript; charset=utf-8")

        if chemin in ("/icone-192.png", "/icone-512.png"):
            try:
                icone = (ICONES_DIR / chemin.strip("/")).read_bytes()
            except OSError:
                return self._envoyer(404, _page("Icône absente",
                                                "<p>Icône non installée sur ce serveur.</p>",
                                                connecte=False))
            return self._octets(200, icone, "image/png")

        if chemin == "/vitrine/llms.txt":
            # resume du site pour les modeles, ecrit par le reseau d'agents
            try:
                contenu = (VITRINE_DIR / "llms.txt").read_bytes()
            except OSError:
                return self._envoyer(404, _page("Résumé absent",
                                                "<p>Aucun résumé publié.</p>", connecte=False))
            return self._envoyer(200, contenu)

        if chemin.startswith("/vitrine/"):
            # page publique generee par le reseau d'agents, servie telle quelle
            morceaux = chemin.strip("/").split("/")
            slug = unquote(morceaux[1] if len(morceaux) > 1 else "").strip().lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,58}", slug or ""):
                return self._envoyer(404, _page("Page inconnue", "<p>Adresse invalide.</p>",
                                                connecte=False))
            try:
                contenu = (VITRINE_DIR / f"{slug}.html").read_bytes()
            except OSError:
                return self._envoyer(404, _page("Vitrine non publiée",
                                                "<p>Aucune vitrine publiée pour ce service.</p>",
                                                connecte=False))
            return self._envoyer(200, contenu)

        if chemin.startswith("/s/"):
            if LIMITEUR_CODES.bloque(self._ip()):
                return self._envoyer(429, _page("Trop d'essais",
                                                "<p>Trop de liens invalides depuis cette adresse. "
                                                "Réessaie dans 15 minutes.</p>", connecte=False))
            morceaux = chemin.strip("/").split("/")
            code = unquote(morceaux[1] if len(morceaux) > 1 else "").strip().upper()
            service = core.service_par_code(DB_CLIENT, code)
            if not service:
                LIMITEUR_CODES.echec(self._ip())
                return self._envoyer(404, _page("Lien invalide",
                                                "<p>Ce lien de service n'est plus valable.</p>",
                                                connecte=False))
            LIMITEUR_CODES.reussite(self._ip())
            # le lien du client exige SON mot de passe : sans session pour ce Wi-Fi, on
            # l'envoie creer/entrer son mot de passe, puis revenir exactement ici.
            if not self._client_autorise(service["wifi"]):
                if log:
                    log.info("lien client %s : session absente, renvoi vers la connexion",
                             service["wifi"])
                return self._rediriger(
                    f"/client/login?wifi={quote(service['wifi'])}&suite={quote(chemin)}")
            if len(morceaux) > 2 and morceaux[2] == "vendeurs":
                # annuaire du service : meme lien jeton que la page, aucune donnee
                # technique (ni mot de passe ni tablette)
                if log:
                    log.info("annuaire vendeurs du service %s", service["libelle"])
                return self._envoyer(200, page_vendeurs_service(
                    service, f"/s/{code}"))
            if len(morceaux) > 2 and morceaux[2] == "pdf":
                import pdf_fiche
                fichier = pdf_fiche.construire(f"Service {service['libelle']}",
                                               lignes_rapport_service(service))
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition",
                                 f'attachment; filename="service-{code}.pdf"')
                self.send_header("Content-Length", str(len(fichier)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return self.wfile.write(fichier)
            if log:
                log.info("plateforme service ouverte (%s)", service["libelle"])
            return self._envoyer(200, page_service(service))

        if chemin.startswith("/service/"):
            if LIMITEUR_CODES.bloque(self._ip()):
                return self._envoyer(429, _page("Trop d'essais",
                                                "<p>Trop de liens invalides depuis cette adresse. "
                                                "Réessaie dans 15 minutes.</p>", connecte=False))
            morceaux = chemin.strip("/").split("/")
            slug = unquote(morceaux[1] if len(morceaux) > 1 else "").strip().lower()
            service = core.service_par_slug(DB_CLIENT, slug)
            if not service:
                LIMITEUR_CODES.echec(self._ip())
                return self._envoyer(404, _page("Service inconnu",
                                                "<p>Ce service n'existe pas ou n'a plus de "
                                                "vendeur.</p>", connecte=False,
                                                entete="📶 Mon service"))
            LIMITEUR_CODES.reussite(self._ip())
            if len(morceaux) > 2 and morceaux[2] == "vendeurs":
                if not self._session():
                    return self._rediriger("/")
                return self._envoyer(200, page_vendeurs_service(
                    service, f"/service/{slug}", connecte=True))
            requete = parse_qs(urlparse(self.path).query)
            motif = (requete.get("q") or [""])[0].strip()
            # "Modifier" precharge la fiche du vendeur dans le formulaire rapide
            a_modifier = (requete.get("modifier") or [""])[0].strip().upper()
            modif = (core.fiche_vendeur(DB_CLIENT, a_modifier)
                     if a_modifier and core.vendeur_dans_service(DB_CLIENT, a_modifier, service)
                     else None)
            fait = (requete.get("fait") or [""])[0]
            nom_fait = (requete.get("nom") or [""])[0]
            connecte = self._session()
            # Recherche reservee a l'administration : sans session, aucun resultat n'est
            # calcule ni affiche — sinon ?q=BADA repondrait a un visiteur anonyme.
            resultats = (core.chercher_dans_service(DB_CLIENT, service, motif)
                         if motif and connecte else [])
            # « dès que le nom est saisi et validé, redirection directe vers la fiche »
            if connecte and motif and len(resultats) == 1:
                return self._rediriger(f"/vendeur/{resultats[0]['numero']}")
            messages = {"enregistre": f"Vendeur {nom_fait} enregistré.",
                        "sauvegarde": f"Fiche {nom_fait} sauvegardée.",
                        "retabli": f"Vendeur {nom_fait} rétabli."}
            flash = messages.get(fait, "")
            bouton = ""
            if fait == "supprime":
                flash = f"Vendeur {nom_fait} supprimé."
                bouton = (f'<form method="post" action="/service/{html.escape(slug)}">'
                          f'<input type="hidden" name="nom" value="{html.escape(nom_fait)}">'
                          f'<button name="action" value="retablir">↩️ Rétablir</button></form>')
            if log:
                log.info("page service %s (%s)", slug, "admin" if connecte else "lecture")
            return self._envoyer(200, page_service_web(service, connecte, flash,
                                                      (requete.get("err") or [""])[0] == "1",
                                                      motif, resultats, bouton, modif=modif))

        if chemin == "/routeurs":
            if not self._session():
                return self._rediriger("/")
            requete = parse_qs(urlparse(self.path).query)
            fait = (requete.get("fait") or [""])[0]
            flash = {"enregistre": "Routeur enregistré.",
                     "supprime": "Routeur retiré.",
                     "refus": "Enregistrement refusé : vérifiez la zone et l'hôte."}.get(fait, "")
            return self._envoyer(200, page_routeurs(
                core.etat_routeurs(DB_CLIENT, core.verrou_routeur(DB_CLIENT)),
                core.zones_connues(DB_CLIENT), flash, fait == "refus"))

        if chemin == "/annuaire":
            if not self._session():
                return self._rediriger("/")
            if log:
                log.info("annuaire clients : regroupement pays/ville")
            return self._envoyer(200, page_annuaire(core.annuaire_clients(DB_CLIENT),
                                                    core.vendeurs_sans_client(DB_CLIENT)))

        if chemin == "/rapports":
            # page transverse clients : elle existait deja (page_rapports_clients) mais
            # aucune route ne la servait — elle etait inatteignable depuis le portail.
            if not self._session():
                return self._rediriger("/")
            if log:
                log.info("rapports clients (portail)")
            return self._envoyer(200, page_rapports_clients())

        if chemin == "/zones":
            if not self._session():
                return self._rediriger("/")
            requete = parse_qs(urlparse(self.path).query)
            zone = (requete.get("zone") or [""])[0].strip()
            resultats = core.clients_par_zone(DB_CLIENT, zone) if zone else None
            if log:
                log.info("recherche par zone « %s » : %s client(s)", zone,
                         len(resultats) if resultats is not None else "liste")
            return self._envoyer(200, page_zones(zone, resultats,
                                                 etat_consolide(zone) if zone else None))

        if chemin == "/client/nouveau":
            if not self._session():
                return self._rediriger("/")
            return self._envoyer(200, page_client_nouveau())

        if chemin == "/client/login":
            # plateforme du client : ouverte sans session, mais scopee a SON Wi-Fi
            requete = parse_qs(urlparse(self.path).query)
            wifi = (requete.get("wifi") or [""])[0].strip().upper()
            fiche = core.client_wifi(DB_CLIENT, wifi) if wifi else None
            if not fiche:
                return self._envoyer(404, _page("Client inconnu",
                                                "<p>Ce Wi-Fi n'existe pas sur cette plateforme.</p>",
                                                connecte=False))
            creation = not core.a_un_mot_de_passe_client(DB_CLIENT, fiche["nom_wifi"])
            suite = suite_client((requete.get("suite") or [""])[0])
            if log:
                log.info("page de connexion client %s (%s)", fiche["nom_wifi"],
                         "creation" if creation else "saisie")
            return self._envoyer(200, page_client_login(fiche, creation,
                                                        (requete.get("err") or [""])[0],
                                                        (requete.get("fait") or [""])[0],
                                                        "" if suite == "/mon-espace" else suite))

        if chemin == "/mon-espace":
            wifi = self._wifi_client()
            if not wifi:
                return self._rediriger("/client/login")
            if log:
                log.info("espace client %s", wifi)
            return self._envoyer(200, page_mon_espace(resume_client(wifi)))

        if chemin == "/mes-tickets":
            # tickets du client connecte : sa session seulement, jamais ceux d'un autre
            wifi = self._wifi_client()
            if not wifi:
                return self._rediriger("/client/login")
            if log:
                log.info("tickets du client %s", wifi)
            return self._envoyer(200, page_mes_tickets(
                wifi, core.tickets_du_client(DB_CLIENT, wifi),
                core.compte_tickets_client(DB_CLIENT, wifi)))

        if chemin == "/cia":
            # triade CIA en lecture seule, calculee sur les donnees reelles
            if not self._session():
                return self._rediriger("/")
            verrou = core.verrou_routeur(DB_CLIENT)
            etat = core.etat_cia(DB_CLIENT, DB_MONITOR, etat_agents(), etat_incidents(), verrou,
                                 core.etat_routeurs(DB_CLIENT, verrou), empreinte_code())
            if log:
                log.info("controle CIA : %s", etat["global"])
            return self._envoyer(200, page_cia(etat))

        if chemin == "/conformite":
            # contrat commun (civilité, nom, ville, accès plateforme) : lecture admin
            if not self._session():
                return self._rediriger("/")
            return self._envoyer(200, page_conformite(core.tableau_conformite(DB_CLIENT)))

        if chemin == "/audit":
            # rapport de non-fuite côté client : lecture seule, session admin obligatoire
            if not self._session():
                return self._rediriger("/")
            rapport = audit_pages_client(DB_CLIENT)
            isolation = audit_client.auditer_isolation(DB_CLIENT)
            acces = audit_client.auditer_acces(core.services(DB_CLIENT),
                                               self.server.server_address[1])
            if log:
                log.info("audit côté client : %s anomalie(s), accès %s",
                         len(audit_client.resume(rapport, isolation, acces)["detail"]),
                         "non vérifié" if acces is None else "vérifié")
            return self._envoyer(200, page_audit(rapport, isolation, acces))

        if chemin == "/comptes":
            if not self._session():
                return self._rediriger("/")
            requete = parse_qs(urlparse(self.path).query)
            fait = (requete.get("fait") or [""])[0]
            messages = {"regenere": "Nouveau mot de passe généré.",
                        "retire": "Mot de passe retiré.".replace(".", ""),
                        "refusee": "Demande de réinitialisation refusée.",
                        "deja": "Demande déjà traitée (ou introuvable).",
                        "refus": "Opération refusée : client inconnu."}
            return self._envoyer(200, page_comptes_clients(
                core.comptes_clients(DB_CLIENT, (requete.get("zone") or [""])[0].strip()),
                messages.get(fait, ""), fait == "refus",
                (requete.get("zone") or [""])[0].strip(),
                core.demandes_reinit(DB_CLIENT)))

        if chemin == "/comptes/routeurs":
            # routeur MikroTik de chaque client, groupé par zone (même page protégée que
            # les mots de passe : session administrateur obligatoire)
            if not self._session():
                return self._rediriger("/")
            requete = parse_qs(urlparse(self.path).query)
            zone = (requete.get("zone") or [""])[0].strip()
            fait = (requete.get("fait") or [""])[0]
            messages = {"enregistre": "Routeur du client enregistré.",
                        "retire": "Routeur du client retiré.",
                        "refus": "Opération refusée : client inconnu."}
            return self._envoyer(200, page_routeurs_clients(
                core.clients_routeurs(DB_CLIENT, zone), zone, messages.get(fait, ""),
                fait == "refus"))

        if chemin == "/client/logout":
            # sortie de la plateforme client : le cookie de session ne vaut plus rien
            self.send_response(302)
            self.send_header("Location", "/client/login")
            self.send_header("Set-Cookie",
                             "sesscli=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if chemin == "/client/reinit":
            # Demande de reinitialisation : publique par necessite (le client a oublie son
            # mot de passe), mais SANS effet sur le mot de passe. Seule une approbation
            # depuis une session administrateur produit un lien utilisable.
            requete = parse_qs(urlparse(self.path).query)
            wifi = (requete.get("wifi") or [""])[0].strip().upper()
            fiche = core.client_wifi(DB_CLIENT, wifi) if wifi else None
            if not fiche:
                return self._envoyer(404, _page("Client inconnu",
                                                "<p>Ce Wi-Fi n'existe pas sur cette plateforme.</p>",
                                                connecte=False))
            fait = (requete.get("fait") or [""])[0].strip()[:160]
            erreur = (requete.get("err") or [""])[0].strip()[:160]
            if log:
                log.info("page de reinitialisation demandee pour %s", fiche["nom_wifi"])
            return self._envoyer(200, page_client_reinit(fiche, fait, erreur))

        if chemin.startswith("/client/reinit/"):
            # Lien a usage unique : le jeton vient de l'URL, jamais d'un cookie.
            jeton = unquote(chemin[len("/client/reinit/"):]).strip()
            infos = core.jeton_reinit_valide(DB_CLIENT, jeton)
            if not infos:
                if log:
                    log.warning("lien de reinitialisation invalide depuis %s", self._ip())
                return self._envoyer(410, page_lien_expire())
            fiche = core.client_wifi(DB_CLIENT, infos["nom_wifi"])
            if not fiche:
                return self._envoyer(410, page_lien_expire())
            minutes = max(1, (int(infos["expire_ts"]) - int(time.time())) // 60)
            return self._envoyer(200, page_nouveau_mdp_reinit(fiche, jeton, minutes))

        if chemin.startswith("/client/"):
            if LIMITEUR_CODES.bloque(self._ip()):
                return self._envoyer(429, _page("Trop d'essais",
                                                "<p>Trop de liens invalides depuis cette adresse. "
                                                "Réessaie dans 15 minutes.</p>", connecte=False))
            morceaux = chemin.strip("/").split("/")
            brut = unquote(morceaux[1] if len(morceaux) > 1 else "").strip()
            nom = core.vendeur_par_code_acces(DB_CLIENT, brut.upper())
            if not nom:
                # pas un code vendeur : peut-etre le portail d'un client (slug)
                client = core.client_par_slug(DB_CLIENT, brut.lower())
                if client and len(morceaux) == 2:
                    LIMITEUR_CODES.reussite(self._ip())
                    if log:
                        log.info("portail client ouvert (%s)", client["slug"])
                    return self._envoyer(200, page_portail_client(client, self._session()))
                if client and len(morceaux) == 3 and morceaux[2] == "securite":
                    LIMITEUR_CODES.reussite(self._ip())
                    return self._envoyer(200, page_securite_client(client, self._session()))
                LIMITEUR_CODES.echec(self._ip())
                return self._envoyer(404, _page("Lien invalide",
                                                "<p>Ce lien d'accès n'est plus valable. "
                                                "Demandez-en un nouveau à votre vendeur.</p>",
                                                connecte=False, entete="📶 Mon service"))
            code = brut.upper()
            LIMITEUR_CODES.reussite(self._ip())
            donnees = donnees_client(nom)
            if len(morceaux) > 2 and morceaux[2] == "etat":
                return self._json(200, {"empreinte": empreinte_client(donnees)})
            if len(morceaux) > 2 and morceaux[2] == "pdf":
                import pdf_fiche
                fichier = pdf_fiche.construire(f"Fiche {donnees['petit_nom']} - {donnees['wifi']}",
                                               lignes_rapport(donnees))
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition",
                                 f'attachment; filename="fiche-{donnees["nom"]}.pdf"')
                self.send_header("Content-Length", str(len(fichier)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return self.wfile.write(fichier)
            if log:
                log.info("espace client ouvert (code %s…)", code[:3])
            noms = None
            if CLIENT_MONTRE_VENDEURS:
                noms = [f"{x['numero']} {x['nom']}" for x in core.fiches_tous(DB_CLIENT)]
            return self._envoyer(200, page_client(donnees, noms))

        if chemin == "/login" and not self._session():
            return self._envoyer(200, page_login())

        if chemin == "/healthz":
            return self._json(200, {"ok": True, "heure": datetime.now().isoformat(timespec="seconds")})

        if chemin.startswith("/api/"):
            return self._api(chemin)

        if chemin == "/logout":
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", "sess=; Max-Age=0; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if not self._session():
            return self._rediriger("/")

        if chemin == "/dashboard":
            bots = etat_bots()
            fiches = core.fiches_tous(DB_CLIENT)
            requete = parse_qs(urlparse(self.path).query)
            zone_etat = (requete.get("zone") or [""])[0].strip()
            flash = ""
            if (requete.get("fait") or [""])[0] == "client":
                nom = (requete.get("nom") or [""])[0]
                flash = (f"✅ Client {nom} créé : il figure dans l'arborescence, "
                         f"0 vendeur pour l'instant.")
            return self._envoyer(200, page_bord(fiches, bots, alertes(bots),
                                                etat_agents(), core.zones(DB_CLIENT),
                                                core.approbations(DB_CLIENT),
                                                core.services(DB_CLIENT), flash=flash,
                                                etat_service=etat_consolide(zone_etat),
                                                zone_etat=zone_etat))

        if chemin == "/securite":
            if log:
                log.info("referentiel de securite ouvert")
            return self._envoyer(200, page_securite(True))

        if chemin == "/agent.md":
            import fiche_agent
            corps = fiche_agent.en_markdown().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="fiche-agent.md"')
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(corps)

        if chemin == "/agent":
            return self._envoyer(200, page_agent(True))

        if chemin.startswith("/vendeur/"):
            identifiant = unquote(chemin.split("/", 2)[2]).strip()
            nom = core.vendeur_par_numero(DB_CLIENT, identifiant)
            if not nom:
                return self._envoyer(404, _page("Introuvable", "<p>Vendeur inconnu.</p>"))
            fiche = core.fiche_vendeur(DB_CLIENT, nom)
            fiche["ventes"] = core.ventes_periodes(DB_CLIENT, nom)
            fiche["pertes"] = core.pertes_periodes(DB_CLIENT, nom)
            requete = parse_qs(urlparse(self.path).query)
            fait = (requete.get("fait") or [""])[0]
            flash = {"sauvegarde": "Fiche enregistrée.", "retabli": "Fiche rétablie."
                     }.get(fait, "")
            return self._envoyer(200, page_vendeur(
                fiche, core.code_acces(DB_CLIENT, nom),
                core.sessions_vendeur(DB_CLIENT, nom),
                infos_service(core.fiches_tous(DB_CLIENT)),
                core.libelle(fiche.get("wifi") or BOT_LABEL, fiche["zone"], fiche["nom"], fiche["prenom"]),
                core.derniers_tickets(DB_CLIENT, nom),
                flash, (requete.get("err") or [""])[0] == "1",
                core.slug_service(fiche.get("wifi") or BOT_LABEL, fiche["zone"])))

        return self._envoyer(404, _page("Introuvable", "<p>Page inconnue.</p>"))

    def do_POST(self) -> None:
        ip = self._ip()
        longueur = int(self.headers.get("Content-Length") or 0)
        if longueur > 65536:
            return self._envoyer(413, page_login("Requête trop grosse."))
        brut = self.rfile.read(longueur) if longueur else b""   # toujours vider le corps
        chemin = urlparse(self.path).path
        # meme exception que GET : demander une reinitialisation reste possible quand le
        # limiteur a bloque l'adresse apres trop de mauvais mots de passe.
        reinit = chemin == "/client/reinit" or chemin.startswith("/client/reinit/")
        if LIMITEUR.bloque(ip) and not reinit:
            return self._envoyer(429, page_login("Adresse bloquée après trop d'essais."),
                                 {"Connection": "close"})
        donnees = parse_qs(brut.decode("utf-8", "replace"))
        if chemin.startswith("/api/"):
            # API machine : le corps JSON est lu par _api, pas les formulaires
            return self._api(chemin, brut)
        if chemin == "/login":
            return self._post_login(ip, donnees)
        if chemin == "/client/nouveau":
            return self._post_client_nouveau(donnees)
        if chemin == "/routeurs":
            return self._post_routeur(donnees)
        if chemin == "/client/login":
            return self._post_client_login(donnees)
        if chemin == "/client/reinit":
            return self._post_demande_reinit(donnees)
        if chemin.startswith("/client/reinit/"):
            return self._post_nouveau_mdp_reinit(chemin, donnees)
        if chemin == "/comptes":
            return self._post_comptes(donnees)
        if chemin == "/comptes/routeurs":
            return self._post_routeurs_clients(donnees)
        if chemin.startswith("/service/"):
            return self._post_service(chemin, donnees)
        if chemin.startswith("/vendeur/"):
            return self._post_vendeur(chemin, donnees)
        return self._envoyer(404, _page("Introuvable", "<p>Page inconnue.</p>"))

    # -- ecritures web : la session est obligatoire (cookie HttpOnly SameSite=Strict) --
    @staticmethod
    def _champ(donnees: dict, nom: str) -> str:
        return (donnees.get(nom) or [""])[0].strip()

    def _post_login(self, ip: str, donnees: dict) -> None:
        mot_de_passe = self._champ(donnees, "mot_de_passe")

        # 1) compte du client, s'il a ete defini depuis la surveillance (il prime sur le .env)
        if core.verifier_mot_de_passe_admin(DB_CLIENT, BOT_LABEL, mot_de_passe):
            LIMITEUR.reussite(ip)
            if log:
                log.info("connexion admin acceptee depuis %s (compte du client)", ip)
            evts.publier("ACCES_AUTORISE", "", 0, f"origine=portail | ip={ip} | role=admin | base",
                         bot_id="portail")
            return self._rediriger("/dashboard", jeton())

        # 2) repli : mot de passe du .env, seulement si aucun compte client n'existe
        aucun_compte = not core.compte_admin(DB_CLIENT, core.cle_compte_admin(DB_CLIENT, BOT_LABEL))
        if aucun_compte and ADMIN_PASSWORD_HASH and auth.verifier(mot_de_passe, ADMIN_PASSWORD_HASH):
            LIMITEUR.reussite(ip)
            if log:
                log.info("connexion admin acceptee depuis %s", ip)
            evts.publier("ACCES_AUTORISE", "", 0, f"origine=portail | ip={ip} | role=admin",
                         bot_id="portail")
            return self._rediriger("/dashboard", jeton())

        essais = LIMITEUR.echec(ip)
        if log:
            log.warning("echec de connexion depuis %s (essai %s)", ip, essais)
        evts.acces_refuse("portail", f"ip={ip}", f"mot de passe incorrect ({essais}/5)")
        if LIMITEUR.bloque(ip):
            evts.acces_refuse("portail", f"ip={ip}", "adresse bloquee 15 minutes")
            return self._envoyer(429, page_login("Trop d'essais : adresse bloquée 15 minutes."))
        return self._envoyer(401, page_login(f"Mot de passe incorrect ({essais}/5)."))

    def _post_client_login(self, donnees: dict) -> None:
        """Connexion du client : creation de son mot de passe ou verification."""
        wifi = self._champ(donnees, "wifi").upper()
        action = self._champ(donnees, "action")
        fiche = core.client_wifi(DB_CLIENT, wifi) if wifi else None
        if not fiche:
            return self._envoyer(404, _page("Client inconnu",
                                            "<p>Ce Wi-Fi n'existe pas sur cette plateforme.</p>",
                                            connecte=False))
        wifi = fiche["nom_wifi"]
        ip = self._ip()
        if LIMITEUR.bloque(ip):
            return self._envoyer(429, page_login("Trop d'essais : adresse bloquée 15 minutes."))
        mdp = self._champ(donnees, "mdp")
        # verrou par COMPTE : cinq echecs bloquent ce client 15 minutes, meme depuis
        # plusieurs adresses (le limiteur par IP ne voit qu'une adresse a la fois).
        if action != "creer":
            attente = core.blocage_compte_client(DB_CLIENT, wifi)
            if attente:
                return self._envoyer(429, page_compte_bloque(wifi, attente))
        # page de retour demandee par le lien /s/<code> : garde le client sur SON service
        suite = suite_client(self._champ(donnees, "suite"))
        retour = "" if suite == "/mon-espace" else f"&suite={quote(suite)}"
        if action == "creer":
            source = self._champ(donnees, "source") or "nouveau"
            if source == "routeur":
                # premier choix : le mot de passe du routeur MikroTik du client
                mdp = core.mot_de_passe_mikrotik(DB_CLIENT, wifi)
                if not mdp:
                    return self._rediriger(f"/client/login?wifi={wifi}{retour}&err="
                                           + quote("Aucun mot de passe de routeur enregistré pour "
                                                   "ce client : choisissez « créer un nouveau mot "
                                                   "de passe »."))
            elif source == "wifi":
                # premier choix : garder le mot de passe qu'il utilise deja sur son Wi-Fi
                mdp = core.mot_de_passe_wifi(DB_CLIENT, wifi)
                if not mdp:
                    return self._rediriger(f"/client/login?wifi={wifi}{retour}&err="
                                           + quote("Aucun mot de passe Wi-Fi enregistré pour ce "
                                                   "service : choisissez « créer un nouveau mot "
                                                   "de passe »."))
            elif mdp != self._champ(donnees, "mdp2"):
                return self._rediriger(f"/client/login?wifi={wifi}{retour}"
                                       "&err=Les deux mots de passe ne correspondent pas.")
            ok, msg = core.definir_mot_de_passe_client(DB_CLIENT, wifi, mdp, par=f"client:{ip}")
            if not ok:
                return self._rediriger(f"/client/login?wifi={wifi}{retour}&err={quote(msg)}")
            core.reussite_connexion_client(DB_CLIENT, wifi)
            evts.publier("MOT_DE_PASSE_CLIENT", wifi, 0,
                         f"cree ({source}) | ip={ip}", bot_id="portail")
            if log:
                log.info("mot de passe client cree pour %s (%s)", wifi, source)
        else:
            if not core.verifier_mot_de_passe_client(DB_CLIENT, wifi, mdp):
                restants, blocage = core.echec_connexion_client(DB_CLIENT, wifi)
                essais = LIMITEUR.echec(ip)
                evts.acces_refuse("portail", f"client={wifi}",
                                  f"mot de passe client incorrect ({essais}/5, "
                                  f"compte {core.MAX_ECHECS_COMPTE - restants}/"
                                  f"{core.MAX_ECHECS_COMPTE})")
                if blocage:
                    if log:
                        log.warning("compte client %s bloque apres %s echecs depuis %s",
                                    wifi, core.MAX_ECHECS_COMPTE, ip)
                    return self._envoyer(429, page_compte_bloque(wifi, blocage))
                if LIMITEUR.bloque(ip):
                    return self._envoyer(429, page_login(
                        "Trop d'essais : adresse bloquée 15 minutes."))
                return self._rediriger(f"/client/login?wifi={wifi}{retour}"
                                       f"&err=Mot de passe incorrect ({essais}/5, "
                                       f"compte : {restants} essai(s) restant(s)).")
            LIMITEUR.reussite(ip)
            core.reussite_connexion_client(DB_CLIENT, wifi)
            evts.publier("CONNEXION_CLIENT", wifi, 0, f"ip={ip}", bot_id="portail")
            if log:
                log.info("connexion client acceptee : %s depuis %s", wifi, ip)
        return self._rediriger(suite, jeton_client(wifi), "sesscli")

    def _post_demande_reinit(self, donnees: dict) -> None:
        """Client : cree une demande de reinitialisation. Aucun mot de passe n'est touche.

        Le navigateur du client n'obtient ici qu'un droit de DEMANDER : la suite exige une
        approbation depuis une session administrateur.
        """
        wifi = self._champ(donnees, "wifi").upper()
        fiche = core.client_wifi(DB_CLIENT, wifi) if wifi else None
        if not fiche:
            return self._envoyer(404, _page("Client inconnu",
                                            "<p>Ce Wi-Fi n'existe pas sur cette plateforme.</p>",
                                            connecte=False))
        ip = self._ip()
        ok, msg, identifiant = core.creer_demande_reinit(DB_CLIENT, fiche["nom_wifi"], ip)
        if ok:
            # un evenement sur le bus : le bot de surveillance previent ses abonnes
            evts.publier("DEMANDE_REINIT", fiche["nom_wifi"], 0,
                         f"demande #{identifiant} | ip={ip}", bot_id="portail")
            if log:
                log.info("demande de reinitialisation #%s pour %s depuis %s",
                         identifiant, fiche["nom_wifi"], ip)
        elif log:
            log.warning("demande de reinitialisation refusee pour %s depuis %s : %s",
                        fiche["nom_wifi"], ip, msg)
        parametre = "fait" if ok else "err"
        return self._rediriger(f"/client/reinit?wifi={quote(fiche['nom_wifi'])}"
                               f"&{parametre}={quote(msg)}")

    def _post_nouveau_mdp_reinit(self, chemin: str, donnees: dict) -> None:
        """Client : consomme le lien a usage unique et enregistre SON nouveau mot de passe."""
        jeton = unquote(chemin[len("/client/reinit/"):]).strip()
        infos = core.jeton_reinit_valide(DB_CLIENT, jeton)
        if not infos:
            return self._envoyer(410, page_lien_expire())
        fiche = core.client_wifi(DB_CLIENT, infos["nom_wifi"]) or {"nom_wifi": infos["nom_wifi"]}
        minutes = max(1, (int(infos["expire_ts"]) - int(time.time())) // 60)
        mdp = self._champ(donnees, "mdp")
        mdp2 = self._champ(donnees, "mdp2")
        if len(mdp) < 8:
            return self._envoyer(400, page_nouveau_mdp_reinit(
                fiche, jeton, minutes, "8 caractères minimum."))
        if mdp != mdp2:
            return self._envoyer(400, page_nouveau_mdp_reinit(
                fiche, jeton, minutes, "Les deux mots de passe ne correspondent pas."))
        # validation faite : le jeton est consomme atomiquement AVANT l'ecriture
        nom = core.consommer_jeton_reinit(DB_CLIENT, jeton)
        if not nom:
            return self._envoyer(410, page_lien_expire())
        ip = self._ip()
        ok, msg = core.definir_mot_de_passe_client(DB_CLIENT, nom, mdp, par=f"reinit:{ip}"[:40])
        if not ok:
            if log:
                log.warning("reinitialisation de %s : ecriture refusee (%s)", nom, msg)
            return self._envoyer(410, page_lien_expire())
        evts.publier("MOT_DE_PASSE_CLIENT", nom, 0,
                     f"reinitialise par lien | ip={ip}", bot_id="portail")
        if log:
            log.info("mot de passe client reinitialise par lien : %s depuis %s", nom, ip)
        return self._rediriger(f"/client/login?wifi={quote(nom)}&fait=" + quote(
            "Mot de passe réinitialisé : entrez-le pour vous connecter."))

    def _post_comptes(self, donnees: dict) -> None:
        """Administrateur : regenerer ou retirer le mot de passe d'un client."""
        if not self._session():
            return self._rediriger("/")
        action = self._champ(donnees, "action")
        wifi = self._champ(donnees, "wifi").upper()
        if action in ("approuver_reinit", "refuser_reinit"):
            try:
                identifiant = int(self._champ(donnees, "id") or 0)
            except ValueError:
                identifiant = 0
            if action == "refuser_reinit":
                fait = core.refuser_demande_reinit(DB_CLIENT, identifiant,
                                                   par=f"admin:{self._ip()}")
                evts.publier("REINIT_REFUSEE", "", 0,
                             f"demande #{identifiant} refusee | ip={self._ip()}",
                             bot_id="portail")
                if log:
                    log.info("demande de reinitialisation #%s refusee (%s)", identifiant, fait)
                return self._rediriger("/comptes?fait=refusee" if fait else "/comptes?fait=deja")
            ok, msg, infos = core.approuver_demande_reinit(DB_CLIENT, identifiant,
                                                           par=f"admin:{self._ip()}")
            if not ok or not infos:
                if log:
                    log.info("demande de reinitialisation #%s non approuvee : %s",
                             identifiant, msg)
                return self._rediriger("/comptes?fait=deja")
            evts.publier("REINIT_APPROUVEE", infos["nom_wifi"], 0,
                         f"demande #{identifiant} approuvee | ip={self._ip()}",
                         bot_id="portail")
            if log:
                log.info("lien de reinitialisation cree pour %s (demande #%s)",
                         infos["nom_wifi"], identifiant)
            # le jeton en clair n'existe que dans cette reponse : jamais en base, jamais
            # dans le journal
            lien = (f"{self._adresse_publique()}/client/reinit/"
                    f"{quote(infos['jeton'], safe='')}")
            expire_txt = datetime.fromtimestamp(infos["expire_ts"]).strftime("%d/%m/%Y %H:%M")
            return self._envoyer(200, page_lien_reinit(lien, infos["nom_wifi"],
                                                       expire_txt, msg))
        if action == "retirer":
            fait = core.supprimer_mot_de_passe_client(DB_CLIENT, wifi)
            evts.publier("MOT_DE_PASSE_CLIENT", wifi, 0,
                         f"retire par l'admin | ip={self._ip()}", bot_id="portail")
            return self._rediriger("/comptes?fait=retire" if fait else "/comptes?fait=refus")
        if action == "regenerer":
            mdp = core.generer_mot_de_passe()
            ok, msg = core.definir_mot_de_passe_client(DB_CLIENT, wifi, mdp, par="admin")
            evts.publier("MOT_DE_PASSE_CLIENT", wifi, 0,
                         f"regenere par l'admin | ip={self._ip()}", bot_id="portail")
            if log:
                log.info("mot de passe client regenere pour %s : %s", wifi, ok)
            return self._rediriger("/comptes?fait=regenere" if ok else "/comptes?fait=refus")
        return self._rediriger("/comptes")

    def _post_routeurs_clients(self, donnees: dict) -> None:
        """Administrateur : enregistre ou retire le routeur MikroTik d'un client."""
        if not self._session():
            return self._rediriger("/")
        action = self._champ(donnees, "action")
        wifi = self._champ(donnees, "wifi").upper()
        if action == "retirer":
            fait = core.supprimer_routeur_client(DB_CLIENT, wifi)
            evts.publier("ROUTEUR_CLIENT", wifi, 0, f"retire | ip={self._ip()}",
                         bot_id="portail")
            return self._rediriger("/comptes/routeurs?fait="
                                   + ("retire" if fait else "refus"))
        hote = self._champ(donnees, "hote")
        utilisateur = self._champ(donnees, "utilisateur")
        mot_de_passe = self._champ(donnees, "mot_de_passe")
        ok, message = core.definir_routeur_client(DB_CLIENT, wifi, hote, utilisateur, mot_de_passe)
        if log:
            log.info("routeur client %s : hote=%s (%s)", wifi, hote or "-", "ok" if ok else message)
        evts.publier("ROUTEUR_CLIENT", wifi, 0,
                     f"enregistre | hote={hote or '-'} | ip={self._ip()}", bot_id="portail")
        return self._rediriger("/comptes/routeurs?fait=" + ("enregistre" if ok else "refus"))

    def _post_routeur(self, donnees: dict) -> None:
        """Enregistre ou retire le routeur d'une zone (session obligatoire)."""
        if not self._session():
            return self._rediriger("/")
        action = self._champ(donnees, "action")
        zone = self._champ(donnees, "zone")
        if action == "supprimer":
            fait = core.supprimer_routeur(DB_CLIENT, zone)
            evts.publier("ROUTEUR_SUPPRIME" if fait else "ROUTEUR_INCONNU", zone, 0,
                         f"origine=portail | ip={self._ip()}", bot_id="portail")
            if log:
                log.info("routeur %s retire : %s", zone, fait)
            return self._rediriger("/routeurs?fait=supprime" if fait
                                   else "/routeurs?fait=refus")
        ok, msg = core.definir_routeur(DB_CLIENT, zone, self._champ(donnees, "hote"),
                                       self._champ(donnees, "port") or 8728,
                                       self._champ(donnees, "utilisateur"))
        evts.publier("ROUTEUR_ENREGISTRE" if ok else "ROUTEUR_REFUSE", zone, 0,
                     f"origine=portail | ip={self._ip()} | {msg}", bot_id="portail")
        if log:
            log.info("routeur %s : %s", zone, msg)
        return self._rediriger("/routeurs?fait=enregistre" if ok else "/routeurs?fait=refus")

    def _post_client_nouveau(self, donnees: dict) -> None:
        """Cree un client (Wi-Fi + ville/zone) : il apparait dans l'arborescence."""
        if not self._session():
            return self._rediriger("/")
        champs = {c: self._champ(donnees, c) for c in
                  ("nom_wifi", "ville", "nom_client", "prenom_client", "civilite", "telephone")}
        if not champs["nom_wifi"] or not champs["ville"]:
            return self._envoyer(200, page_client_nouveau(
                champs, "Le nom du Wi-Fi et la ville/zone sont obligatoires."))
        # la civilite n'est pas un ornement : une fiche sans titre est une fiche
        # incomplete, et la retrouver plus tard demande de rouvrir le formulaire.
        if core.normaliser_civilite(champs["civilite"]) not in core.CIVILITES_CLIENT:
            return self._envoyer(200, page_client_nouveau(
                champs, "Choisissez la civilité du client : Mr, Mme ou Mlle."))
        ok, message = core.definir_client_wifi(DB_CLIENT, champs["nom_wifi"],
                                               champs["ville"], champs["nom_client"],
                                               champs["prenom_client"], champs["civilite"],
                                               champs["telephone"])
        if not ok:
            return self._envoyer(200, page_client_nouveau(champs, message))
        if log:
            log.info("client %s cree depuis le web (zone %s)", champs["nom_wifi"],
                     champs["ville"])
        evts.publier("CLIENT_CREE", champs["nom_wifi"], 0,
                     f"origine=portail | zone={champs['ville']}", bot_id="portail")
        return self._rediriger(f"/dashboard?fait=client&nom={quote(champs['nom_wifi'])}")

    def _post_service(self, chemin: str, donnees: dict) -> None:
        if not self._session():
            return self._rediriger("/")
        slug = unquote(chemin.strip("/").split("/", 1)[1]).strip("/").lower()
        service = core.service_par_slug(DB_CLIENT, slug)
        if not service:
            return self._envoyer(404, _page("Service inconnu", "<p>Service inconnu.</p>"))
        action = self._champ(donnees, "action")
        nom = core.normaliser(self._champ(donnees, "nom"))
        if not nom:
            return self._rediriger(f"/service/{slug}?err=1")

        if action == "enregistrer":
            ok, msg = core.creer_vendeur(
                DB_CLIENT, nom, self._champ(donnees, "telephone"), service["zone"],
                self._champ(donnees, "prenom"), self._champ(donnees, "email"),
                service["wifi"], "", self._champ(donnees, "tablette"))
            if not ok:
                if log:
                    log.warning("creation refusee depuis le web (%s) : %s", nom, msg)
                return self._rediriger(f"/service/{slug}?err=1")
            if log:
                log.info("vendeur %s cree depuis le web (%s)", nom, slug)
            evts.publier("VENDEUR_CREE", nom, 0, f"origine=portail | service={slug}", bot_id="portail")
            return self._rediriger(f"/service/{slug}?fait=enregistre&nom={quote(nom)}")

        # toute autre action ne touche qu'un vendeur de CE service
        if not core.vendeur_dans_service(DB_CLIENT, nom, service):
            if log:
                log.warning("action web refusee : %s hors du service %s", nom, slug)
            return self._rediriger(f"/service/{slug}?err=1")

        if action == "sauvegarder":
            champs = {c: self._champ(donnees, c) for c in ("prenom", "telephone", "email", "tablette")}
            ok, _ = core.maj_vendeur(DB_CLIENT, nom, champs)
            if ok:
                evts.publier("VENDEUR_MODIFIE", nom, 0,
                             f"origine=portail | service={slug} | tablette={champs.get('tablette') or '-'}",
                             bot_id="portail")
            cible = (f"/service/{slug}?fait=sauvegarde&nom={quote(nom)}" if ok
                     else f"/service/{slug}?err=1")
            return self._rediriger(cible)
        if action == "supprimer":
            ok, _ = core.supprimer_vendeur(DB_CLIENT, nom)
            if log:
                log.info("suppression web de %s (%s) : %s", nom, slug, ok)
            if ok:
                evts.publier("VENDEUR_SUPPRIME", nom, 0, f"origine=portail | service={slug}",
                             bot_id="portail")
            return self._rediriger(f"/service/{slug}?fait=supprime&nom={quote(nom)}" if ok
                                   else f"/service/{slug}?err=1")
        if action == "retablir":
            ok, _ = core.retablir_vendeur(DB_CLIENT, nom)
            return self._rediriger(f"/service/{slug}?fait=retabli&nom={quote(nom)}" if ok
                                   else f"/service/{slug}?err=1")
        return self._rediriger(f"/service/{slug}")

    def _post_vendeur(self, chemin: str, donnees: dict) -> None:
        if not self._session():
            return self._rediriger("/")
        identifiant = unquote(chemin.split("/", 2)[2]).strip()
        nom = core.vendeur_par_numero(DB_CLIENT, identifiant)
        if not nom:
            return self._envoyer(404, _page("Introuvable", "<p>Vendeur inconnu.</p>"))
        fiche = core.fiche_vendeur(DB_CLIENT, nom)
        cible = fiche["numero"] if fiche["numero"] != "—" else quote(nom)
        action = self._champ(donnees, "action")

        if action == "sauvegarder":
            champs = {c: self._champ(donnees, c)
                      for c in ("nom", "prenom", "telephone", "email", "civilite")}
            ok, msg = core.maj_vendeur(DB_CLIENT, nom, champs)
            if not ok:
                if log:
                    log.warning("sauvegarde refusee (%s) : %s", nom, msg)
                return self._rediriger(f"/vendeur/{cible}?err=1")
            if log:
                log.info("fiche %s sauvegardee depuis le web", nom)
            return self._rediriger(f"/vendeur/{cible}?fait=sauvegarde")

        if action == "supprimer":
            slug = core.slug_service(fiche.get("wifi") or BOT_LABEL, fiche["zone"])
            ok, _ = core.supprimer_vendeur(DB_CLIENT, nom)
            if log:
                log.info("suppression web de %s : %s", nom, ok)
            return self._rediriger(f"/service/{slug}?fait=supprime&nom={quote(nom)}" if ok
                                   else f"/vendeur/{cible}?err=1")
        return self._rediriger(f"/vendeur/{cible}")

    def _api(self, chemin: str, corps: bytes = b"") -> None:
        """API machine : chaque agent ne recoit que SON perimetre et que ses droits.

        Le jeton nomme porte `portee` (tous, WIFI:<NOM>, ZONE:<ZONE>) et `droits`
        (lecture, plus `reinitialiser` s'il est demande). Les fiches rendues sont
        publiques : jamais un mot de passe vendeur ni un code d'acces. Une session
        administrateur ouverte dans le navigateur garde l'acces complet.
        """
        jeton_api = self.headers.get("X-Api-Token", "")
        fiche = None
        if jeton_api and API_TOKEN and hmac.compare_digest(jeton_api, API_TOKEN):
            # jeton historique du .env : lecture seule, comme un jeton nomme sans droits.
            # Reinitialiser exige un jeton nomme qui porte ce droit explicitement.
            fiche = {"nom": "env", "portee": "",
                     "droits": ",".join(sorted(core.DROITS_API_LECTURE))}
        if fiche is None and jeton_api:
            fiche = core.verifier_jeton_api(DB_CLIENT, jeton_api)
        if fiche is None and self._session():
            fiche = {"nom": "session", "portee": "",
                     "droits": ",".join(sorted(core.DROITS_API))}
        if fiche is None:
            if log:
                log.warning("API refusee (non authentifiee) depuis %s : %s", self._ip(), chemin)
            return self._json(401, {"erreur": "authentification requise"})

        droits = core.droits_jeton(fiche)
        perimetre = core.perimetre_clients(DB_CLIENT, fiche.get("portee", ""))

        def refuse(droit: str) -> bool:
            """Refuse si le droit manque : un agent n'herite jamais d'un droit implicite."""
            if droit in droits:
                return False
            self._json(403, {"erreur": f"droit « {droit} » absent pour ce jeton",
                             "jeton": fiche["nom"]})
            return True

        def lecture() -> bool:
            if self.command in ("GET", "HEAD"):
                return True
            self._json(405, {"erreur": "methode non autorisee sur cette route"})
            return False

        if chemin == "/api/etat":
            if refuse("etat") or not lecture():
                return
            vendeurs = core.vendeurs_du_perimetre(DB_CLIENT, perimetre)
            return self._json(200, {"bots": etat_bots(), "vendeurs": vendeurs,
                                    "clients": len(perimetre) if perimetre is not None
                                    else len(core.lignes_clients_wifi(DB_CLIENT)),
                                    "perimetre": fiche.get("portee", ""),
                                    "heure": datetime.now().isoformat(timespec="seconds")})
        if chemin == "/api/vendeurs":
            if refuse("vendeurs") or not lecture():
                return
            return self._json(200, {"vendeurs": core.vendeurs_du_perimetre(DB_CLIENT, perimetre),
                                    "perimetre": fiche.get("portee", "")})
        if chemin == "/api/agents":
            if refuse("agents") or not lecture():
                return
            zones = sorted({(c["ville"] or "").upper()
                            for c in core.lignes_clients_wifi(DB_CLIENT)
                            if c["ville"] and (perimetre is None or c["nom_wifi"] in perimetre)})
            return self._json(200, {"agents": etat_agents(), "zones": zones})
        if chemin == "/api/approbations":
            # actions globales (suppressions, messages) : hors perimetre client
            if refuse("approbations") or not lecture():
                return
            if perimetre is not None:
                return self._json(403, {"erreur": "route globale : jeton non perimetre"})
            return self._json(200, {"en_attente": core.approbations(DB_CLIENT)})
        if chemin == "/api/historique":
            if refuse("historique") or not lecture():
                return
            return self._json(200, {"vendeurs": core.historique_vendeurs(DB_CLIENT, perimetre),
                                    "perimetre": fiche.get("portee", "")})
        if chemin == "/api/rang":
            if refuse("rang") or not lecture():
                return
            return self._json(200, {**core.classement_agents(DB_CLIENT, perimetre),
                                    "perimetre": fiche.get("portee", "")})
        if chemin == "/api/zones":
            if refuse("zones") or not lecture():
                return
            return self._json(200, {"zones": core.zones_du_perimetre(DB_CLIENT, perimetre),
                                    "perimetre": fiche.get("portee", "")})
        if chemin == "/api/reinitialiser":
            if self.command != "POST":
                return self._json(405, {"erreur": "POST attendu"})
            if refuse("reinitialiser"):
                return
            try:
                charge = json.loads(corps.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"erreur": "JSON invalide"})
            if not isinstance(charge, dict):
                charge = {}
            try:
                ident_approbation = int(charge.get("approbation") or 0)
            except (TypeError, ValueError):
                ident_approbation = 0
            cible = str(charge.get("client") or "").strip()
            if not ident_approbation:
                # Aucun reset sans un ✅ humain : le jeton seul ne suffit pas.
                return self._json(428, {
                    "erreur": "validation humaine requise : joindre l'identifiant de "
                              "l'approbation REINITIALISER_CLIENT validée",
                    "comment": "demander via le bot, valider dans ⏳ Validations, puis "
                               "rappeler cette route avec {\"client\", \"approbation\"}"})
            if perimetre is not None:
                if not perimetre:
                    return self._json(403, {"erreur": "perimetre sans client"})
                if cible and core.normaliser(cible, 24) not in perimetre:
                    return self._json(403, {"erreur": "client hors de votre perimetre"})
                if not cible:
                    if len(perimetre) != 1:
                        return self._json(400, {"erreur": "client requis : plusieurs clients "
                                                          "dans ce perimetre"})
                    cible = perimetre[0]
            if not cible:
                return self._json(400, {"erreur": "client requis"})
            fiche_client = core.client_wifi(DB_CLIENT, cible)
            if not fiche_client:
                return self._json(404, {"erreur": "client inconnu"})
            nom = fiche_client["nom_wifi"]
            ok, msg, infos = core.reinitialiser_sous_approbation(
                DB_CLIENT, ident_approbation, nom, ip=self._ip(), par=f"agent:{fiche['nom']}",
                limite_ip=False)
            if not ok or not infos:
                return self._json(409, {"erreur": msg})
            lien = (f"{self._adresse_publique()}/client/reinit/"
                    f"{quote(infos['jeton'], safe='')}")
            evts.publier("REINIT_APPROUVEE", nom, 0,
                         f"approbation #{ident_approbation} appliquee par l'agent "
                         f"{fiche['nom']} | ip={self._ip()}", bot_id="portail")
            if log:
                log.info("lien de reinitialisation cree pour %s (approbation #%s, agent %s)",
                         nom, ident_approbation, fiche["nom"])
            return self._json(200, {
                "client": nom,
                "lien": lien,
                "expire_le": datetime.fromtimestamp(infos["expire_ts"]).isoformat(timespec="seconds"),
                "message": "Lien a usage unique valable 15 minutes : transmettez-le au client."})
        return self._json(404, {"erreur": "route inconnue"})


# --------------------------------------------------------------- donnees ---
def etat_bots() -> list[dict]:
    """Etat des bots depuis le service local de surveillance (jamais bloquant)."""
    try:
        import httpx
        reponse = httpx.get(f"{MONITOR_URL}/bots", timeout=1.5)
        if reponse.status_code == 200:
            return reponse.json().get("bots", [])
    except Exception:
        pass
    return []


def etat_agents() -> list[dict]:
    """Sante des agents publiee par le service de surveillance (jamais bloquant)."""
    try:
        import httpx
        reponse = httpx.get(f"{MONITOR_URL}/agents", timeout=1.5)
        if reponse.status_code == 200:
            return reponse.json().get("agents", [])
    except Exception:
        pass
    return []


def alertes(bots: list[dict] | None = None) -> list[str]:
    messages = []
    for bot in (bots if bots is not None else etat_bots()):
        if bot.get("demarrage"):
            continue                    # contact d'avant demarrage : rien a conclure
        if not bot.get("online"):
            messages.append(f"{bot['name']} hors ligne (dernier contact : {bot.get('age_s')} s)")
    for fiche in core.fiches_tous(DB_CLIENT):
        if fiche["dette"] > 0:
            messages.append(f"{fiche['numero']} {fiche['nom']} doit {fiche['dette']:.0f} F")
    return messages


def servir(port: int = PORT, bind: str = BIND) -> ThreadingHTTPServer:
    core.init_db(DB_CLIENT)      # applique les migrations en attente (numero, code_acces...)
    serveur = ThreadingHTTPServer((bind, port), Portail)
    serveur.daemon_threads = True
    threading.Thread(target=_battement_agent, daemon=True).start()
    log and log.info("portail admin sur http://%s:%s", bind, port)
    return serveur


def _battement_agent() -> None:
    """Le portail est un agent comme les autres : il dit qu'il tourne."""
    import agents_sante
    while True:
        try:
            agents_sante.battre("portail", "Agent Portail", "actif",
                                f"{len(core.fiches_tous(DB_CLIENT))} fiche(s)")
        except Exception:
            pass
        time.sleep(60)


def main() -> None:
    # Une seule instance : sans ce verrou, deux portails se disputent le port 8100
    # (Windows accepte les deux bind) et le trafic part sur un serveur fantome.
    chemin_verrou = verrou.prendre_verrou(BASE / "portail.lock")
    serveur = None
    try:
        serveur = servir()
        serveur.serve_forever()
    except KeyboardInterrupt:
        if serveur:
            serveur.shutdown()
    finally:
        verrou.liberer(chemin_verrou)


if __name__ == "__main__":
    main()
