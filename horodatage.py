"""Horodatage OpenTimestamps : prouver qu'un fichier existait a une date donnee.

Le scellement local (`scellement.py`) detecte une retouche apres coup — tant que la base de
surveillance n'est pas elle-meme reecrite. OpenTimestamps ferme cette derniere porte :
l'empreinte sha256 du fichier part chez des calendriers publics qui l'agregent dans un bloc
Bitcoin. La preuve (`<fichier>.ots`) se reverifie des annees plus tard avec le fichier
d'origine, sans faire confiance ni a la machine, ni a sa base, ni a son horloge.

    python horodatage.py horodater <fichier...>       # cree <fichier>.ots (en attente)
    python horodatage.py etat <fichier...>            # absente / en_attente / confirmee
    python horodatage.py mettre-a-jour <fichier...>   # reclame la preuve Bitcoin
    python horodatage.py verifier <fichier...>        # 0 prouvee, 2 en attente, 1 anomalie
    python horodatage.py copie <livrable...> [--dossier=horodatages]
                                                      # instantane immuable + preuve
    python horodatage.py auto-test                    # sonde bout en bout, hors projet

Regles tenues par ce module :
  - une preuve ne s'ecrase jamais : `<fichier>.ots` deja present = on n'y touche pas ;
  - l'horodatage ne fait jamais echouer l'appelant : tout est attrape et rendu en dict ;
  - `verifier` compare le fichier a l'empreinte de la preuve avant de parler de Bitcoin ;
  - une preuve « en attente » n'est pas une anomalie : Bitcoin confirme en quelques heures.

La verification complete lit l'entete du bloc chez un explorateur public (Esplora /
blockstream.info) : le client OTS officiel, lui, exige un noeud Bitcoin local.
"""
from __future__ import annotations

import contextlib
import ctypes.util
import glob
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


# --------------------------------------------------------------------------- OpenSSL 3
def _shim_openssl() -> None:
    """python-bitcoinlib charge la bibliotheque SSL par son nom Unix ; sous Windows,
    ctypes ne trouve que libcrypto-3-x64.dll et `import bitcoin` echoue — ce qui fait
    tomber tout le client OTS. Idempotent, sans effet hors Windows."""
    if os.name != "nt" or getattr(ctypes.util.find_library, "_ots_shim", False):
        return
    vrai = ctypes.util.find_library

    def trouve(nom: str):
        resultat = vrai(nom)
        if resultat:
            return resultat
        for motif in ("libcrypto-3*.dll", "libssl-3*.dll"):
            for chemin in glob.glob(os.path.join(sys.base_prefix, "DLLs", motif)):
                return chemin
        return nom

    trouve._ots_shim = True          # type: ignore[attr-defined]
    ctypes.util.find_library = trouve  # type: ignore[assignment]


_shim_openssl()

from bitcoin.core import CBlockHeader  # noqa: E402
from otsclient.args import parse_ots_args  # noqa: E402
from otsclient.cmds import create_timestamp  # noqa: E402
from opentimestamps.core.op import OpAppend, OpSHA256  # noqa: E402
from opentimestamps.core.notary import (  # noqa: E402
    BitcoinBlockHeaderAttestation,
    PendingAttestation,
    VerificationError,
)
from opentimestamps.core.serialize import (  # noqa: E402
    DeserializationError,
    StreamDeserializationContext,
    StreamSerializationContext,
)
from opentimestamps.core.timestamp import DetachedTimestampFile  # noqa: E402

CALENDRIERS = (
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://a.pool.eternitywall.com",
    "https://ots.btc.catallaxy.com",
)
EXPLORATEUR = "https://blockstream.info/api"


def preuve(chemin) -> Path:
    """Chemin de la preuve `.ots` associee a un fichier."""
    return Path(str(chemin) + ".ots")


def empreinte(chemin) -> str:
    """sha256 hexadecimal du fichier (celle qu'horodate le calendrier)."""
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def _lire_preuve(ots: Path) -> DetachedTimestampFile:
    with open(ots, "rb") as flux:
        return DetachedTimestampFile.deserialize(StreamDeserializationContext(flux))


def _attestations(horodatage) -> tuple[list, list]:
    """Separe (pending par calendrier, blocs Bitcoin) d'un arbre de preuve."""
    pending, blocs = [], []
    for message, attestation in horodatage.all_attestations():
        if isinstance(attestation, PendingAttestation):
            pending.append(attestation.uri)
        elif isinstance(attestation, BitcoinBlockHeaderAttestation):
            blocs.append(int(attestation.height))
    return sorted(set(pending)), sorted(set(blocs))


