"""Tableaux texte monospace des rapports clients.

Aucune dependance a Telegram ni au portail : les memes blocs servent a la page
web (dans <pre>) et au bot de surveillance. Les largeurs sont calculees sur le
contenu reel, jamais figees : un nom de Wi-Fi long ne casse pas l'alignement.
"""
from __future__ import annotations

SEP = " | "


def montant(valeur) -> str:
    """Nombre lisible en francs, sans separateur de milliers ambigu."""
    return f"{float(valeur or 0):,.0f} F".replace(",", " ")


def _tableau(entetes: list[str], lignes: list[list]) -> str:
    """Tableau aligne : en-tete, separateur, lignes. Toutes les lignes ont la
    meme longueur (les espaces de la derniere colonne sont conserves)."""
    entetes = [str(e) for e in entetes]
    lignes = [[str(c) for c in ligne] for ligne in lignes]
    largeurs = [max([len(entetes[i])] + [len(ligne[i]) for ligne in lignes])
                for i in range(len(entetes))]

    def ligne(cellules) -> str:
        return SEP.join(cellule.ljust(largeur)
                        for cellule, largeur in zip(cellules, largeurs))

    sortie = [ligne(entetes), "-+-".join("-" * largeur for largeur in largeurs)]
    sortie.extend(ligne(ligne_courante) for ligne_courante in lignes)
    return "\n".join(sortie)


def _bloc(titre: str, corps: str) -> str:
    largeur = max([len(titre)] + [len(l) for l in corps.splitlines()])
    return f"{titre}\n{'=' * largeur}\n{corps}"


def mikrotik(etat: dict, rapport: dict) -> str:
    """Bloc A : routeur global puis etat par client (meme routeur aujourd'hui)."""
    etat = etat or {}
    hote = etat.get("hote") or "(non configure)"
    age = etat.get("age_s")
    contact = f"il y a {age} s" if age is not None else "aucun"
    corps = [
        f"Routeur global : {hote}",
        f"Etat           : {etat.get('etat') or 'INCONNU'}",
        f"Dernier contact: {contact}",
        f"Detail         : {etat.get('detail') or '-'}",
        "",
        _tableau(["Zone", "Nom Wi-Fi", "Etat MikroTik"],
                 [[l["zone"], l["wifi"], l["mikrotik"]]
                  for l in (rapport or {}).get("lignes") or []]),
    ]
    return _bloc("MIKROTIK ACTIFS", "\n".join(corps))


def vendeurs(groupes: list[dict]) -> str:
    """Bloc B : zone -> nom du Wi-Fi -> vendeurs actifs."""
    lignes: list[str] = []
    for zone in groupes or []:
        lignes.append(zone.get("zone") or "NON RENSEIGNEE")
        for wifi in zone.get("wifis") or []:
            lignes.append(f"  {wifi.get('wifi') or 'SANS WIFI'}")
            for fiche in wifi.get("vendeurs") or []:
                tablette = (f" (tablette {fiche['tablette']})"
                            if fiche.get("tablette") else "")
                lignes.append(f"    - {fiche.get('nom') or '?'}{tablette}")
    if not lignes:
        lignes = ["Aucun vendeur actif."]
    return _bloc("VENDEURS PAR ZONE ET NOM DU WIFI", "\n".join(lignes))


def clients(rapport: dict) -> str:
    """Bloc E : une ligne par client + total (vendu / avance / manquant)."""
    rapport = rapport or {}
    lignes = [[l["zone"], l["wifi"], l["mikrotik"], l["vendeurs"],
               montant(l["vendu"]), montant(l["avance"]), montant(l["manquant"])]
              for l in rapport.get("lignes") or []]
    totaux = rapport.get("totaux") or {}
    lignes.append(["TOTAL", "Tous Wi-Fi", "", totaux.get("vendeurs", 0),
                   montant(totaux.get("vendu")), montant(totaux.get("avance")),
                   montant(totaux.get("manquant"))])
    return _bloc(f"RAPPORT GLOBAL DES CLIENTS ({rapport.get('jours', 30)} JOURS)",
                 _tableau(["Zone", "Nom Wi-Fi", "MikroTik", "Vendeurs", "Vendu",
                           "Avance", "Manquant"], lignes))


def ventes(donnees: dict) -> str:
    """Bloc C : tickets et montants jour / semaine / mois, puis total."""
    donnees = donnees or {}
    lignes = []
    for ligne in donnees.get("lignes") or []:
        lignes.append([ligne["zone"], ligne["wifi"],
                       ligne["jour"]["tickets"], ligne["semaine"]["tickets"],
                       ligne["mois"]["tickets"], montant(ligne["jour"]["montant"]),
                       montant(ligne["semaine"]["montant"]),
                       montant(ligne["mois"]["montant"])])
    totaux = donnees.get("totaux") or {}
    lignes.append(["TOTAL", "Tous Wi-Fi",
                   (totaux.get("jour") or {}).get("tickets", 0),
                   (totaux.get("semaine") or {}).get("tickets", 0),
                   (totaux.get("mois") or {}).get("tickets", 0),
                   montant((totaux.get("jour") or {}).get("montant")),
                   montant((totaux.get("semaine") or {}).get("montant")),
                   montant((totaux.get("mois") or {}).get("montant"))])
    return _bloc("TABLEAU DES VENTES PAR ZONE (TICKETS & MONTANTS)",
                 _tableau(["Zone", "Nom Wi-Fi", "Tkt J", "Tkt S", "Tkt M",
                           "Vendu J", "Vendu S", "Vendu M"], lignes))


def encaissements(donnees: dict) -> str:
    """Bloc D : avance et manquant 30 jours, par client puis total."""
    donnees = donnees or {}
    lignes = [[l["zone"], l["wifi"], montant(l["avance"]), montant(l["manquant"])]
              for l in donnees.get("lignes") or []]
    totaux = donnees.get("totaux") or {}
    lignes.append(["TOTAL", "Tous Wi-Fi", montant(totaux.get("avance")),
                   montant(totaux.get("manquant"))])
    return _bloc(f"ENCAISSEMENTS PAR ZONE ({donnees.get('jours', 30)} JOURS)",
                 _tableau(["Zone", "Nom Wi-Fi", "Avance 30 j", "Manquant 30 j"], lignes))


def sections(donnees: dict) -> list[str]:
    """Les cinq blocs, dans l'ordre de lecture de la page."""
    donnees = donnees or {}
    return [mikrotik(donnees.get("etat") or {}, donnees.get("clients") or {}),
            vendeurs(donnees.get("groupes") or []),
            clients(donnees.get("clients") or {}),
            ventes(donnees.get("ventes") or {}),
            encaissements(donnees.get("encaissements") or {})]
