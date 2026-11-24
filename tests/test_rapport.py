"""Rapport des agents : contenu, verrou humain, et fraicheur au moment de l'envoi."""
import os
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
os.environ.setdefault("WIFIBOT_LOG_DIR", str(RACINE / "tests" / "_journaux_tests"))

import auth  # noqa: E402
import core  # noqa: E402
import rapport  # noqa: E402

ATTENDU = {"ok": 0, "ko": 0}
DB = RACINE / "tests" / "_sable_rapport.db"


def verifie(nom, condition, detail=""):
    ATTENDU["ok" if condition else "ko"] += 1
    print(f"  {'OK  ' if condition else 'ECHEC'} {nom}" + (f"  [{detail}]" if detail and not condition else ""))


class FauxMoniteur:
    """Cinq briques, comme le vrai moniteur, sans reseau ni base de surveillance."""

    def __init__(self):
        self.etats = [
            {"agent_id": "client", "nom": "Agent Client", "sante": "actif", "age_s": 17},
            {"agent_id": "mikrotik", "nom": "Agent MikroTik", "sante": "inactif", "age_s": 0,
             "detail": "non configure"},
            {"agent_id": "orchestrateur", "nom": "Agent Orchestrateur", "sante": "actif",
             "age_s": 20, "detail": "0 anomalie"},
            {"agent_id": "portail", "nom": "Agent Portail", "sante": "actif", "age_s": 21},
            {"agent_id": "surveillance", "nom": "Agent Surveillance", "sante": "actif", "age_s": 18},
        ]

    def agents(self):
        return self.etats

    def incidents(self, statut="ouvert", limite=20):
        return [{"id": 1, "cle": "impaye:KOFFI"}]

    def subscribers(self):
        return [{"chat_id": 123}, {"chat_id": 456}]

    def derniers_evenements(self, limite=500):
        maintenant = time.time()
        return [
            {"ts": maintenant - 60, "action": "ACCES_REFUSE", "bot_id": "portail",
             "detail": "origine=portail | ip=10.0.0.9 | mauvais mot de passe"},
            {"ts": maintenant - 120, "action": "ACCES_REFUSE", "bot_id": "client",
             "detail": "origine=bot_client | chat inconnu"},
            {"ts": maintenant - 300, "action": "VENDEUR_CREE", "bot_id": "portail", "detail": "x"},
            {"ts": maintenant - 3 * 86400, "action": "ACCES_REFUSE", "bot_id": "portail",
             "detail": "origine=portail | trop ancien"},
        ]


def preparer():
    DB.unlink(missing_ok=True)
    core.init_db(DB)
    auth.init_table(DB)
    core.creer_vendeur(DB, "koffi", "0707", "cocody", "jean", "k@ex.com")
    conn = core.connect(DB)
    with conn:
        conn.execute("INSERT INTO admins (chat_id, ajoute_le) VALUES (?, ?)", (123, "2026-11-22"))
        conn.execute("INSERT INTO acces_client (chat_id, vendeur, ajoute_le) VALUES (?, ?, ?)",
                     (999, "KOFFI", "2026-11-22"))
    conn.close()