def etat(chemin) -> dict:
    """Etat de la preuve, sans reseau : absente / en_attente / confirmee / invalide.

    `correspond` dit si le fichier est toujours celui qui a ete horodate. Une preuve
    confirmee plus un fichier qui ne correspond plus = le fichier a ete modifie apres
    coup ; une preuve en attente, elle, est normale pendant quelques heures.
    """
    chemin, ots = Path(chemin), preuve(chemin)
    resulat = {"fichier": str(chemin), "preuve": str(ots), "statut": "absente",
               "calendriers": [], "blocs": [], "correspond": None, "empreinte": None}
    if not ots.is_file():
        return resulat
    try:
        detache = _lire_preuve(ots)
    except (DeserializationError, OSError, ValueError) as erreur:
        resulat["statut"] = "invalide"
        resulat["erreur"] = f"preuve illisible : {erreur}"
        return resulat
    cal, blocs = _attestations(detache.timestamp)
    resulat.update({"empreinte": detache.file_digest.hex(), "calendriers": cal,
                    "blocs": blocs, "cree_le": int(ots.stat().st_mtime)})
    if chemin.is_file():
        resulat["correspond"] = empreinte(chemin) == detache.file_digest.hex()
    if blocs:
        resulat["statut"] = "confirmee"
    elif cal:
        resulat["statut"] = "en_attente"
    else:
        resulat["statut"] = "invalide"
    return resulat


def horodater(chemin, calendriers=None, delai: int = 10, minimum: int = 1) -> dict:
    """Envoie l'empreinte du fichier aux calendriers et ecrit `<fichier>.ots`.

    `minimum` = nombre de calendriers qui doivent repondre (defaut 1, tolerant) ;
    `delai` = secondes d'attente par calendrier. Ne remplace jamais une preuve
    existante et ne leve pas : le resultat est un dict, `ok` dit si c'est fait.
    """
    chemin, ots = Path(chemin), preuve(chemin)
    if not chemin.is_file():
        return {"ok": False, "erreur": f"fichier introuvable : {chemin}"}
    if ots.exists():
        e = etat(chemin)
        return {"ok": True, "deja": True, "preuve": str(ots), "statut": e["statut"],
                "empreinte": e["empreinte"], "calendriers": e["calendriers"],
                "blocs": e["blocs"], "correspond": e["correspond"]}
    try:
        args = parse_ots_args(["stamp", str(chemin)])
    except SystemExit:
        return {"ok": False, "erreur": f"chemin refuse par le client OTS : {chemin}"}
    args.timeout = max(1, int(delai))
    args.m = max(1, int(minimum))
    flux = args.files[0]
    try:
        detache = DetachedTimestampFile.from_fd(OpSHA256(), flux)
    except OSError as erreur:
        return {"ok": False, "erreur": f"lecture impossible : {erreur}"}
    finally:
        flux.close()
    # nonce + sha256 : la meme construction que `ots stamp`, pour que la preuve
    # ne laisse pas deviner l'empreinte des fichiers voisins.
    racine = detache.timestamp.ops.add(OpAppend(os.urandom(16))).ops.add(OpSHA256())
    urls = list(calendriers or CALENDRIERS)
    try:
        with _muet():
            create_timestamp(racine, urls, args)
    except SystemExit:
        return {"ok": False, "erreur": "aucun calendrier n'a repondu a temps",
                "calendriers": urls, "empreinte": detache.file_digest.hex()}
    except Exception as erreur:                    # reseau, proxy, DNS...
        return {"ok": False, "erreur": f"envoi impossible : {erreur}", "calendriers": urls}
    repondus, blocs = _attestations(racine)
    if not repondus and not blocs:
        return {"ok": False, "erreur": "aucun calendrier n'a repondu",
                "calendriers": urls, "empreinte": detache.file_digest.hex()}
    try:
        with open(ots, "xb") as sortie:
            detache.serialize(StreamSerializationContext(sortie))
    except FileExistsError:
        return {"ok": True, "deja": True, "preuve": str(ots), "statut": "en_attente"}
    except OSError as erreur:
        return {"ok": False, "erreur": f"ecriture de la preuve impossible : {erreur}"}
    return {"ok": True, "deja": False, "preuve": str(ots), "statut": "en_attente",
            "empreinte": detache.file_digest.hex(), "calendriers": repondus, "blocs": blocs}


