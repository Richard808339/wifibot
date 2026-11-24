"""Generateur PDF minimal, sans dependance (Helvetica, texte brut, A4).

Suffisant pour une fiche client : titre, lignes de texte, plusieurs pages si besoin.
Pas de tableau graphique, pas de police embarquee — le PDF reste lisible partout.
"""
from __future__ import annotations

from datetime import datetime

LARGEUR, HAUTEUR = 595, 842          # A4 en points
MARGE = 56
INTERLIGNE = 16


def _echapper(texte: str) -> str:
    return (texte.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                 .replace("\r", ""))


def _latin1(texte: str) -> str:
    """PDF base14 = Latin-1 ; les caracteres hors jeu sont remplaces, jamais plantes."""
    return texte.encode("latin-1", "replace").decode("latin-1")


def construire(titre: str, lignes: list[str]) -> bytes:
    """Rend un PDF A4 : une ligne par element de `lignes`."""
    toutes = [_latin1(titre), ""] + [_latin1(str(l)) for l in lignes]
    par_page = int((HAUTEUR - 2 * MARGE) // INTERLIGNE)

    pages = [toutes[i:i + par_page] for i in range(0, len(toutes), par_page)] or [[""]]

    objets: list[bytes] = []

    def ajouter(contenu: bytes) -> int:
        objets.append(contenu)
        return len(objets)

    police = ajouter(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                     b"/Encoding /WinAnsiEncoding >>")

    numeros_pages: list[int] = []
    for numero, contenu_page in enumerate(pages, start=1):
        instructions = ["BT", f"/F1 11 Tf", f"{INTERLIGNE} TL",
                        f"{MARGE} {HAUTEUR - MARGE} Td"]
        for ligne in contenu_page:
            instructions.append(f"({_echapper(ligne)}) Tj T*")
        instructions += ["ET",
                         "BT /F1 8 Tf",
                         f"{MARGE} {MARGE - 20} Td",
                         f"(page {numero}/{len(pages)} - "
                         f"{_echapper(datetime.now().strftime('%d/%m/%Y %H:%M'))}) Tj ET"]
        flux = "\n".join(instructions).encode("latin-1", "replace")
        contenu = ajouter(b"<< /Length " + str(len(flux)).encode() + b" >>\nstream\n"
                          + flux + b"\nendstream")
        page = ajouter(f"<< /Type /Page /Parent PAGE_PARENT /MediaBox [0 0 {LARGEUR} {HAUTEUR}] "
                       f"/Resources << /Font << /F1 {police} 0 R >> >> "
                       f"/Contents {contenu} 0 R >>".encode())
        numeros_pages.append(page)

    enfants = " ".join(f"{n} 0 R" for n in numeros_pages)
    parent = ajouter(f"<< /Type /Pages /Kids [{enfants}] /Count {len(numeros_pages)} >>".encode())
    objets = [o.replace(b"PAGE_PARENT", f"{parent} 0 R".encode()) for o in objets]
    catalogue = ajouter(b"<< /Type /Catalog /Pages " + f"{parent} 0 R".encode() + b" >>")

    sortie = bytearray(b"%PDF-1.4\n")
    decalages: list[int] = []
    for numero, contenu in enumerate(objets, start=1):
        decalages.append(len(sortie))
        sortie += f"{numero} 0 obj\n".encode() + contenu + b"\nendobj\n"

    depart_xref = len(sortie)
    sortie += f"xref\n0 {len(objets) + 1}\n".encode()
    sortie += b"0000000000 65535 f \n"
    for decalage in decalages:
        sortie += f"{decalage:010d} 00000 n \n".encode()
    sortie += (f"trailer\n<< /Size {len(objets) + 1} /Root {catalogue} 0 R >>\n"
               f"startxref\n{depart_xref}\n%%EOF\n").encode()
    return bytes(sortie)
