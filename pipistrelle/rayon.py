"""Lecture d'un rayon : les vignettes produit d'une page de liste (nom, prix, stock, lien).

Une requête par page de rayon, au lieu d'une par fiche produit (méthode « Pages HTML ») : c'est la lecture polie
des boutiques dont le rayon montre déjà le prix et le stock (Magento, PrestaShop, JTL, BigCommerce, VirtueMart…).

Les vignettes sont trouvées seules : un prix, un lien, et des voisines qui leur ressemblent. Le classement du
catalogue trie ensuite (menus, bandeaux et accessoires ne sont pas des cartes reconnues). Des sélecteurs CSS
(`selecteurs` : carte, nom, prix, stock, lien) remplacent la recherche automatique quand elle se trompe.
"""
from __future__ import annotations

import json
import re
from typing import Callable, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .adapters import Discovery, Result, _allowed, _cat, _host, _http_error, _money, _reconnus
from .db import parse_price
from .selecteurs import STOCK_IN, STOCK_OUT, lire, texte

# un prix : un montant accolé à une devise (symbole ou code), dans un texte court
_PRIX = re.compile(r"(?:€|£|\$|₹|₩|\bchf|\bsfr\.?)\s*\d|\d[\d\s.,']*\s*(?:€|£|\$|₹|₩|원|zł|ft|kč|eur|gbp|usd|chf|pln|huf|czk|inr|krw|sek|dkk|nok)"
                   r"(?![a-z])", re.I)
# mots et classes CSS qui disent le stock sur une vignette (en plus de ceux des fiches produit)
_TXT_OUT = re.compile(STOCK_OUT + r"|notify me|back-?order|niedost[ęe]pn|brak w magazynie|powiadom o dost[ęe]pno[śs]ci|"
                      r"nicht (?:auf lager|lieferbar)|niet op voorraad|nincs (?:rakt[áa]ron|k[ée]szleten)|"
                      r"nie je skladom|nen[íi] skladem|vypredan[ée]|εξαντλ|품절|agotado|non disponibile|indispon[íi]vel|esgotado|"
                      r"[ée]rtes[íi]t[ée]s|get notified|ei varastossa|loppu(?:nut)?\b", re.I)
_TXT_IN = re.compile(STOCK_IN + r"|add to basket|buy now|choose options|in den warenkorb|in winkelwagen|do koszyka|"
                     r"dodaj do koszyka|kos[áa]rba|do ko[šs][íi]ka|k[úu]pi[ťt]|στο καλάθι|aggiungi al carrello|"
                     r"a[ñn]adir al carrito|l[äa]gg i varukorg|장바구니|sofort verf[üu]gbar|varastossa|adicionar ao carrinho|"
                     r"em stock", re.I)
_CL_OUT = re.compile(r"out-?of-?stock|outofstock|sold-?out|soldout|unavailable|no-?stock|not-?available|"
                     r"avail(?:ability)?-?(?:out|no|none)", re.I)
_CL_IN = re.compile(r"in-?stock|instock|tocart|add-?to-?cart|addtocart|add_to_cart|btn-cart|buy-?now|"
                    r"avail(?:ability)?-?(?:in|yes)", re.I)
# zones de la page qui ne sont pas le rayon
_HORS_BALISE = ("header", "nav", "footer")
_HORS_CLASSE = re.compile(r"menu|minicart|mini-cart|offcanvas|breadcrumb", re.I)
# liens et libellés qui ne sont pas le nom du produit
_PAS_UN_NOM = re.compile(r"^(?:add to|ajouter|in den|do koszyka|quick ?view|details?|more|compare|wish|choose options|"
                         r"notify me|buy now|voir|view|zobacz|więcej)\b|wish ?list|wunschzettel|vergleichsliste", re.I)
_LIEN_OUTIL = re.compile(r"cart|basket|wishlist|compare|login|account|javascript:|mailto:|tel:|#$", re.I)
_ANCIEN_PRIX = re.compile(r"old|regular|was|strike|list-?price|crossed|before|rrp|msrp", re.I)
_HORS_TAXE = re.compile(r"exclud|excl-|-excl|ex-?vat|exvat|netto|-ht$|-ht |sans-taxe|without-tax", re.I)   # prix hors taxes
_HT_TEXTE = re.compile(r"\bHT\b|hors taxes?|excl\.|ex\.? ?vat|\bnetto\b|zzgl|\+ ?[áa]fa", re.I)
_BLOC_DISPO = re.compile(r"availab|disponib", re.I)
_DOLLARS = ("AUD", "CAD", "NZD", "SGD", "HKD", "MXN")
_NOM_CLASSE = re.compile(r"(?:^|[-_])(?:name|title|titre|nom)(?:$|[-_])", re.I)