def mettre_a_jour(chemin, delai: int = 10) -> dict:
    """Redemande aux calendriers la preuve Bitcoin d'une preuve en attente.

    Ne touche pas au fichier horodate. Une preuve deja confirmee n'est pas retouchee.
    """
    chemin, ots = Path(chemin), preuve(chemin)
    if not ots.is_file():
        return {"ok": False, "erreur": f"aucune preuve : {ots}"}
    avant = etat(chemin)
    if avant["statut"] == "confirmee":
        return {"ok": True, "change": False, "statut": "confirmee",
                "blocs": avant["blocs"], "calendriers": avant["calendriers"]}
    # upgrade_command refuse de travailler si `<preuve>.bak` existe deja : on archive
    # l'ancienne sauvegarde au lieu de la supprimer (une preuve ne se jette pas).
    ancien_bak = Path(str(ots) + ".bak")
    if ancien_bak.exists():
        horodate = time.strftime("%Y%m%d-%H%M%S", time.localtime(ancien_bak.stat().st_mtime))
        ancien_bak.rename(Path(f"{ots}.bak-{horodate}"))
    from otsclient.cmds import upgrade_command
    try:
        args = parse_ots_args(["upgrade", str(ots)])
    except SystemExit:
        return {"ok": False, "erreur": "preuve refusee par le client OTS"}
    args.timeout = max(1, int(delai))
    try:
        with _muet():
            upgrade_command(args)
    except SystemExit:
        apres = etat(chemin)
        return {"ok": apres["statut"] != "invalide", "change": False,
                "statut": apres["statut"], "blocs": apres["blocs"],
                "calendriers": apres["calendriers"],
                "erreur": "mise a jour interrompue (calendrier muet)"}
    except Exception as erreur:
        return {"ok": False, "erreur": f"mise a jour impossible : {erreur}"}
    apres = etat(chemin)
    return {"ok": apres["statut"] != "invalide", "change": apres["statut"] != avant["statut"]
            or apres["blocs"] != avant["blocs"], "statut": apres["statut"],
            "blocs": apres["blocs"], "calendriers": apres["calendriers"]}


def _entete_bloc(hauteur: int, delai: int = 15) -> CBlockHeader:
    """Entete du bloc `hauteur` via Esplora : la preuve Bitcoin se verifie sans noeud."""
    def lire(url: str) -> bytes:
        requete = urllib.request.Request(url, headers={"User-Agent": "horodatage-ots/1.0"})
        with urllib.request.urlopen(requete, timeout=delai) as reponse:
            return reponse.read().strip()

    identifiant = lire(f"{EXPLORATEUR}/block-height/{int(hauteur)}").decode()
    entete_hex = lire(f"{EXPLORATEUR}/block/{identifiant}/header").decode()
    return CBlockHeader.deserialize(bytes.fromhex(entete_hex))


def verifier(chemin, delai: int = 15) -> dict:
    """Verification complete : fichier inchange + preuve ancree dans Bitcoin.

    Rend `statut` : absente / modifiee / en_attente / confirmee / invalide. Une preuve
    confirmee est verifiee contre l'entete de bloc (chemin de Merkle recoupe) : c'est
    la seule forme qui prouve quelque chose a un tiers.
    """
    chemin, ots = Path(chemin), preuve(chemin)
    e = etat(chemin)
    resultat = {**e, "verifie_le": int(time.time()), "verification": "aucune"}
    if e["statut"] == "absente":
        resultat["message"] = "aucune preuve : rien n'a ete horodate"
        return resultat
    if e["statut"] == "invalide":
        resultat["message"] = e.get("erreur", "preuve sans attestation exploitable")
        return resultat
    if e["correspond"] is False:
        resultat["statut"] = "modifiee"
        resultat["message"] = "le fichier ne correspond plus a la preuve horodatee"
        return resultat
    if not e["blocs"]:
        resultat["message"] = ("en attente d'agregation dans un bloc Bitcoin "
                               f"({len(e['calendriers'])} calendrier(s) ont la preuve)")
        return resultat
    detache = _lire_preuve(ots)
    valides, echecs = [], []
    for message, attestation in detache.timestamp.all_attestations():
        if not isinstance(attestation, BitcoinBlockHeaderAttestation):
            continue
        try:
            entete = _entete_bloc(attestation.height, delai)
            attestation.verify_against_blockheader(message, entete)
            valides.append(int(attestation.height))
        except (urllib.error.URLError, OSError) as erreur:
            echecs.append(f"bloc {attestation.height} : explorateur injoignable ({erreur})")
        except VerificationError as erreur:
            echecs.append(f"bloc {attestation.height} : chemin de Merkle invalide ({erreur})")
    resultat["verification"] = "esplora"
    resultat["blocs_verifies"] = sorted(set(valides))
    if valides and not echecs:
        resultat["statut"] = "confirmee"
        resultat["message"] = "preuve Bitcoin verifiee (bloc " + ", ".join(map(str, sorted(set(valides)))) + ")"
        return resultat
    if valides:
        resultat["statut"] = "confirmee"
        resultat["message"] = "au moins un bloc verifie ; " + " ; ".join(echecs)
        return resultat
    resultat["statut"] = "en_attente"
    resultat["message"] = "ancrage Bitcoin non verifiable maintenant : " + " ; ".join(echecs)
    return resultat


