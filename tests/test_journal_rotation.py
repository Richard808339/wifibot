"""Journaux : un démarrage = un journal neuf, l'ancien conservé sous un nom daté.

Sans rotation, une erreur vieille de cinq jours reste en tête du fichier et laisse croire
que le bot est cassé. Rien n'est supprimé : l'ancien journal est renommé, donc lisible.
"""
from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

os.environ.pop("WIFIBOT_LOG_DIR", None)      # on teste le vrai chemin de production

import config  # noqa: E402
import journal  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DOSSIER = RACINE / "tests" / "_journaux_rotation"


def verifie(nom: str, condition: bool, detail: str = "") -> None:
    if condition:
        ATTENDU["ok"] += 1
        print(f"  OK   {nom}")
    else:
        ATTENDU["ko"] += 1
        print(f"  ECHEC {nom}  {detail}")


def main() -> None:
    import shutil
    shutil.rmtree(DOSSIER, ignore_errors=True)
    DOSSIER.mkdir(parents=True)
    journal.config.BASE = DOSSIER
    logs = DOSSIER / "logs"
    logs.mkdir()

    print("== archiver ==")
    verifie("journal absent : rien à faire", journal.archiver(logs, "absent") is None, "")
    (logs / "vide.log").write_text("", encoding="utf-8")
    verifie("journal vide : rien à faire", journal.archiver(logs, "vide") is None, "")
    verifie("le journal vide reste en place", (logs / "vide.log").exists(), "")

    ancien = "2026-11-19 20:22:08,903 ERROR telegram.ext: Invalid token. Aborting retry loop\n"
    (logs / "bot.log").write_text(ancien, encoding="utf-8")
    archive = journal.archiver(logs, "bot")
    verifie("journal non vide archivé", archive is not None and archive.exists(),
            str(archive))
    verifie("nom daté", archive and archive.name.startswith("bot.") and archive.name.endswith(".log")
            and archive.name != "bot.log", str(archive))
    verifie("contenu de l'ancien journal conservé",
            archive is not None and "Invalid token" in archive.read_text(encoding="utf-8"), "")
    verifie("l'ancien nom est libéré", not (logs / "bot.log").exists(), "")

    (logs / "bot.log").write_text("deuxieme\n", encoding="utf-8")
    archive2 = journal.archiver(logs, "bot")
    verifie("deux archives le même jour ne s'écrasent pas",
            archive2 is not None and archive2.exists() and archive2 != archive and archive.exists(),
            f"{archive} / {archive2}")

    print("== configurer : le démarrage repart proprement ==")
    (logs / "bot_reel.log").write_text(ancien, encoding="utf-8")
    journal.configurer("bot_reel")
    actif = logs / "bot_reel.log"
    verifie("nouveau journal créé", actif.exists(), "")
    verifie("l'erreur d'hier n'est plus dans le journal actif",
            "Invalid token" not in actif.read_text(encoding="utf-8"), "")
    archives = sorted(logs.glob("bot_reel.*.log"))
    verifie("l'ancien est conservé à côté",
            len(archives) == 1 and "Invalid token" in archives[0].read_text(encoding="utf-8"),
            str(archives))

    logging.getLogger("test").info("demarrage propre")
    for h in logging.getLogger().handlers:
        h.flush()
    verifie("les lignes du nouveau démarrage vont dans le journal neuf",
            "demarrage propre" in actif.read_text(encoding="utf-8"), "")
    verifie("aucune erreur dans le journal actif",
            "ERROR" not in actif.read_text(encoding="utf-8"), "")

    print("== purge des archives ==")
    maintenant = datetime(2026, 11, 24, 17, 0, 0)
    (logs / "vieux.20261110-120000.log").write_text("vieux\n", encoding="utf-8")
    (logs / "vieux.20261103-120000.log").write_text("tres vieux\n", encoding="utf-8")
    (logs / "recent.20261122-120000.log").write_text("recent\n", encoding="utf-8")
    (logs / "suffixe.20261124-160728-1.log").write_text("recent aussi\n", encoding="utf-8")
    (logs / "vieux.log").write_text("journal actif\n", encoding="utf-8")
    (logs / "notes.log").write_text("pas une archive\n", encoding="utf-8")
    (logs / "vieux.20261110-120000.txt").write_text("autre extension\n", encoding="utf-8")
    (logs / "vieux.20261399-000000.log").write_text("date impossible\n", encoding="utf-8")
    (logs / "sous-dossier.20261110-120000.log").mkdir()

    supprimees = journal.purger(logs, 7, maintenant=maintenant)
    noms = sorted(f.name for f in supprimees)
    verifie("deux archives trop vieilles supprimées", len(supprimees) == 2, str(noms))
    verifie("les noms visés sont ceux du nom daté",
            noms == ["vieux.20261103-120000.log", "vieux.20261110-120000.log"], str(noms))
    verifie("archive récente conservée", (logs / "recent.20261122-120000.log").exists(), "")
    verifie("suffixe -1 récent conservé", (logs / "suffixe.20261124-160728-1.log").exists(), "")
    verifie("journal actif jamais touché", (logs / "vieux.log").exists(), "")
    verifie("fichier .log sans date conservé", (logs / "notes.log").exists(), "")
    verifie("autre extension conservée", (logs / "vieux.20261110-120000.txt").exists(), "")
    verifie("dossier au nom daté conservé", (logs / "sous-dossier.20261110-120000.log").is_dir(), "")
    verifie("date impossible dans le nom : conservée, aucun plantage",
            (logs / "vieux.20261399-000000.log").exists(), "")
    verifie("jours = 0 : rien n'est purgé",
            journal.purger(logs, 0, maintenant=maintenant) == [], "")
    verifie("répertoire absent : rien à faire",
            journal.purger(DOSSIER / "nulle-part", 7, maintenant=maintenant) == [], "")
    verifie("au-delà de la limite, tout part sauf l'actif",
            [f.name for f in journal.purger(logs, 1, maintenant=maintenant)]
            and (logs / "vieux.log").exists(), "")

    for h in list(logging.getLogger().handlers):
        logging.getLogger().removeHandler(h)
        h.close()
    (logs / "purge_reel.20261101-090000.log").write_text("vieux\n", encoding="utf-8")
    journal.configurer("purge_reel")
    actif_purge = logs / "purge_reel.log"
    verifie("configurer purge au démarrage", not (logs / "purge_reel.20261101-090000.log").exists(), "")
    for h in logging.getLogger().handlers:
        h.flush()
    verifie("la purge est écrite dans le journal",
            "purge des journaux" in actif_purge.read_text(encoding="utf-8"), "")

    print("== purge au démarrage, journal propre ==")
    verifie("le journal du démarrage n'annonce aucune erreur",
            "ERROR" not in actif_purge.read_text(encoding="utf-8"), "")

    for h in list(logging.getLogger().handlers):
        logging.getLogger().removeHandler(h)
        h.close()
    shutil.rmtree(DOSSIER, ignore_errors=True)
    print()
    print(f"verifications : {ATTENDU['ok']} OK, {ATTENDU['ko']} echec(s)")
    sys.exit(0 if ATTENDU["ko"] == 0 else 1)


if __name__ == "__main__":
    main()