_CENTIMES_A_PART = re.compile(r"(\d)\s+(\d{2})(?=\s*(?:zł|€|kč|ft|lei|kr|\$|£|eur|pln|czk|ron|huf|sek|dkk)(?![a-z]))",
                             re.I)


def _prix_texte(t: str) -> str:
    """« $309 .95 » (centimes en exposant) se lit « $309.95 » ; « 31 50 zł » (centimes dans leur propre balise :
    « 31<div>50</div><div>zł</div> ») se lit « 31,50 zł ». Un groupe de milliers a trois chiffres, jamais deux."""
    t = re.sub(r"(\d)\s+([.,]\d{2})(?!\d)", r"\1\2", t or "")
    return _CENTIMES_A_PART.sub(r"\1,\2", t)


def _hors_rayon(node) -> bool:
    for p in node.parents:
        if p.name in _HORS_BALISE:
            return True
        if any(_HORS_CLASSE.search(k) for k in (p.get("class") or [])) or _HORS_CLASSE.search(p.get("id") or ""):
            return True
    return False


def _prix_propre(n) -> str:
    """Texte de prix posé directement dans l'élément, hors de ses enfants : « CHF32.90 <span>Hors taxe : CHF30.43</span> »."""
    t = " ".join("".join(n.find_all(string=True, recursive=False)).split())
    return t if t and _PRIX.search(t) else ""


def _noeuds_prix(racine) -> list:
    """Éléments dont le texte court est un prix : les plus intérieurs (« <b>560,000</b> 원 » compte pour un), et
    ceux qui portent un prix dans leur propre texte à côté d'un enfant qui en porte un autre."""
    cand = []
    for n in racine.find_all(True):
        if n.name in ("script", "style", "noscript", "option", "select", "del", "s", "strike"):
            continue
        t = texte(n)
        if t and len(t) < 60 and _PRIX.search(t):
            cand.append(n)
    ids = {id(n) for n in cand}
    out = []
    for n in cand:
        if any(id(d) in ids for d in n.find_all(True)) and not _prix_propre(n):
            continue
        # « 50 zł » n'est que la partie des centimes quand le parent dit « 31 50 zł » : c'est le parent qu'on garde
        for _ in range(2):
            p = n.parent
            if p is None or p.name in ("body", "html") or not _CENTIMES_A_PART.search(texte(p)) or len(texte(p)) >= 40:
                break
            n = p
        if all(n is not x for x in out):        # « is » : deux balises de même contenu sont deux prix distincts
            out.append(n)
    return out


def _texte_prix(n) -> str:
    return _prix_propre(n) if any(_PRIX.search(texte(d)) for d in n.find_all(True)) and _prix_propre(n) else texte(n)


def vignettes(soup) -> list:
    """Éléments qui portent chacun un produit : on monte depuis chaque prix jusqu'au bloc dont les frères
    portent eux aussi un prix et un lien."""
    tous = _noeuds_prix(soup.body or soup)
    prix = [p for p in tous if not _hors_rayon(p)]
    if len(prix) < 3 <= len(tous):          # balisage bancal (tout le rayon dans un <header>) : on ne filtre plus
        prix = tous
    ids = {id(p) for p in prix}
    compte: dict = {}

    def nb(x) -> int:                       # prix portés par x (mémorisé : appelé souvent)
        k = id(x)
        if k not in compte:
            compte[k] = (1 if k in ids else 0) + sum(1 for d in x.find_all(True) if id(d) in ids)
        return compte[k]

    vues, out = set(), []
    for p in prix:
        n = p
        while n.parent is not None and n.parent.name not in ("body", "html", "[document]"):
            par = n.parent
            freres = [c for c in par.find_all(True, recursive=False) if nb(c) and c.find("a", href=True)]
            if len(freres) >= 2 and n.find("a", href=True):
                break
            n = par
        else:
            continue
        if id(n) not in vues:
            vues.add(id(n))
            out.append(n)
    return out