def instantane(source, dossier) -> Path:
    """Copie immuable d'un livrable, nommee par son horodatage, prete a etre horodatee.

    On horodate une copie et non le livrable lui-meme : un rapport reecrit au run
    suivant rendrait sa preuve inutilisable (l'empreinte ne correspondrait plus).
    """
    source, dossier = Path(source), Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    base = f"{source.stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    cible = dossier / f"{base}{source.suffix}"
    numero = 1
    while True:
        try:
            with open(cible, "xb") as sortie:
                sortie.write(source.read_bytes())
            return cible
        except FileExistsError:
            numero += 1
            cible = dossier / f"{base}-{numero}{source.suffix}"


def horodater_fichiers(chemins, dossier) -> list[dict]:
    """Horodate plusieurs livrables (instantane + preuve) en sautant les chemins absents."""
    return [horodater_copie(chemin, dossier) for chemin in chemins
            if chemin and Path(chemin).is_file()]


def horodater_copie(source, dossier, calendriers=None, delai: int = 10) -> dict:
    """Instantane + horodatage d'un livrable. Rend `ok`, `instantane`, `preuve`, `statut`."""
    try:
        copie = instantane(source, dossier)
    except OSError as erreur:
        return {"ok": False, "erreur": f"copie impossible : {erreur}", "source": str(source)}
    resultat = horodater(copie, calendriers=calendriers, delai=delai)
    return {"source": str(source), "instantane": str(copie), **resultat}


def maj_dossier(dossier) -> list[dict]:
    """Met a jour toutes les preuves en attente d'un dossier (tache planifiee).

    Evite de faire developper un motif par le shell : Windows ne le fait pas, un
    `schtasks` avec `*.json` passerait le texte tel quel.
    """
    dossier = Path(dossier)
    preuves = sorted(dossier.glob("*.ots"))
    resultats = []
    for preuve_ in preuves:
        cible = Path(str(preuve_)[:-4])
        if not cible.is_file():              # preuve orpheline : rien a comparer
            continue
        resultats.append({"fichier": str(cible), **mettre_a_jour(cible)})
    return resultats


# --------------------------------------------------------------------------- CLI
def _cibles(arguments: list[str]) -> list[Path]:
    """Developpe les motifs (`sceaux/*.json`) et accepte une preuve `.ots` pour son fichier."""
    trouvees: list[Path] = []
    for argument in arguments:
        for nom in sorted(glob.glob(argument)) or [argument]:
            chemin = Path(nom)
            if chemin.suffix == ".ots":
                chemin = Path(str(chemin)[:-4])
            if chemin not in trouvees:       # un glob *.json et *.ots vise le meme fichier
                trouvees.append(chemin)
    return trouvees


@contextlib.contextmanager
def _muet():
    """Tait les journaux du client OTS le temps d'un appel reseau.

    `create_timestamp` et `upgrade_command` ecrivent leurs avancements via le logger
    racine (« Calendar … Pending confirmation », « Failed! Timestamp not complete »).
    Nos propres dicts disent deja l'etat, en francais et de facon exploitable : ces
    lignes ne feraient que du bruit dans les journaux de la tache quotidienne.
    """
    import logging
    racine = logging.getLogger()
    ancien = racine.level
    racine.setLevel(logging.ERROR)
    try:
        yield
    finally:
        racine.setLevel(ancien)


def _ligne(etiquette: str, valeur) -> None:
    print(f"{etiquette:<14}{valeur}")


