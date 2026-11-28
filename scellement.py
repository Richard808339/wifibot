"""Scellement des journaux : détecter une modification ultérieure de logs/.

Les journaux sont des fichiers locaux : un compte Windows ayant accès au dossier peut les
réécrire. On ne peut pas l'empêcher sans destination externe, mais on peut le **détecter** :
on calcule l'empreinte de chaque journal, on en fait une signature HMAC, et on la garde dans
la base de surveillance (autre fichier, autre accès). Une réécriture ou une troncature d'un
journal postérieur au scellement apparaît à la vérification ; une simple croissance (le service
qui écrit) est signalée comme normale, pas comme une falsification.

    python scellement.py sceller      # a lancer une fois par jour (tache planifiee) : scelle
                                      # et horodate le sceau (OpenTimestamps / Bitcoin)
    python scellement.py verifier     # 0 = intact, 1 = modification detectee
    python scellement.py copie <dest> # copie horodatee + sceau (OneDrive, VPS, cle USB)
    python scellement.py copie-quotidienne <dest>  # idem, sauf si deja fait < 20 h
    python scellement.py verifier-copie <dest>
    python scellement.py sceaux            # etat des preuves OpenTimestamps
    python scellement.py maj-sceaux        # reclame la preuve Bitcoin des sceaux en attente
    python scellement.py horodater-sceaux  # horodate les sceaux ecrits sans preuve
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import config

ACTION = "SCELLEMENT_JOURNAUX"
SCEAUX = config.BASE / "sceaux"      # sceaux horodates (fichiers immuables + preuve .ots)


def _horodatage():
    """Module d'horodatage OpenTimestamps, ou None s'il n'est pas installe.

    Import tardif : scellement.py doit rester utilisable (et testable hors ligne) meme
    sans la chaine OTS ; l'absence de preuve Bitcoin n'empeche pas le scellement local.
    """
    try:
        import horodatage
        return horodatage
    except ImportError:
        return None


def _cle() -> bytes:
    secret = os.environ.get("PORTAL_SECRET") or os.environ.get("ADMIN_PASSWORD_HASH") \
        or "wifibot-dev"
    return hashlib.sha256(("wifibot|scellement|" + secret).encode()).digest()


def empreinte_journaux(dossier: Path) -> dict[str, str]:
    """Empreinte sha256 de chaque fichier .log du dossier, triee par nom."""
    empreintes = {}
    for fichier in sorted(dossier.glob("*.log")):
        try:
            empreintes[fichier.name] = hashlib.sha256(fichier.read_bytes()).hexdigest()
        except OSError:
            continue
    return empreintes


def tailles_journaux(dossier: Path) -> dict[str, int]:
    """Taille scellee de chaque journal : permet de distinguer « a grandi » de « reecrit »."""
    tailles = {}
    for fichier in sorted(dossier.glob("*.log")):
        try:
            tailles[fichier.name] = fichier.stat().st_size
        except OSError:
            continue
    return tailles


def _empreinte_prefixe(chemin: Path, taille: int) -> str:
    """sha256 des `taille` premiers octets : si le fichier n'a fait que grandir, il est inchange."""
    h = hashlib.sha256()
    reste = max(0, int(taille))
    with open(chemin, "rb") as flux:
        while reste > 0:
            bloc = flux.read(min(65536, reste))
            if not bloc:
                break
            h.update(bloc)
            reste -= len(bloc)
    return h.hexdigest()


def signature(empreintes: dict[str, str]) -> str:
    """HMAC de la liste « nom:empreinte » : scelle l'ensemble, pas seulement chaque fichier."""
    charge = "|".join(f"{nom}:{empreintes[nom]}" for nom in sorted(empreintes))
    return hmac.new(_cle(), charge.encode(), hashlib.sha256).hexdigest()