def _nom_et_lien(carte, base: str, sel: dict) -> tuple:
    if sel.get("nom"):
        nom = lire(carte, sel["nom"])
    else:
        nom = ""
        for n in carte.find_all(True):
            classes = " ".join(n.get("class") or [])
            if n.name in ("h2", "h3", "h4", "h5", "h6") or n.get("itemprop") == "name" or _NOM_CLASSE.search(classes):
                t = n.get("content") if n.name == "meta" else texte(n)
                if t and 4 <= len(t) <= 220 and not _PAS_UN_NOM.search(t) and not _PRIX.search(t[:12]):
                    nom = t
                    break
    liens = []
    for a in carte.find_all("a", href=True):
        if _LIEN_OUTIL.search(a["href"]):
            continue
        img = a.find("img")
        t = " ".join((a.get_text(" ", strip=True) or a.get("title") or (img.get("alt") if img else "") or "").split())
        liens.append((a, t))
    if sel.get("lien"):
        try:
            cible = carte.select_one(sel["lien"])
        except Exception:
            cible = None
        url = urljoin(base, cible["href"]) if cible is not None and cible.get("href") else ""
    else:
        choisi = next((a for a, t in liens if nom and t and (t == nom or nom in t or t in nom)), None)
        if choisi is None:
            textes = [(a, t) for a, t in liens if len(t) > 3 and not _PAS_UN_NOM.search(t)]
            choisi = max(textes, key=lambda x: len(x[1]))[0] if textes else (liens[0][0] if liens else None)
        url = urljoin(base, choisi["href"]).split("#")[0] if choisi is not None else ""
        if not nom and choisi is not None:
            nom = next(t for a, t in liens if a is choisi)
    return " ".join(nom.split()), url


def _prix(carte, devise: str, sel: dict) -> Optional[str]:
    if sel.get("prix"):
        p = parse_price(_prix_texte(lire(carte, sel["prix"])), devise)
        return _money(f"{p[0]:.2f}", p[1]) if p and p[0] > 0 else None
    lus, anciens = [], []       # (dans un bloc « price », montant, devise)
    for n in _noeuds_prix(carte):
        classes = " ".join(k for x in [n, *list(n.parents)[:3]] if x is not None and x.name for k in (x.get("class") or []))
        if _HORS_TAXE.search(classes):
            continue
        cible = anciens if _ANCIEN_PRIX.search(classes) else lus
        brut = _prix_texte(_texte_prix(n))
        if _HT_TEXTE.search(brut):
            continue                        # « 92,30 € HT » à côté de « 110,76 € TTC » : on garde le TTC
        p = parse_price(brut, devise)
        if p and p[0] > 0:
            if p[1] == "USD" and devise in _DOLLARS and "US" not in brut.upper():
                p = (p[0], devise)          # « $ » d'une boutique australienne ou canadienne : sa propre devise
            cible.append((bool(re.search(r"price|prix|preis|cena|prijs", classes, re.I)), p))
    lus = lus or anciens        # « regular » seul (Pi-Shop.hu : « product-price--regular ») : c'est le prix
    if not lus:
        return None
    if any(dans for dans, _p in lus):       # une remise ou un port affichés hors du bloc de prix ne comptent pas
        lus = [x for x in lus if x[0]]
    p = min((p for _d, p in lus), key=lambda x: x[0])   # « de 290 à 349 € », prix remisé : le plus bas qu'on paie
    return _money(f"{p[0]:.2f}", p[1])


def _stock(carte, sel: dict) -> Optional[bool]:
    """Vrai, faux, ou None quand la vignette ne dit rien du stock."""
    if sel.get("stock"):
        t = lire(carte, sel["stock"])
        return False if _TXT_OUT.search(t) else True if _TXT_IN.search(t) else None
    t = texte(carte) + " " + " ".join(str(n.get("value") or n.get("title") or n.get("aria-label") or "")
                                      for n in carte.find_all(["input", "button", "a"]))
    if _TXT_OUT.search(t):
        return False
    if _TXT_IN.search(t):
        return True
    for bloc in carte.find_all(class_=_BLOC_DISPO):       # PrestaShop 1.6 : la couleur du libellé de disponibilité
        cl = " ".join(k for n in [bloc, *bloc.find_all(True)] for k in (n.get("class") or []))
        if re.search(r"label-danger|text-danger", cl):
            return False
        if re.search(r"label-success|text-success", cl):
            return True                   # en stock, ou expédié sous quelques jours (« Expédition : 3 jours ouvrables »)
    classes = " ".join(k for n in [carte, *carte.find_all(True)] for k in (n.get("class") or []))
    hors, en = bool(_CL_OUT.search(classes)), bool(_CL_IN.search(classes))
    return None if hors == en else en


