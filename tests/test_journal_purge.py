"""Journaux : purge des archives de plus de N jours, sans jamais toucher au reste.

La date retenue est celle du NOM de l'archive (moment où elle a été créée) : un journal du
19/11 archivé aujourd'hui reste récent pour la purge — ce n'est pas son contenu qui compte
mais quand il a été mis de côté.
"""
from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

os.environ.pop("WIFIBOT_LOG_DIR", None)      # on teste le vrai chemin de production

import config  # noqa: E402
import journal  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DOSSIER = RACINE / "tests" / "_journaux_purge"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def nom_archive(nom: str, quand: datetime, suffixe: str = "") -> str:
    return f"{nom}.{quand.strftime('%Y%m%d-%H%M%S')}{suffixe}.log"


def main() -> None:
    import shutil
    shutil.rmtree(DOSSIER, ignore_errors=True)
    DOSSIER.mkdir(parents=True)
    journal.config.BASE = DOSSIER
    logs = DOSSIER / "logs"
    logs.mkdir()
    maintenant = datetime(2026, 11, 24, 12, 0, 0)

    print("== ce qui est purge et ce qui reste ==")
    vieux = nom_archive("bot", maintenant - timedelta(days=9))
    recent = nom_archive("bot", maintenant - timedelta(days=2))
    limite = nom_archive("bot", maintenant - timedelta(days=7))       # pile a la limite
    vieux_suffixe = nom_archive("bot", maintenant - timedelta(days=30), "-1")
    autre_brique = nom_archive("monitor", maintenant - timedelta(days=400))
    actif = "bot.log"
    inconnus = ["notes.log", "bot.20200101-000000.log.bak", "bot.log.1",
                "bot.20200101-000000.txt"]
    for nom in (vieux, recent, limite, vieux_suffixe, autre_brique, actif, *inconnus):
        (logs / nom).write_text("x\n", encoding="utf-8")

    supprimes = journal.purger(logs, 7, maintenant)
    noms = {f.name for f in supprimes}
    verifie("archive de 9 jours supprimée", vieux in noms and not (logs / vieux).exists(), str(noms))
    verifie("archive de 30 jours avec suffixe supprimée",
            vieux_suffixe in noms and not (logs / vieux_suffixe).exists(), str(noms))
    verifie("archive d'une autre brique supprimée aussi (dossier commun)",
            autre_brique in noms and not (logs / autre_brique).exists(), str(noms))
    verifie("archive de 2 jours conservée", (logs / recent).exists(), "")
    verifie("archive pile à 7 jours conservée", (logs / limite).exists(), "")
    verifie("journal actif intact", (logs / actif).exists(), "")
    verifie("fichiers non reconnus intacts", all((logs / n).exists() for n in inconnus),
            str([n for n in inconnus if not (logs / n).exists()]))
    verifie("compte des suppressions juste", len(supprimes) == 3, str(len(supprimes)))

    print("== garde-fous ==")
    verifie("jours=0 : rien n'est purgé", journal.purger(logs, 0, maintenant) == [], "")
    verifie("jours négatif : rien n'est purgé", journal.purger(logs, -3, maintenant) == [], "")
    verifie("les archives récentes survivent aux deux appels",
            (logs / recent).exists() and (logs / limite).exists(), "")
    verifie("dossier inexistant : liste vide",
            journal.purger(DOSSIER / "absent", 7, maintenant) == [], "")
    verifie("défaut = config.JOURNAL_JOURS", config.JOURNAL_JOURS >= 1, str(config.JOURNAL_JOURS))

    print("== date du nom, pas date de modification ==")
    # un journal du 19/11 archive aujourd'hui : nom = aujourd'hui -> il reste
    frais = nom_archive("portail", maintenant - timedelta(hours=1))
    (logs / frais).write_text("vieux contenu du 19/11\n", encoding="utf-8")
    ancien_mtime = (maintenant - timedelta(days=40)).timestamp()
    os.utime(logs / frais, (ancien_mtime, ancien_mtime))
    verifie("archive recente au contenu ancien conservée",
            journal.purger(logs, 7, maintenant) == [] and (logs / frais).exists(), "")

    print("== purge au démarrage (configurer) ==")
    # dossier vierge : le compte des suppressions doit être exact
    shutil.rmtree(logs, ignore_errors=True)
    logs.mkdir()
    journal.config.BASE = DOSSIER
    (logs / "portail.log").write_text("2026-11-19 ERROR Invalid token\n", encoding="utf-8")
    for nom in (nom_archive("portail", datetime.now() - timedelta(days=20)),
                nom_archive("portail", datetime.now() - timedelta(days=10)),
                nom_archive("portail", datetime.now() - timedelta(days=2))):
        (logs / nom).write_text("vieux\n", encoding="utf-8")
    journal.configurer("portail")
    actives = sorted(logs.glob("portail.*-*.log"))
    verifie("archives de plus de 7 jours supprimées au démarrage", len(actives) == 2,
            str([f.name for f in actives]))
    verifie("l'ancien journal actif est archivé, pas perdu",
            any("Invalid token" in f.read_text(encoding="utf-8") for f in actives), "")
    actif_portail = logs / "portail.log"
    verifie("nouveau journal actif présent", actif_portail.exists(), "")
    for h in logging.getLogger().handlers:
        h.flush()
    contenu = actif_portail.read_text(encoding="utf-8")
    verifie("la purge est annoncée dans le journal", "purge des journaux" in contenu, contenu[:200])
    verifie("le nombre d'archives supprimées est dit", "2 archive(s)" in contenu, contenu[:300])
    verifie("l'erreur du 19/11 n'est plus dans le journal actif", "Invalid token" not in contenu, "")

    for h in list(logging.getLogger().handlers):
        logging.getLogger().removeHandler(h)
        h.close()
    shutil.rmtree(DOSSIER, ignore_errors=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
