"""Client RouterOS API (port 8728, ou 8729 en TLS) : lecture seule par defaut.

Sert a savoir, 24h/24, ce que le routeur voit vraiment : est-il joignable, combien
d'utilisateurs hotspot sont connectes, quel debit passe. Le but n'est pas de piloter
le routeur mais de comparer ses chiffres a ceux des tickets vendus.

Protocole RouterOS : chaque mot est prefixe par sa longueur, une phrase se termine
par un mot vide. Les reponses sont des phrases : "!done", "!trap", "!re"...
"""
from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass, field

PORT_API = 8728
PORT_API_TLS = 8729


class ErreurMikroTik(RuntimeError):
    pass


def _mot(texte: str) -> bytes:
    brut = texte.encode("utf-8")
    taille = len(brut)
    if taille < 0x80:
        return bytes([taille]) + brut
    if taille < 0x4000:
        return bytes([0x80 | (taille >> 8), taille & 0xFF]) + brut
    if taille < 0x200000:
        return bytes([0xC0 | (taille >> 16), (taille >> 8) & 0xFF, taille & 0xFF]) + brut
    if taille < 0x10000000:
        return bytes([0xE0 | (taille >> 24), (taille >> 16) & 0xFF,
                      (taille >> 8) & 0xFF, taille & 0xFF]) + brut
    raise ErreurMikroTik("mot trop long pour le protocole RouterOS")


@dataclass
class Reponse:
    lignes: list[dict] = field(default_factory=list)
    erreur: str | None = None
    done: bool = False


class Routeur:
    """Connexion unique, lecture de phrases RouterOS."""

    def __init__(self, hote: str, utilisateur: str, mot_de_passe: str,
                 port: int = PORT_API, timeout: float = 8.0, tls: bool = False):
        self.hote, self.utilisateur, self.mot_de_passe = hote, utilisateur, mot_de_passe
        self.port, self.timeout, self.tls = port, timeout, tls
        self.sock: socket.socket | None = None

    # ------------------------------------------------------------- transport --
    def _lire_exact(self, taille: int) -> bytes:
        morceaux, reste = [], taille
        while reste > 0:
            bloc = self.sock.recv(reste)
            if not bloc:
                raise ErreurMikroTik("routeur : connexion fermee")
            morceaux.append(bloc)
            reste -= len(bloc)
        return b"".join(morceaux)

    def _lire_mot(self) -> bytes:
        premier = self._lire_exact(1)[0]
        if premier < 0x80:
            return self._lire_exact(premier)
        if premier < 0xC0:
            return self._lire_exact(((premier & 0x3F) << 8) + self._lire_exact(1)[0])
        if premier < 0xE0:
            reste = self._lire_exact(2)
            return self._lire_exact(((premier & 0x1F) << 16) + (reste[0] << 8) + reste[1])
        reste = self._lire_exact(3)
        return self._lire_exact(((premier & 0x0F) << 24) + (reste[0] << 16) + (reste[1] << 8) + reste[2])

    def _phrase(self) -> list[str]:
        mots: list[str] = []
        while True:
            mot = self._lire_mot()
            if not mot:
                return mots
            mots.append(mot.decode("utf-8", "replace"))

    # ------------------------------------------------------------------ api --
    def connecter(self) -> None:
        self.sock = socket.create_connection((self.hote, self.port), timeout=self.timeout)
        if self.tls:
            contexte = ssl.create_default_context()
            contexte.check_hostname = False
            contexte.verify_mode = ssl.CERT_NONE
            self.sock = contexte.wrap_socket(self.sock, server_hostname=self.hote)
        rep = self.commande("/login", f"=name={self.utilisateur}", f"=password={self.mot_de_passe}")
        if rep.erreur:
            self.fermer()
            raise ErreurMikroTik(rep.erreur)

    def fermer(self) -> None:
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None

    def commande(self, *mots: str) -> Reponse:
        if not self.sock:
            raise ErreurMikroTik("routeur : connexion non ouverte")
        charge = b"".join(_mot(m) for m in mots) + b"\x00"
        self.sock.sendall(charge)
        reponse = Reponse()
        while True:
            phrase = self._phrase()
            if not phrase:
                continue
            entete = phrase[0]
            if entete == "!re":
                donnees = {}
                for mot in phrase[1:]:
                    if mot.startswith("=") and "=" in mot[1:]:
                        cle, valeur = mot[1:].split("=", 1)
                        donnees[cle] = valeur
                reponse.lignes.append(donnees)
            elif entete == "!trap":
                details = {m[1:].split("=", 1)[0]: m.split("=", 1)[1]
                           for m in phrase[1:] if "=" in m}
                reponse.erreur = details.get("message", "erreur RouterOS")
            elif entete in ("!done", "!fatal"):
                reponse.done = True
                if entete == "!fatal":
                    reponse.erreur = "session fermee par le routeur"
                return reponse

    def __enter__(self) -> "Routeur":
        self.connecter()
        return self

    def __exit__(self, *_exc) -> None:
        self.fermer()

    # --------------------------------------------------------------- lectures --
    def ressources(self) -> dict:
        rep = self.commande("/system/resource/print")
        return rep.lignes[0] if rep.lignes else {}

    def identite(self) -> dict:
        rep = self.commande("/system/identity/print")
        return rep.lignes[0] if rep.lignes else {}

    def hotspot_actifs(self) -> list[dict]:
        for chemin in ("/ip/hotspot/active/print", "/ip/hotspot/user/print"):
            rep = self.commande(chemin)
            if rep.lignes:
                return rep.lignes
        return []

    def interfaces(self) -> list[dict]:
        return self.commande("/interface/print").lignes


def etat(hote: str, utilisateur: str, mot_de_passe: str, port: int = PORT_API,
         timeout: float = 8.0, tls: bool = False) -> dict:
    """Photo du routeur. Ne leve pas : renvoie {'joignable': False, 'erreur': ...}."""
    try:
        with Routeur(hote, utilisateur, mot_de_passe, port, timeout, tls) as r:
            res = r.ressources()
            ident = r.identite()
            actifs = r.hotspot_actifs()
            return {
                "joignable": True,
                "nom": ident.get("name", hote),
                "version": res.get("version", "?"),
                "uptime": res.get("uptime", "?"),
                "cpu": res.get("cpu-load", "?"),
                "memoire_libre": res.get("free-memory", "?"),
                "actifs": len(actifs),
                "utilisateurs": [u.get("user") or u.get("name") for u in actifs][:20],
                "seances": [{"user": u.get("user") or u.get("name") or "",
                             "address": u.get("address") or "",
                             "uptime": u.get("uptime") or ""} for u in actifs],
            }
    except (OSError, ErreurMikroTik, ValueError) as exc:
        return {"joignable": False, "erreur": f"{type(exc).__name__}: {exc}"}


if __name__ == "__main__":   # python mikrotik.py 192.168.88.1 admin motdepasse
    import json
    import sys

    if len(sys.argv) < 4:
        print("usage : python mikrotik.py <ip> <utilisateur> <mot_de_passe> [port]")
        raise SystemExit(2)
    port = int(sys.argv[4]) if len(sys.argv) > 4 else PORT_API
    print(json.dumps(etat(sys.argv[1], sys.argv[2], sys.argv[3], port), ensure_ascii=False, indent=2))
