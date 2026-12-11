"""Lecture d'une page produit par sélecteurs CSS, et recherche de sélecteurs cohérents sur 3 pages.

Utilisé par l'assistant d'ajout (étape « Lecture ») et par l'adaptateur « selecteurs » du scanner.
"""
from __future__ import annotations

import re
from typing import Optional

from bs4 import BeautifulSoup

from .adapters import DEFAULT_IN, DEFAULT_OUT, Result, _money, _sku
from .db import parse_price

CHAMPS = ("nom", "prix", "stock", "reference")

STOCK_IN = DEFAULT_IN + r"|disponible imm[ée]diatement|exp[ée]di[ée] sous|auf lager|lieferbar|op voorraad|disponibile"
STOCK_OUT = DEFAULT_OUT + r"|rupture de stock|plus disponible|ausverkauft|nicht verf[üu]gbar|uitverkocht|esaurito|" \
                          r"sur commande|en r[ée]approvisionnement|bient[ôo]t disponible|coming soon|pre-?order"
_PRIX = re.compile(r"\d[\d\s.,']*\s*(?:€|£|\$|eur|gbp|usd|chf)|(?:€|£|\$|chf)\s*\d", re.I)
_REF = re.compile(r"\b(?:r[ée]f(?:[ée]rence)?|code|sku|mpn|art(?:icle|\.)?\s*(?:n[o°r]\.?)?|ean)\s*[:#.]?\s*"
                  r"([A-Z0-9][A-Z0-9._/-]{2,30})", re.I)


def texte(node) -> str:
    return " ".join(node.get_text(" ").split()) if node is not None else ""


def lire(soup, sel: str) -> str:
    """Texte du premier élément trouvé ; « sel@attr » lit un attribut (ex. meta[itemprop=price]@content)."""
    if not sel:
        return ""
    css, _, attr = sel.partition("@")
    try:
        node = soup.select_one(css.strip())
    except Exception:  # sélecteur invalide
        return ""
    if node is None:
        return ""
    if attr:
        return " ".join(str(node.get(attr.strip()) or "").split())
    return texte(node)


def etat_stock(txt: str) -> Optional[bool]:
    if not txt:
        return None
    if re.search(STOCK_OUT, txt, re.I):
        return False
    if re.search(STOCK_IN, txt, re.I):
        return True
    return None


def valeur_reference(txt: str) -> str:
    m = _REF.search(txt or "")
    return _sku(m.group(1)) if m else _sku((txt or "").strip()) if txt and len(txt) <= 32 else ""


def parse_selecteurs(text: str, l: dict, sel: dict):
    """Lit une page produit : données structurées (PrestaShop, JSON-LD) quand elles existent, et les sélecteurs
    validés pour les champs qui manquent ou qui ont été réglés à la main. Renvoie (Result, soup)."""
    from .adapters import parse_product

    base, soup = parse_product(text, l)
    if base.error:
        base = Result()
    nom = lire(soup, sel["nom"]) if sel.get("nom") else (base.name or lire(soup, "h1"))
    price = base.price
    if sel.get("prix"):
        p = parse_price(lire(soup, sel["prix"]), l.get("currency", "EUR"))
        price = _money(f"{p[0]:.2f}", p[1]) if p else None
    st = etat_stock(lire(soup, sel["stock"])) if sel.get("stock") else base.in_stock
    ref = valeur_reference(lire(soup, sel["reference"])) if sel.get("reference") else (base.sku or "")
    if st is None:
        return Result(error="Statut de stock illisible", name=nom or None, price=price, sku=ref or None), soup
    return Result(in_stock=st, price=price, sku=ref or None, name=nom or None, qty=base.qty), soup


# --------------------------------------------------------------------------- recherche
def _chemin(node) -> list:
    """Sélecteurs candidats pour un élément : du plus précis au plus général."""
    out = []
    if node.get("id") and not re.search(r"\d{3,}", node["id"]):
        out.append(f"#{node['id']}")
    for attr in ("itemprop", "data-test", "data-testid", "data-qa"):
        if node.get(attr):
            out.append(f"{node.name}[{attr}=\"{node[attr]}\"]")
    classes = [c for c in node.get("class") or [] if not re.search(r"\d{3,}|active|selected|js-", c)]
    if classes:
        out.append(node.name + "".join(f".{c}" for c in classes[:2]))
        out.append("." + classes[0])
        parent = node.parent
        pcls = [c for c in (parent.get("class") or []) if not re.search(r"\d{3,}", c)] if parent is not None else []
        if pcls:
            out.append(f".{pcls[0]} .{classes[0]}")
    elif node.parent is not None:
        pcls = [c for c in (node.parent.get("class") or []) if not re.search(r"\d{3,}", c)]
        if pcls:
            out.append(f".{pcls[0]} > {node.name}")
    return out


def _candidats(soup, champ: str) -> list:
    nodes = []
    body = soup.body or soup
    for node in body.find_all(True):
        if node.name in ("script", "style", "noscript", "html", "body", "head", "option", "select"):
            continue
        t = texte(node)
        if not t or len(t) > 160:
            continue
        own = "".join(node.find_all(string=True, recursive=False)).strip()
        if champ == "prix" and _PRIX.search(t) and len(t) < 40 and (own or not node.find(True)):
            nodes.append(node)
        elif champ == "stock" and etat_stock(t) is not None and len(t) < 80:
            nodes.append(node)
        elif champ == "reference" and _REF.search(t) and len(t) < 60:
            nodes.append(node)
        elif champ == "nom" and node.name in ("h1", "h2") and len(t) > 3:
            nodes.append(node)
    return nodes


def valeur(champ: str, txt: str) -> Optional[str]:
    """Valeur cohérente pour le champ, ou None si le texte ne convient pas."""
    if not txt:
        return None
    if champ == "prix":
        p = parse_price(txt)
        return txt if p and p[0] > 0 else None
    if champ == "stock":
        st = etat_stock(txt)
        return None if st is None else ("En stock" if st else "Rupture")
    if champ == "reference":
        return valeur_reference(txt) or None
    return txt if 3 <= len(txt) <= 200 else None


def proposer(pages: list, champ: str) -> Optional[dict]:
    """Cherche un sélecteur qui donne une valeur cohérente sur toutes les pages (3 en général).

    pages : textes HTML. Renvoie {"selecteur", "valeurs"} ou None.
    """
    soups = [BeautifulSoup(p, "lxml") for p in pages]
    if not soups:
        return None
    tried = set()
    for node in _candidats(soups[0], champ):
        for sel in _chemin(node):
            if sel in tried:
                continue
            tried.add(sel)
            vals = [valeur(champ, lire(s, sel)) for s in soups]
            if all(vals):
                return {"selecteur": sel, "valeurs": vals}
    return None


def evaluer(pages: list, champ: str, sel: str) -> list:
    """Valeurs lues par un sélecteur saisi à la main sur chaque page (None si rien de cohérent)."""
    soups = [BeautifulSoup(p, "lxml") for p in pages]
    return [valeur(champ, lire(s, sel)) for s in soups]
