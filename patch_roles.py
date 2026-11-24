"""Applique les remplacements de role (adm) dans bot_client.py, par numero de ligne."""
from pathlib import Path

p = Path(__file__).with_name("bot_client.py")
lignes = p.read_text(encoding="utf-8").split("\n")

# 1) on_texte : calculer le role en entree
for i, l in enumerate(lignes):
    if l.strip() == "texte = (update.message.text or \"\").strip()":
        lignes[i] = l.replace("texte =", "adm = est_admin(update)\n    texte =")
        break

remplacements = {
    202: ("ui.menu_principal(config.BOT_LABEL))", "ui.menu_principal(config.BOT_LABEL, adm))"),
    221: ("ui.fiche_vendeur(nom))", "ui.fiche_vendeur(nom, adm))"),
    224: ("ui.fiche_vendeur(nom))", "ui.fiche_vendeur(nom, adm))"),
    228: ("ui.fiche_vendeur(nom))", "ui.fiche_vendeur(nom, adm))"),
    309: ("ui.menu_principal(config.BOT_LABEL))", "ui.menu_principal(config.BOT_LABEL, adm))"),
    311: ("ui.menu_principal(config.BOT_LABEL))", "ui.menu_principal(config.BOT_LABEL, adm))"),
    323: ("ui.menu_principal(config.BOT_LABEL))", "ui.menu_principal(config.BOT_LABEL, adm))"),
}
for num, (avant, apres) in remplacements.items():
    if avant in lignes[num]:
        lignes[num] = lignes[num].replace(avant, apres)
        print(f"ligne {num + 1} : OK")
    else:
        print(f"ligne {num + 1} : NON TROUVE -> {lignes[num][:70]}")

p.write_text("\n".join(lignes), encoding="utf-8")