def _wix(html: str, base: str) -> list:
    """Boutique Wix : le catalogue est posé en JSON dans la page (nom, prix, stock, adresse), que les vignettes
    affichées ne disent pas tout (pas de stock). Relevé chez Khadas le 11/12/2026."""
    i = html.find('"productsWithMetaData":{"list":[')
    if i < 0:
        return []
    try:
        produits, _fin = json.JSONDecoder().raw_decode(html, i + len('"productsWithMetaData":{"list":'))
    except ValueError:
        return []
    out = []
    for p in produits if isinstance(produits, list) else []:
        if not isinstance(p, dict) or not p.get("name") or not p.get("urlPart"):
            continue
        prix = _money(f"{float(p['price']):.2f}", str(p.get("currency") or "")) if isinstance(p.get("price"), (int, float)) \
            and p["price"] > 0 else None
        stock = p.get("isInStock") if isinstance(p.get("isInStock"), bool) else None
        out.append({"nom": " ".join(str(p["name"]).split()), "url": urljoin(base, "/product-page/" + str(p["urlPart"])),
                    "prix": prix, "stock": stock})
    return out


def lire_page(html: str, base: str, devise: str = "EUR", sel: Optional[dict] = None) -> list:
    """[{nom, url, prix, stock}] des vignettes d'une page de rayon (stock None : la vignette n'en dit rien)."""
    sel = sel or {}
    if not sel.get("carte"):
        wix = _wix(html, base)
        if wix:
            return wix
    soup = BeautifulSoup(html, "lxml")
    if sel.get("carte"):
        try:
            cartes = soup.select(sel["carte"])
        except Exception:
            cartes = []
    else:
        cartes = vignettes(soup)
    out, vus = [], set()
    for c in cartes:
        nom, url = _nom_et_lien(c, base, sel)
        if not nom or not url or url in vus or _host(url) != _host(base):
            continue
        vus.add(url)
        out.append({"nom": nom, "url": url, "prix": _prix(c, devise, sel), "stock": _stock(c, sel)})
    return out


def discover_liste(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """Lit les vignettes des pages de rayon (`url`, `urls`, `pages` pages par rayon, paramètre `page_param`).

    Une vignette sans indication de stock n'est gardée que si la source dit quoi en penser (`stock_defaut`).
    """
    c = _cat(cat)
    allowed = _allowed(src)
    sel = src.get("selecteurs") or {}
    devise = src.get("currency", "EUR")
    defaut = src.get("stock_defaut")
    urls = src.get("urls") or [src["url"]]
    param = src.get("page_param", "page")
    out = Discovery()
    vus: set = set()
    total = sans_stock = 0
    for ui, base in enumerate(urls):
        for page in range(1, int(src.get("pages", 1)) + 1):
            pu = base if page == 1 else f"{base}{'&' if '?' in base else '?'}{param}={page}"
            r = http(pu)
            if r.status_code != 200:
                if ui == 0 and page == 1:
                    e = _http_error(r)
                    return Discovery(error=e.error, blocked=e.blocked)
                break
            avant = len(vus)
            for v in lire_page(r.text, pu, devise, sel):
                if v["url"] in vus:
                    continue
                vus.add(v["url"])
                total += 1
                verdict = c.classer(v["nom"])
                code = verdict.code
                if not code:
                    if not tout:
                        continue
                    code = verdict.etat
                elif allowed and code not in allowed:
                    continue
                stock = v["stock"] if v["stock"] is not None else defaut
                if stock is None and code not in ("x", "?"):
                    sans_stock += 1
                    continue
                out.items.append(({"vendor": src["vendor"], "country": src["country"], "product": code, "sku": "",
                                   "description": v["nom"], "adapter": "liste", "url": v["url"]},
                                  Result(in_stock=bool(stock), price=v["prix"], name=v["nom"])))
                if len(out.items) >= int(src.get("max_items", 200)):
                    break
            if page > 1 and len(vus) == avant:
                break
    out.notes = {"vignettes": total, "sans_stock": sans_stock}
    if not _reconnus(out.items) and not (tout and out.items):
        out.error = ("Aucune vignette produit trouvée sur cette page (rayon rendu en JavaScript ?)" if not total else
                     f"{sans_stock} carte(s) reconnue(s), mais leur vignette ne dit rien du stock" if sans_stock else
                     f"Aucune carte reconnue parmi les {total} produits de ce rayon")
    return out