def _sourdine(niveau: int = 40) -> None:
    """Les avancements du client OTS (`INFO Submitting…`, `WARNING … Pending`) doublonnent
    ce que ce module affiche deja ; on les tait sauf demande explicite (`--verbeux`)."""
    import logging
    for nom in ("otsclient", "opentimestamps", "root"):
        logging.getLogger(nom).setLevel(niveau)


def _resume(chemin: Path, e: dict) -> None:
    print(f"{chemin}")
    _ligne("  statut", e["statut"])
    if e.get("empreinte"):
        _ligne("  empreinte", e["empreinte"])
    _ligne("  fichier", "correspond" if e["correspond"] else
           ("modifie" if e["correspond"] is False else "absent"))
    if e["calendriers"]:
        _ligne("  calendriers", ", ".join(u.split("//")[-1] for u in e["calendriers"]))
    if e["blocs"]:
        _ligne("  blocs", ", ".join(str(b) for b in e["blocs"]))
    _ligne("  preuve", e["preuve"])


def main(argv: list[str]) -> int:
    action = (argv[1] if len(argv) > 1 else "etat").lower()
    arguments = argv[2:]
    verbeux = "--verbeux" in arguments
    arguments = [a for a in arguments if a != "--verbeux"]
    dossier_copie = Path("horodatages")
    restants = []
    for argument in arguments:
        if argument.startswith("--dossier="):
            dossier_copie = Path(argument.split("=", 1)[1])
        else:
            restants.append(argument)
    arguments = restants
    _sourdine(20 if verbeux else 40)
    if action == "auto-test":
        import tempfile
        dossier = Path(tempfile.mkdtemp(prefix="ots-autotest-"))
        cible = dossier / "sonde.txt"
        cible.write_text("sonde opentimestamps " + time.strftime("%c"), encoding="utf-8")
        resultat = horodater(cible, delai=15)
        print(json.dumps({k: v for k, v in resultat.items()}, ensure_ascii=False, indent=2))
        e = verifier(cible)
        print(json.dumps(e, ensure_ascii=False, indent=2))
        return 0 if resultat.get("ok") and e["statut"] in ("en_attente", "confirmee") else 1
    if action in ("maj-dossier", "mettre-a-jour-dossier"):
        if not arguments:
            print("usage : python horodatage.py maj-dossier <dossier>")
            return 2
        resultats = maj_dossier(arguments[0])
        if not resultats:
            print(f"aucune preuve exploitable dans {arguments[0]}")
            return 0
        for ligne in resultats:
            blocs = ", ".join(str(b) for b in ligne.get("blocs") or []) or "-"
            nom = Path(ligne["fichier"]).name
            etat_ligne = ligne.get("statut", "?")
            print(f"{nom} : {etat_ligne} blocs {blocs}")
        return 0
    if not arguments:
        print("usage : python horodatage.py [horodater|etat|mettre-a-jour|verifier|auto-test]"
              " <fichier...>")
        return 2
    cibles = _cibles(arguments)
    code = 0
    for chemin in cibles:
        if action in ("horodater", "stamp"):
            resultat = horodater(chemin)
            if not resultat.get("ok"):
                print(f"{chemin}\n  ECHEC      {resultat.get('erreur')}")
                code = 1
                continue
            _ligne("horodate", resultat["preuve"])
            if resultat.get("deja"):
                _ligne("  remarque", "preuve deja presente : conservee telle quelle")
            _resume(chemin, etat(chemin))
        elif action in ("mettre-a-jour", "upgrade"):
            resultat = mettre_a_jour(chemin)
            if not resultat.get("ok"):
                print(f"{chemin}\n  ECHEC      {resultat.get('erreur')}")
                code = 1
                continue
            _ligne("maj", "changee" if resultat.get("change") else "inchangee")
            _resume(chemin, etat(chemin))
        elif action in ("copie", "instantane"):
            resultat = horodater_copie(chemin, dossier_copie)
            if not resultat.get("ok"):
                print(f"{chemin}\n  ECHEC      {resultat.get('erreur')}")
                code = 1
                continue
            _ligne("instantane", resultat["instantane"])
            _resume(Path(resultat["instantane"]), etat(resultat["instantane"]))
        elif action in ("verifier", "verify"):
            resultat = verifier(chemin)
            _resume(chemin, resultat)
            _ligne("  message", resultat.get("message", ""))
            if resultat["statut"] == "confirmee":
                pass
            elif resultat["statut"] == "en_attente":
                code = max(code, 2)
            else:
                code = 1
        else:                                   # etat / info
            _resume(chemin, etat(chemin))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
