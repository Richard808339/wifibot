# Déploiement VPS (Ubuntu/Debian)

## 1. Ce qu'il faut régler AVANT de démarrer sur le VPS

**Un seul process par jeton Telegram.** Si le bot tourne encore sur le PC Windows avec le même
jeton, les deux vont se battre : `409 Conflict` et messages perdus (c'est exactement ce qu'on a
vécu). Deux choix :

- garder le bot sur le VPS → désactiver le démarrage local
  (`demarrer_tout.vbs` renommé `.vbs.disabled`, et arrêter les process) ;
- garder le local → régénérer un jeton dédié au VPS via @BotFather et le mettre dans
  `/etc/wifibot/wifibot.env`, puis mettre à jour `config.py` local.

`MikroTik` / `Mikhmon` : **ces paramètres n'existent pas dans ce projet** (le bot gère vendeurs,
tickets, coûts, versements). Il n'y a donc rien à renseigner pour eux.

## 2. Envoi des fichiers (depuis Windows)

    cd C:\Users\HP\Bureau\WifiBot
    .\deploy\push.ps1

Le script utilise l'alias SSH `contabo-vps` déjà présent dans `~/.ssh/config`
(`31.220.75.0`, utilisateur `hermesadm`, clé `contabo_vmi3754782`), copie le projet dans
`/tmp/wifibot-upload` puis lance l'installateur.

Le `.env` local **est envoyé** par `push.ps1` puis installé en `/etc/wifibot/wifibot.env`
(root:wifibot `0640`) ; il n'est pas copié dans `/opt/wifibot`. `config.py` ne contient plus aucun
jeton et refuse de démarrer si la variable manque.

`push.ps1` coupe aussi les bots locaux pendant le basculement — un seul emplacement actif par
jeton, sinon `409 Conflict` :

    .\deploy\push.ps1                # controle SSH -> envoi -> arret local -> install -> verif
    .\deploy\push.ps1 -GarderLocal   # garde le local (il faut alors un jeton distinct cote VPS)

Si l'installation échoue, les bots locaux sont relancés automatiquement (`demarrer_tout.vbs`).

## 3. Ce que fait `deploy/install.sh` (sur le VPS, en root)

1. crée l'utilisateur système `wifibot` (sans shell) ;
2. installe `python3-venv` si besoin ;
3. copie le projet dans `/opt/wifibot` (sans `.venv`, bases, logs, tests) ;
4. crée le venv et installe `requirements.txt` ;
5. crée `/etc/wifibot/wifibot.env` (root:wifibot `0640`) depuis l'exemple, **et s'arrête là si les
   jetons sont encore `REMPLACER`** ;
6. installe et active trois unités systemd ;
7. affiche l'état, puis vérifie chaque jeton par `getMe` (un jeton mort se voit tout de suite).

## 4. Après installation

    sudoedit /etc/wifibot/wifibot.env      # BOT_TOKEN, SURVEILLANCE_TOKEN, ADMIN_IDS
    sudo sh /opt/wifibot/deploy/install.sh # relancer si le script s'était arrêté à l'étape 5
    systemctl status wifibot-monitor wifibot-client wifibot-surveillance
    journalctl -u wifibot-client -f

## 5. Unités systemd

| Unité | Rôle | Port |
|---|---|---|
| `wifibot-monitor.service` | service HTTP de surveillance | 8099 |
| `wifibot-client.service` | @MILLION_WIFI_bot | — |
| `wifibot-surveillance.service` | @SURVEILLANCE_WIFI_bot | — |

Durcissement commun : `NoNewPrivileges`, `PrivateTmp`, `ProtectHome`, `ProtectSystem=full`,
`ReadWritePaths=/opt/wifibot`, `Restart=always`.

Pour exposer le tableau de bord sur Internet, ne pas ouvrir 8099 en clair : passer par un reverse
proxy TLS (nginx/caddy) ou un tunnel Cloudflare, comme pour le reste du SOC.

## 6. Vérifications (les mêmes que sur Windows)

    curl -s http://127.0.0.1:8099/health          # {"ok": true, ...}
    curl -s http://127.0.0.1:8099/bots            # état des bots
    curl -s "http://127.0.0.1:8099/events?since=0" # dernières actions
    ss -lntp | grep 8099                          # un seul écouteur