def ecrire_sceau(sceau: dict, dossier: Path | None = None) -> Path:
    """Ecrit un sceau sur disque, une fois pour toutes, et rend son chemin.

    Le fichier est la piece a horodater : s'il etait reecrit, la preuve OpenTimestamps
    designerait un contenu qui n'existe plus. D'ou le nom horodate et l'ouverture en
    `xb` (echec plutot qu'ecrasement).
    """
    dossier = Path(dossier or SCEAUX)
    dossier.mkdir(parents=True, exist_ok=True)
    nom = "journaux-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(int(sceau.get("ts") or time.time())))
    cible = dossier / f"{nom}.json"
    suffixe = 1
    while cible.exists():
        suffixe += 1
        cible = dossier / f"{nom}-{suffixe}.json"
    charge = json.dumps(sceau, ensure_ascii=False, indent=2, sort_keys=True)
    with open(cible, "xb") as flux:
        flux.write(charge.encode("utf-8"))
    return cible


def dernier_sceau(dossier: Path | None = None) -> Path | None:
    """Sceau le plus recent (le nom porte l'horodatage, l'ordre alphabetique suffit)."""
    fichiers = sorted(Path(dossier or SCEAUX).glob("journaux-*.json"))
    return fichiers[-1] if fichiers else None


def sceller(dossier: Path, db_monitor: Path, horodater: bool = False) -> dict:
    """Enregistre un scellement (empreintes + tailles + HMAC) dans la base de surveillance.

    `horodater=True` ecrit en plus un sceau immuable dans `sceaux/` et envoie son
    empreinte aux calendriers OpenTimestamps (preuve Bitcoin, cf. horodatage.py). Le
    defaut reste False : les tests et les appels hors ligne ne doivent pas sortir sur
    le reseau.
    """
    dossier = Path(dossier)
    empreintes = empreinte_journaux(dossier)
    tailles = tailles_journaux(dossier)
    hmac = signature(empreintes)
    detail = json.dumps({"hmac": hmac, "fichiers": empreintes, "tailles": tailles,
                         "nombre": len(empreintes)}, ensure_ascii=False)
    conn = sqlite3.connect(str(db_monitor))
    try:
        with conn:
            conn.execute("INSERT INTO events (ts, bot_id, action, vendeur, montant, detail) "
                         "VALUES (?, 'scellement', ?, '', 0, ?)",
                         (int(time.time()), ACTION, detail))
    finally:
        conn.close()
    resultat = {"nombre": len(empreintes), "hmac": hmac}
    if horodater:
        sceau = {"prepare_le": time.strftime("%d/%m/%Y %H:%M"), "ts": int(time.time()),
                 "source": str(dossier), "nombre": len(empreintes), "hmac": hmac,
                 "fichiers": empreintes, "tailles": tailles}
        chemin_sceau = ecrire_sceau(sceau)
        resultat["sceau"] = str(chemin_sceau)
        module = _horodatage()
        if module is not None:
            resultat["horodatage"] = module.horodater(chemin_sceau)
    return resultat


def dernier_scellement(db_monitor: Path) -> dict | None:
    if not Path(db_monitor).exists():
        return None
    conn = sqlite3.connect(str(db_monitor))
    try:
        ligne = conn.execute("SELECT ts, detail FROM events WHERE action = ? "
                             "ORDER BY id DESC LIMIT 1", (ACTION,)).fetchone()
    finally:
        conn.close()
    if not ligne:
        return None
    try:
        detail = json.loads(ligne[1])
    except (TypeError, ValueError):
        return None
    return {"ts": int(ligne[0]), **detail}


