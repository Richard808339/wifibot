"""Faux routeur RouterOS en local : prouve que le client mikrotik.py parle le bon protocole."""
from __future__ import annotations

import socketserver
import sys
import threading
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import mikrotik  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}


def _mot(texte: str) -> bytes:
    brut = texte.encode()
    return bytes([len(brut)]) + brut


class FauxRouteur(socketserver.BaseRequestHandler):
    def _lire_exact(self, n: int) -> bytes:
        donnees = b""
        while len(donnees) < n:
            bloc = self.request.recv(n - len(donnees))
            if not bloc:
                raise ConnectionError
            donnees += bloc
        return donnees

    def _lire_mot(self) -> bytes:
        taille = self._lire_exact(1)[0]
        return self._lire_exact(taille) if taille else b""

    def _phrase(self) -> list[str]:
        mots = []
        while True:
            mot = self._lire_mot()
            if not mot:
                return mots
            mots.append(mot.decode())

    def _envoyer(self, *phrases: list[str]) -> None:
        charge = b"".join(b"".join(_mot(m) for m in p) + b"\x00" for p in phrases)
        self.request.sendall(charge)

    def handle(self) -> None:
        try:
            while True:
                mots = self._phrase()
                if not mots:
                    continue
                entete, args = mots[0], mots[1:]
                if entete == "/login":
                    mdp = next((a[1:].split("=", 1)[1] for a in args if a.startswith("=password=")), "")
                    if mdp != "secret":
                        self._envoyer(["!trap", "=message=invalid user name or password (6)"], ["!done"])
                    else:
                        self._envoyer(["!done"])
                elif entete == "/system/resource/print":
                    self._envoyer(["!re", "=version=7.15.3 (stable)", "=uptime=3w1d4h",
                                   "=cpu-load=7", "=free-memory=152000000"], ["!done"])
                elif entete == "/system/identity/print":
                    self._envoyer(["!re", "=name=MILLION-WIFI"], ["!done"])
                elif entete == "/ip/hotspot/active/print":
                    self._envoyer(["!re", "=user=MLN-8F4K2P", "=address=10.5.50.12"],
                                  ["!re", "=user=MLN-3T9W7R", "=address=10.5.50.19"],
                                  ["!done"])
                else:
                    self._envoyer(["!done"])
        except (ConnectionError, OSError):
            pass


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    serveur = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FauxRouteur)
    serveur.daemon_threads = True
    port = serveur.server_address[1]
    threading.Thread(target=serveur.serve_forever, daemon=True).start()

    print("== routeur joignable ==")
    e = mikrotik.etat("127.0.0.1", "admin", "secret", port=port)
    verifie("connexion + login acceptes", e["joignable"], str(e))
    verifie("identite du routeur", e.get("nom") == "MILLION-WIFI", str(e))
    verifie("version RouterOS lue", "7.15" in e.get("version", ""), str(e))
    verifie("uptime lu", e.get("uptime") == "3w1d4h", str(e))
    verifie("2 utilisateurs hotspot", e.get("actifs") == 2, str(e))
    verifie("codes tickets remontes", "MLN-8F4K2P" in e.get("utilisateurs", []), str(e))

    print("== mauvais mot de passe ==")
    e = mikrotik.etat("127.0.0.1", "admin", "faux", port=port)
    verifie("refuse", e["joignable"] is False, str(e))
    verifie("message du routeur remonte", "invalid" in e.get("erreur", ""), str(e))

    print("== routeur eteint ==")
    e = mikrotik.etat("127.0.0.1", "admin", "secret", port=1, timeout=2)
    verifie("signale injoignable", e["joignable"] is False, str(e))

    serveur.shutdown()
    print()
    print("RESULTAT :", "tout est vert" if ATTENDU["ko"] == 0 else f"{ATTENDU['ko']} echec(s)")
    raise SystemExit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
