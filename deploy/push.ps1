# Deploiement WifiBot vers le VPS.
#   .\deploy\push.ps1                 -> controle SSH, arrete les bots locaux, deploie
#   .\deploy\push.ps1 -GarderLocal    -> ne touche pas au local (jeton distinct obligatoire)
# Un seul emplacement actif par jeton Telegram : le local est coupe au moment du basculement,
# et relance automatiquement si l'installation echoue.
param(
    [string]$Hote = "contabo-vps",
    [string]$Utilisateur = "",
    [switch]$GarderLocal
)
$ErrorActionPreference = "Stop"
$local = Split-Path -Parent $PSScriptRoot
$distant = "/tmp/wifibot-upload"

# -Hote peut etre un alias SSH (contabo-vps) ou une IP : dans ce cas on prefixe l'utilisateur.
# Un utilisateur explicite (-Utilisateur root) force la cible root@<hote>.
$cible = $Hote
if ($Utilisateur) {
    $cible = "$Utilisateur@$Hote"
} elseif ($Hote -match '^\d{1,3}(\.\d{1,3}){3}$') {
    $cible = "root@$Hote"
}
Write-Host ("cible SSH : " + $cible)

function Stop-BotsLocaux {
    $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*WifiBot*" }
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host ("  arret local pid " + $p.ProcessId)
    }
    foreach ($f in @("bot_client.lock", "bot_surveillance.lock")) {
        Remove-Item (Join-Path $local $f) -ErrorAction SilentlyContinue
    }
}

function Start-BotsLocaux {
    $vbs = Join-Path $local "demarrer_tout.vbs"
    if (Test-Path $vbs) {
        Start-Process wscript.exe -ArgumentList "`"$vbs`""
        Write-Host "  local redemarre (demarrer_tout.vbs)"
    }
}

Write-Host "== 1/5 controle de l'acces SSH ==" -ForegroundColor Cyan
ssh -o BatchMode=yes -o ConnectTimeout=10 $cible "hostname; whoami"
if ($LASTEXITCODE -ne 0) {
    throw "SSH injoignable ($cible). Rien n'a ete modifie : les bots locaux tournent toujours."
}

Write-Host "== 2/5 envoi des fichiers ==" -ForegroundColor Cyan
ssh $cible "rm -rf $distant && mkdir -p $distant"
scp (Join-Path $local "*.py") (Join-Path $local "requirements.txt") (Join-Path $local ".env") ("{0}:{1}/" -f $cible, $distant)
scp -r (Join-Path $local "deploy") ("{0}:{1}/" -f $cible, $distant)
if ($LASTEXITCODE -ne 0) { throw "Transfert echoue. Bots locaux inchanges." }

Write-Host "== 3/5 arret des bots locaux (un seul emplacement par jeton) ==" -ForegroundColor Cyan
if ($GarderLocal) {
    Write-Host "  -GarderLocal : bots locaux laisses actifs (jeton distinct obligatoire cote VPS)" -ForegroundColor Yellow
} else {
    Stop-BotsLocaux
}

Write-Host "== 4/5 installation sur le VPS ==" -ForegroundColor Cyan
ssh $cible "sudo sh $distant/deploy/install.sh"
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installation en echec : retour en arriere." -ForegroundColor Red
    if (-not $GarderLocal) { Start-BotsLocaux }
    throw "Installation VPS en echec (code $LASTEXITCODE)."
}

Write-Host "== 5/5 verification ==" -ForegroundColor Cyan
ssh $cible "systemctl is-active wifibot-monitor wifibot-client wifibot-surveillance wifibot-portail wifibot-orchestrateur; ss -lntp | grep 8099 || true; curl -s http://127.0.0.1:8099/health || true"
Write-Host ""
Write-Host "Termine. Journaux : ssh $Hote 'journalctl -u wifibot-client -f'" -ForegroundColor Green