def main():
    preparer()
    moniteur = FauxMoniteur()

    print("== contenu du tableau ==")
    donnees = rapport.construire(DB, moniteur)
    lignes = donnees["lignes"]
    verifie("une ligne par brique", len(lignes) == 5, str(len(lignes)))
    verifie("colonne agent remplie", all(l["agent"] for l in lignes))
    par_agent = {l["agent"]: l for l in lignes}
    verifie("etat avec age", par_agent["Agent Client"]["etat"].startswith("actif"), par_agent["Agent Client"]["etat"])
    verifie("intrus portail = 1 (le vieux refuse est ignore)", par_agent["Agent Portail"]["intrus"] == 1,
            str(par_agent["Agent Portail"]["intrus"]))
    verifie("intrus bot client = 1", par_agent["Agent Client"]["intrus"] == 1,
            str(par_agent["Agent Client"]["intrus"]))
    verifie("roles admins = 1", "admins 1" in par_agent["Agent Portail"]["roles"],
            par_agent["Agent Portail"]["roles"])
    verifie("roles vendeurs rattaches = 1", "vendeurs 1" in par_agent["Agent Client"]["roles"],
            par_agent["Agent Client"]["roles"])
    verifie("reseau mikrotik absent", par_agent["Agent MikroTik"]["reseau"] == "absent",
            par_agent["Agent MikroTik"]["reseau"])
    verifie("abonnes surveillance", "abonnes 2" in par_agent["Agent Surveillance"]["roles"],
            par_agent["Agent Surveillance"]["roles"])
    verifie("incidents comptes", "1 incident" in par_agent["Agent Surveillance"]["autres"],
            par_agent["Agent Surveillance"]["autres"])
    texte = donnees["texte"]
    for colonne in rapport.COLONNES:
        verifie(f"entete {colonne}", colonne in texte.split("\n")[1])
    verifie("bloc monospace", texte.count("<pre>") == 1 and texte.count("</pre>") == 1)
    verifie("message sous la limite Telegram", len(texte) < 4000, str(len(texte)))
    verifie("horodatage", "le " in texte or "/" in texte)

    print("== verrou humain ==")
    ok, message, ident = rapport.demander(DB, 777, "le bot client", est_admin=False)
    verifie("refus a un non-admin", not ok and ident is None, message)
    verifie("aucune demande creee pour un non-admin", core.approbations(DB) == [],
            str(core.approbations(DB)))
    ok, message, ident = rapport.demander(DB, 123, "le bot client", est_admin=True)
    verifie("demande creee pour l'admin", ok and ident, message)
    verifie("message annonce le verrou", "avant ton ✅" in message, message)
    verifie("le clic ne produit AUCUN rapport", rapport.pret(DB, ident) is None,
            "pret() doit rendre None avant validation")
    verifie("une seule demande en attente", len(core.approbations(DB)) == 1)
    ok2, message2, ident2 = rapport.demander(DB, 123, "le bot de surveillance", est_admin=True)
    verifie("deuxieme clic : pas de doublon", not ok2 and ident2 == ident, message2)
    verifie("toujours une seule demande", len(core.approbations(DB)) == 1)

    print("== validation puis envoi ==")
    ok, message, ligne = core.decider_approbation(DB, ident, True, 123)
    verifie("validation enregistree", ok, message)
    pret = rapport.pret(DB, ident)
    verifie("le rapport devient livrable apres le ✅", pret is not None, str(pret))
    # le tableau doit refleter l'etat du MOMENT DE L'ENVOI, pas du clic
    moniteur.etats[0]["sante"] = "erreur"
    moniteur.etats[0]["age_s"] = 240
    frais = rapport.construire(DB, moniteur)
    verifie("tableau construit apres validation (etat frais)",
            "erreur 240s" in frais["lignes"][0]["etat"], frais["lignes"][0]["etat"])
    rapport.livre(DB, ident)
    verifie("pas de deuxieme envoi pour la meme demande", rapport.pret(DB, ident) is None)
    verifie("livraison tracee", "rapport envoye" in (core.approbations(DB, "valide")[0]["detail"] or ""),
            str(core.approbations(DB, "valide")[0]["detail"]))

    ok, message, ident3 = rapport.demander(DB, 123, "le bot client", est_admin=True)
    verifie("une nouvelle demande apres livraison", ok and ident3 != ident, message)

    print("== refus ==")
    ok, message, ligne = core.decider_approbation(DB, ident3, False, 123)
    verifie("refus enregistre", ok, message)
    verifie("un refus ne livre rien", rapport.pret(DB, ident3) is None)

    print("== boutons dans les deux bots ==")
    sources = {nom: (RACINE / nom).read_text(encoding="utf-8")
               for nom in ("ui.py", "bot_surveillance.py", "bot_client.py")}
    verifie("bouton Rapports dans le clavier admin du bot client",
            'B("📄 Rapports", "rep:demander")' in sources["ui.py"])
    verifie("bouton Rapports dans le clavier du bot de surveillance",
            'B("📄 Rapports", "rep:demander")' in sources["bot_surveillance.py"])
    verifie("validations toujours accessibles dans le bot de surveillance",
            'B("⏳ Validations", "ap:list")' in sources["bot_surveillance.py"],
            "le bouton de validation ne doit jamais disparaitre")
    verifie("le bot client traite le clic", 'data == "rep:demander"' in sources["bot_client.py"])
    verifie("le bot de surveillance traite le clic",
            'data == "rep:demander"' in sources["bot_surveillance.py"])
    verifie("le rapport n'est construit que dans la branche de validation",
            sources["bot_surveillance.py"].count("rapport.construire") == 1,
            str(sources["bot_surveillance.py"].count("rapport.construire")))

    DB.unlink(missing_ok=True)
    print()
    if ATTENDU["ko"]:
        print(f"RESULTAT : {ATTENDU['ko']} echec(s) sur {ATTENDU['ok'] + ATTENDU['ko']}")
    else:
        print(f"RESULTAT : tout est vert ({ATTENDU['ok']} verifications)")


if __name__ == "__main__":
    main()