def verifier(dossier: Path, db_monitor: Path) -> dict:
    """Compare l'état courant des journaux au dernier scellement.

    Un journal vivant grandit : ce n'est pas une falsification. On recalcule donc l'empreinte
    des `taille` octets scellés ; si elle est identique, le fichier n'a fait qu'être complété
    (rapporté dans « grandis »). Une réécriture ou une troncature change ces octets et reste
    une modification. Les scellements antérieurs (sans tailles) retombent sur la comparaison
    globale.

    Rend {"scelle", "intact", "modifies", "grandis", "ajoutes", "disparus",
          "signature_changee", "scelle_le"}.
    """
    scelle = dernier_scellement(db_monitor)
    if not scelle:
        return {"scelle": False, "intact": False, "modifies": [], "grandis": {},
                "ajoutes": [], "disparus": [], "signature_changee": False}
    avant = scelle.get("fichiers") or {}
    tailles = scelle.get("tailles") or {}
    maintenant = empreinte_journaux(Path(dossier))
    modifies: list[str] = []
    grandis: dict[str, int] = {}
    for nom in avant:
        if nom not in maintenant:
            continue
        taille = tailles.get(nom)
        chemin = Path(dossier) / nom
        if isinstance(taille, int) and chemin.exists():
            actuel = chemin.stat().st_size
            if actuel > taille and _empreinte_prefixe(chemin, taille) == avant[nom]:
                grandis[nom] = actuel - taille       # append du service : normal
                continue
            if actuel == taille and maintenant[nom] == avant[nom]:
                continue
        elif maintenant[nom] == avant[nom]:
            continue
        modifies.append(nom)
    ajoutes = [nom for nom in maintenant if nom not in avant]
    disparus = [nom for nom in avant if nom not in maintenant]
    signature_changee = signature(maintenant) != scelle.get("hmac")
    resultat = {"scelle": True, "intact": not (modifies or disparus), "modifies": modifies,
                "grandis": grandis, "ajoutes": ajoutes, "disparus": disparus,
                "signature_changee": signature_changee, "scelle_le": scelle.get("ts")}
    module, sceau = _horodatage(), dernier_sceau()
    if module is not None and sceau is not None:
        resultat["horodatage"] = module.etat(sceau)     # lecture seule, hors ligne
    return resultat


def etat_sceaux(dossier: Path | None = None) -> list[dict]:
    """Etat OpenTimestamps de chaque sceau ecrit (sans reseau)."""
    module = _horodatage()
    if module is None:
        return []
    return [module.etat(sceau) for sceau in sorted(Path(dossier or SCEAUX).glob("journaux-*.json"))]


def horodater_sceaux(dossier: Path | None = None) -> list[dict]:
    """Horodate les sceaux deja ecrits qui n'ont pas de preuve (rattrapage apres coup)."""
    module = _horodatage()
    if module is None:
        return []
    sortie = []
    for sceau in sorted(Path(dossier or SCEAUX).glob("journaux-*.json")):
        if module.preuve(sceau).exists():
            continue
        sortie.append({"sceau": str(sceau), **module.horodater(sceau)})
    return sortie


def mettre_a_jour_sceaux(dossier: Path | None = None) -> list[dict]:
    """Reclame la preuve Bitcoin pour tous les sceaux en attente."""
    module = _horodatage()
    if module is None:
        return []
    sortie = []
    for sceau in sorted(Path(dossier or SCEAUX).glob("journaux-*.json")):
        if not module.preuve(sceau).exists():
            continue
        sortie.append({"sceau": str(sceau), **module.mettre_a_jour(sceau)})
    return sortie


