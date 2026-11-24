#!/bin/sh
# Installation WifiBot sur un VPS Ubuntu/Debian. A lancer en root depuis la racine du projet :
#   sudo sh deploy/install.sh
set -eu

SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/opt/wifibot
CONF_DIR=/etc/wifibot
UNITS="wifibot-monitor wifibot-client wifibot-surveillance wifibot-portail wifibot-orchestrateur"

[ "$(id -u)" = "0" ] || { echo "ERREUR: root requis (sudo sh deploy/install.sh)" >&2; exit 1; }

echo "== 1/7 utilisateur systeme =="
if ! id -u wifibot >/dev/null 2>&1; then
    useradd --system --home "$DEST" --shell /usr/sbin/nologin wifibot
    echo "utilisateur wifibot cree"
else
    echo "utilisateur wifibot deja present"
fi

echo "== 2/7 dependances systeme =="
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import venv' 2>/dev/null; then
    apt-get update -qq
    apt-get install -y python3 python3-venv python3-pip
fi
python3 --version

echo "== 3/7 copie du projet vers $DEST =="
mkdir -p "$DEST"
tar -C "$SRC" --exclude=.venv --exclude=__pycache__ --exclude='*.db' --exclude=logs \
    --exclude='test_*.db' --exclude=tests --exclude='*.lock' --exclude='.env' -cf - . | tar -C "$DEST" -xf -
chown -R wifibot:wifibot "$DEST"

echo "== 4/7 environnement Python =="
python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install --upgrade pip -q
"$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"
"$DEST/.venv/bin/python" -c 'import telegram, httpx; print("deps OK: telegram", telegram.__version__)'

echo "== 5/7 secrets (/etc/wifibot/wifibot.env) =="
mkdir -p "$CONF_DIR"
if [ -f "$SRC/.env" ]; then
    # .env transmis par push.ps1 : on l'installe directement (jamais laisse en 0644)
    install -m 0640 -o root -g wifibot "$SRC/.env" "$CONF_DIR/wifibot.env"
    echo "/etc/wifibot/wifibot.env installe depuis le .env transmis"
elif [ ! -f "$CONF_DIR/wifibot.env" ]; then
    install -m 0640 -o root -g wifibot "$DEST/deploy/wifibot.env.example" "$CONF_DIR/wifibot.env"
    echo "/etc/wifibot/wifibot.env cree depuis l'exemple"
fi
chown root:wifibot "$CONF_DIR/wifibot.env"
chmod 0640 "$CONF_DIR/wifibot.env"
chmod 600 "$DEST/config.py" 2>/dev/null || true

if grep -q "REMPLACER" "$CONF_DIR/wifibot.env"; then
    echo
    echo "!! JETONS NON RENSEIGNES : edite /etc/wifibot/wifibot.env puis relance ce script."
    exit 2
fi

echo "== 6/7 unites systemd =="
for u in $UNITS; do
    install -m 0644 "$DEST/deploy/$u.service" "/etc/systemd/system/$u.service"
done
systemctl daemon-reload
systemctl enable --now $UNITS

echo "== 7/7 verdict =="
sleep 4
systemctl --no-pager --lines=0 status $UNITS || true

# Verification Telegram : un 409 signifie qu'une autre instance interroge le meme jeton
echo
echo "-- verification des jetons --"
set +e
"$DEST/.venv/bin/python" - <<'PY'
import json, urllib.request
import config
for nom, jeton in (("client", config.TOKEN_CLIENT), ("surveillance", config.TOKEN_SURVEILLANCE)):
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{jeton}/getMe", timeout=15) as r:
            d = json.loads(r.read().decode())
        print(f"  {nom:12} getMe ok=@{d['result']['username']}")
    except Exception as exc:
        print(f"  {nom:12} ECHEC {type(exc).__name__}: {exc}")
PY
set -e
echo
echo "Termine. Journaux : journalctl -u wifibot-monitor -u wifibot-client -u wifibot-surveillance -f"