def copier(dossier: Path, destination: Path) -> dict:
    """Copie horodatée des journaux + leur sceau HMAC, hors du dossier d'origine.

    Le sceau est le même que celui enregistré dans `monitor.db` : une copie conservée
    ailleurs (OneDrive, VPS, clé USB) permet de prouver plus tard qu'un journal local a
    été retouché. Copier vers le MÊME disque ne protège de rien : `destination` doit
    sortir du poste, ou au moins du dossier des journaux.
    """
    dossier, destination = Path(dossier), Path(destination)
    empreintes = empreinte_journaux(dossier)
    if not empreintes:
        return {"copie": "", "fichiers": 0, "hmac": ""}
    cible = destination / ("journaux-" + time.strftime("%Y%m%d-%H%M%S"))
    suffixe = 1
    while cible.exists():                    # deux copies dans la même seconde
        suffixe += 1
        cible = destination / f"{cible.name.split('-copie')[0]}-copie{suffixe}"
    cible.mkdir(parents=True, exist_ok=True)
    for nom in empreintes:
        shutil.copy2(dossier / nom, cible / nom)
    sceau = {
        "prepare_le": time.strftime("%d/%m/%Y %H:%M"),
        "source": str(dossier),
        "nombre": len(empreintes),
        "hmac": signature(empreintes),
        "fichiers": empreintes,
    }
    (cible / "sceau.json").write_text(json.dumps(sceau, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    return {"copie": str(cible), "fichiers": len(empreintes), "hmac": sceau["hmac"]}


def copie_si_ancienne(dossier: Path, destination: Path, heures: int = 20) -> dict | None:
    """Copie seulement si la dernière copie date de plus de `heures` (défaut 20 h).

    Sert aux déclencheurs « au démarrage / à l'ouverture de session » : un poste éteint à
    3 h 10 rattrape la copie manquée au premier login, sans empiler une copie par login.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    copies = sorted(destination.glob("journaux-*"), key=lambda p: p.name)
    if copies:
        age = time.time() - copies[-1].stat().st_mtime
        if age < max(1, int(heures)) * 3600:
            return None
    return copier(dossier, destination)


def verifier_copie(cible: Path) -> dict:
    """Vérifie une copie contre son propre sceau (fichiers modifiés / manquants)."""
    cible = Path(cible)
    sceau_path = cible / "sceau.json"
    if not sceau_path.exists():
        return {"scelle": False, "intact": False, "modifies": [], "disparus": [], "ajoutes": []}
    sceau = json.loads(sceau_path.read_text(encoding="utf-8"))
    avant = sceau.get("fichiers") or {}
    maintenant = empreinte_journaux(cible)
    modifies = [nom for nom in avant if nom in maintenant and maintenant[nom] != avant[nom]]
    disparus = [nom for nom in avant if nom not in maintenant]
    ajoutes = [nom for nom in maintenant if nom not in avant]
    return {"scelle": True, "intact": not (modifies or disparus or ajoutes),
            "modifies": modifies, "disparus": disparus, "ajoutes": ajoutes,
            "signature_valide": signature(maintenant) == sceau.get("hmac")}


def _afficher_horodatage(etat_ots: dict | None) -> None:
    """Resume lisible de l'etat OpenTimestamps du dernier sceau."""
    if not etat_ots:
        return
    statut = etat_ots.get("statut", "?")
    if statut == "absente":
        print("horodatage : aucune preuve (sceau non horodate) — python scellement.py horodater-sceaux")
        return
    blocs = ", ".join(str(b) for b in etat_ots.get("blocs") or []) or "en attente de bloc"
    print(f"horodatage : {statut} — {blocs}")
    if etat_ots.get("correspond") is False:
        print("  attention : le sceau ne correspond plus a la preuve horodatee")


def main(argv: list[str]) -> int:
    action = (argv[1] if len(argv) > 1 else "verifier").lower()
    dossier = config.BASE / "logs"
    if action == "sceller":
        resultat = sceller(dossier, config.DB_MONITOR, horodater=True)
        print(f"scellement : {resultat['nombre']} journal(aux), signature {resultat['hmac'][:16]}…")
        if resultat.get("sceau"):
            print(f"sceau immuable : {resultat['sceau']}")
        ots = resultat.get("horodatage")
        if ots is None:
            print("horodatage : module absent — scellement local seul")
        elif ots.get("ok"):
            calendriers = ", ".join(u.split("//")[-1] for u in ots.get("calendriers") or [])
            print(f"horodatage : {ots.get('statut')} ({ots['preuve']})")
            if calendriers:
                print(f"  calendriers : {calendriers}")
            print("  la preuve Bitcoin arrive en quelques heures : python scellement.py maj-sceaux")
        else:
            print(f"horodatage ECHEC : {ots.get('erreur')} — sceau conserve, rattrapage : "
                  "python scellement.py horodater-sceaux")
        return 0
    if action in ("sceaux", "etat-sceaux"):
        if _horodatage() is None:
            print("module horodatage absent : aucune preuve OpenTimestamps exploitable")
            return 2
        lignes = etat_sceaux()
        if not lignes:
            print(f"aucun sceau dans {SCEAUX}")
            return 2
        for ligne in lignes:
            blocs = ", ".join(str(b) for b in ligne["blocs"]) or "-"
            print(f"{Path(ligne['fichier']).name}  {ligne['statut']:<12} blocs {blocs:<10} "
                  f"{'fichier modifie' if ligne['correspond'] is False else ''}")
        return 0
    if action == "horodater-sceaux":
        resultats = horodater_sceaux()
        if not resultats:
            print("rien a horodater (module absent, ou tous les sceaux ont deja une preuve)")
            return 0
        for ligne in resultats:
            print(f"{Path(ligne['sceau']).name} : "
                  f"{ligne.get('statut', 'echec')} {ligne.get('erreur', '')}".rstrip())
        return 0
    if action == "maj-sceaux":
        resultats = mettre_a_jour_sceaux()
        if not resultats:
            print("aucune preuve a mettre a jour")
            return 0
        for ligne in resultats:
            blocs = ", ".join(str(b) for b in ligne.get("blocs") or []) or "-"
            print(f"{Path(ligne['sceau']).name} : {ligne.get('statut', '?')} blocs {blocs}")
        return 0
    if action == "verifier":
        etat = verifier(dossier, config.DB_MONITOR)
        if not etat["scelle"]:
            print("aucun scellement enregistre : rien a comparer")
            return 2
        if etat["intact"]:
            if etat["grandis"]:
                print("journaux intacts depuis le dernier scellement ; croissance normale :")
                for nom, octets in sorted(etat["grandis"].items()):
                    print(f"  {nom} : +{octets} octets")
            else:
                print("journaux intacts depuis le dernier scellement")
            _afficher_horodatage(etat.get("horodatage"))
            return 0
        print("MODIFICATION DETECTEE (reecriture ou troncature)")
        for nom in etat["modifies"]:
            print(f"  modifie : {nom}")
        for nom in etat["disparus"]:
            print(f"  disparu : {nom}")
        if etat["signature_changee"] and not etat["modifies"]:
            print("  signature globale differente (fichier ajoute ou retire)")
        return 1
    if action == "copie":
        if len(argv) < 3:
            print("usage : python scellement.py copie <destination>")
            return 2
        resultat = copier(dossier, Path(argv[2]))
        if not resultat["fichiers"]:
            print("aucun journal à copier")
            return 2
        print(f"copie : {resultat['fichiers']} journal(aux) -> {resultat['copie']} "
              f"(sceau {resultat['hmac'][:16]}…)")
        return 0
    if action == "copie-quotidienne":
        if len(argv) < 3:
            print("usage : python scellement.py copie-quotidienne <destination>")
            return 2
        resultat = copie_si_ancienne(dossier, Path(argv[2]))
        if resultat is None:
            print("copie déjà faite il y a moins de 20 h : rien à faire")
            return 0
        print(f"copie : {resultat['fichiers']} journal(aux) -> {resultat['copie']} "
              f"(sceau {resultat['hmac'][:16]}…)")
        return 0
    if action == "verifier-copie":
        if len(argv) < 3:
            print("usage : python scellement.py verifier-copie <dossier-copie>")
            return 2
        etat = verifier_copie(Path(argv[2]))
        if not etat["scelle"]:
            print("pas de sceau.json dans cette copie")
            return 2
        if etat["intact"] and etat.get("signature_valide"):
            print("copie intacte et sceau valide")
            return 0
        print("COPIE MODIFIEE OU SCEAU INVALIDE")
        for nom in etat["modifies"]:
            print(f"  modifie : {nom}")
        for nom in etat["disparus"]:
            print(f"  disparu : {nom}")
        for nom in etat["ajoutes"]:
            print(f"  ajoute  : {nom}")
        if not etat.get("signature_valide"):
            print("  signature globale differente")
        return 1
    print("usage : python scellement.py [sceller|verifier|copie <dest>|"
          "copie-quotidienne <dest>|verifier-copie <dest>]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
