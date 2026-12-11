"""Lecture du stock.

Fiche unique (listing) -> Result :
  shopify, prestashop, jsonld, css, auto (prestashop puis jsonld)

Catalogue (source) -> Discovery : découvre tous les produits Pi d'un revendeur
  shopify_collection : /collections/<x>/products.json (ou tout le catalogue)
  woocommerce        : API publique WooCommerce Store
  html               : page catégorie/recherche -> liens produits -> lecture de chaque page
                       (PrestaShop avec variantes, JSON-LD, microdonnées)
  adafruit           : API publique adafruit.com/api/products
  auto               : essaie shopify, woocommerce puis html

Un adaptateur reçoit (dict, http: callable(url) -> réponse) et ne lève jamais d'exception.
"""
from __future__ import annotations

import html as _html
import json
import re
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional
from urllib.parse import quote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .classify import CatalogueHistorique, Verdict, classify, is_accessory  # noqa: F401

_HISTORIQUE = CatalogueHistorique()


def _cat(cat):
    """Classement utilisé : catalogue en base (scanner, assistant) ou règles historiques (commandes, essais)."""
    return cat or _HISTORIQUE


@dataclass
class Result:
    in_stock: Optional[bool] = None
    qty: Optional[int] = None
    price: Optional[str] = None
    error: Optional[str] = None
    blocked: bool = False
    sku: Optional[str] = None
    name: Optional[str] = None


@dataclass
class Discovery:
    items: list = field(default_factory=list)   # [(listing: dict, Result)]
    error: Optional[str] = None
    blocked: bool = False
    resolved: dict = field(default_factory=dict)  # adaptateur/url retenus par « auto »
    notes: dict = field(default_factory=dict)     # mesures de la lecture (rayon : vignettes vues, sans stock)


def _lien_du_site(lien, origin: str) -> str:
    """Le lien donné par la boutique s'il est en http(s) et sur son propre site, sinon l'accueil de la boutique :
    ce lien part ensuite dans les flux RSS, les alertes et la page (un « javascript: » n'a rien à y faire)."""
    lien = str(lien or "")
    u, o = urlsplit(lien), urlsplit(origin)
    meme_site = (u.hostname or "").removeprefix("www.") == (o.hostname or "").removeprefix("www.")
    return lien if u.scheme in ("http", "https") and meme_site else origin


def _http_error(r) -> Result:
    code = r.status_code
    hdr = getattr(r, "headers", None) or {}
    text = getattr(r, "text", "") or ""
    if str(hdr.get("cf-mitigated", "")).lower() == "challenge" or (
        code in (403, 503) and "just a moment" in text[:4000].lower()
    ):
        return Result(error=f'HTTP {code} défi Cloudflare (essayer fetch = "flaresolverr")', blocked=True)
    if code == 451 and "robots.txt" in text:
        return Result(error="Interdit par robots.txt")
    blocked = code in (403, 429, 503)
    return Result(error=f"HTTP {code}" + (" (bloqué ?)" if blocked else ""), blocked=blocked)


def _money(amount, currency: str = "") -> Optional[str]:
    if amount in (None, ""):
        return None
    return f"{amount} {currency}".strip()


def _sku(s) -> str:
    """Ramène « RP-SC0510-PiZero2W » à la référence officielle « SC0510 » quand elle est présente."""
    s = str(s or "").strip()
    m = re.search(r"SC\d{4}[A-Z]{0,3}(?![A-Za-z])", s.upper())
    return m.group(0) if m else s


def _allowed(src: dict) -> set:
    return {str(p).upper() for p in src.get("products", [])}


# --------------------------------------------------------------------- shopify
def check_shopify(l: dict, http: Callable) -> Result:
    base = l["url"].split("?")[0].split("#")[0].rstrip("/")
    r = http(base + ".js")
    if r.status_code != 200:
        return _http_error(r)
    try:
        d = r.json()
    except ValueError:
        return Result(error="Réponse .js non JSON (ce site n'est peut-être pas Shopify)")
    variants = d.get("variants") or []
    vid = l.get("variant_id")
    if vid:
        variants = [v for v in variants if str(v.get("id")) == str(vid)]
    if not variants:
        return Result(error="Aucune variante trouvée")
    avail = [v for v in variants if v.get("available")]
    best = avail[0] if avail else variants[0]
    cents = best.get("price")
    price = _money(f"{cents / 100:.2f}", l.get("currency", "")) if isinstance(cents, (int, float)) else None
    qty = best.get("inventory_quantity")
    return Result(in_stock=bool(avail), qty=qty if isinstance(qty, int) and qty >= 0 else None, price=price)


def _shopify_items(src: dict, origin: str, p: dict, code: str, cat=None, tout: bool = False) -> list:
    title = " ".join((p.get("title") or "").split())
    url = f"{origin}/products/{p.get('handle', '')}"
    variants = p.get("variants") or []
    items = []
    for v in variants:
        vt = (v.get("title") or "").strip()
        multi = len(variants) > 1 and vt.lower() != "default title"
        if multi and code not in ("x", "?") and _cat(cat).exclu(vt):
            if not tout:
                continue  # variante « kit », « avec boîtier »... d'une fiche carte
            item_code = "x"
        else:
            item_code = code
        listing = {
            "vendor": src["vendor"], "country": src["country"], "product": item_code,
            "sku": _sku(v.get("sku")),
            "description": f"{title} - {vt}" if multi else title,
            "adapter": "shopify_collection",
            "url": f"{url}?variant={v.get('id')}" if multi else url,
        }
        items.append((listing, Result(in_stock=bool(v.get("available")),
                                      price=_money(v.get("price"), src.get("currency", "")))))
    return items


def discover_shopify(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """Catalogue Shopify en JSON. `urls` : plusieurs collections d'une même boutique (au moins une requête
    de plus par collection) ; un produit présent dans deux collections n'est compté qu'une fois."""
    bases = []
    for adresse in (src.get("urls") or [src["url"]]):
        b = adresse.split("?")[0].split("#")[0].rstrip("/")
        bases.append(b if b.endswith("/products.json") else b + "/products.json")
    u = urlsplit(bases[0])
    origin = f"{u.scheme}://{u.netloc}"
    extra = f"&{src['query']}" if src.get("query") else ""
    allowed = _allowed(src)
    out = Discovery()
    vus = set()
    for bi, base in enumerate(bases):
        for page in range(1, int(src.get("max_pages", 10)) + 1):
            r = http(f"{base}?limit=250&page={page}{extra}")
            if r.status_code != 200:
                if bi == 0 and page == 1:
                    e = _http_error(r)
                    return Discovery(error=e.error, blocked=e.blocked)
                break
            try:
                products = r.json().get("products", [])
            except (ValueError, AttributeError):
                if bi == 0 and page == 1:
                    return Discovery(error="Réponse non JSON (pas Shopify, ou page de défi anti-robot)")
                break
            for p in products:
                if p.get("id") is not None:
                    if p["id"] in vus:
                        continue
                    vus.add(p["id"])
                v = _cat(cat).classer(p.get("title", ""))
                if v.code and (not allowed or v.code in allowed):
                    out.items += _shopify_items(src, origin, p, v.code, cat, tout)
                elif tout and not v.code:
                    out.items += _shopify_items(src, origin, p, v.etat, cat, tout)
            if len(products) < 250:
                break
    if not _reconnus(out.items):
        out.error = "Aucun produit Raspberry Pi reconnu dans cette source"
    return out


def _reconnus(items: list) -> list:
    return [it for it in items if it[0]["product"] not in ("x", "?")]


# ----------------------------------------------------------------- woocommerce
def discover_woocommerce(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """API publique WooCommerce Store : /wp-json/wc/store/v1/products?search=..."""
    u = urlsplit(src["url"])
    origin = f"{u.scheme}://{u.netloc}"
    queries = src.get("queries") or ["raspberry pi", "compute module"]
    allowed = _allowed(src)
    out, seen = Discovery(), set()
    for qi, q in enumerate(queries):
        for page in range(1, int(src.get("max_pages", 5)) + 1):
            r = http(f"{origin}/wp-json/wc/store/v1/products?search={quote(q)}&per_page=100&page={page}")
            first = qi == 0 and page == 1
            if r.status_code != 200:
                if first:
                    e = _http_error(r)
                    return Discovery(error=e.error, blocked=e.blocked)
                break
            try:
                products = r.json()
            except ValueError:
                products = None
            if not isinstance(products, list):
                if first:
                    return Discovery(error="Réponse non JSON (pas WooCommerce, ou API Store désactivée)")
                break
            for p in products:
                if p.get("id") in seen:
                    continue
                seen.add(p.get("id"))
                name = " ".join(_html.unescape(p.get("name") or "").split())
                v = _cat(cat).classer(name)
                code = v.code or (v.etat if tout else None)
                if not code or (allowed and v.code and code not in allowed):
                    continue
                prices, price = p.get("prices") or {}, None
                try:
                    minor = int(prices.get("currency_minor_unit", 2))
                    price = _money(f"{int(prices['price']) / 10 ** minor:.{minor}f}", prices.get("currency_code", ""))
                except (KeyError, ValueError, TypeError):
                    pass
                listing = {"vendor": src["vendor"], "country": src["country"], "product": code,
                           "sku": _sku(p.get("sku")), "description": name,
                           "adapter": "woocommerce", "url": _lien_du_site(p.get("permalink"), origin)}
                out.items.append((listing, Result(in_stock=bool(p.get("is_in_stock")), price=price)))
            if len(products) < 100:
                break
    if not _reconnus(out.items):
        out.error = "Aucun produit Raspberry Pi reconnu dans cette source"
    return out


# -------------------------------------------------------------------- adafruit
def discover_adafruit(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    r = http("https://www.adafruit.com/api/products")
    if r.status_code != 200:
        e = _http_error(r)
        return Discovery(error=e.error, blocked=e.blocked)
    try:
        products = r.json()
    except ValueError:
        return Discovery(error="Réponse non JSON")
    allowed, out = _allowed(src), Discovery()
    for p in products if isinstance(products, list) else []:
        name = " ".join(str(p.get("product_name") or "").split())
        v = _cat(cat).classer(name)
        code = v.code or (v.etat if tout else None)
        if not code or (allowed and v.code and code not in allowed):
            continue
        stock = str(p.get("product_stock", "")).strip().lower()
        try:
            qty = int(float(stock))
        except ValueError:
            qty = None
        in_stock = qty > 0 if qty is not None else stock == "in stock"
        pid = p.get("product_id")
        listing = {"vendor": src["vendor"], "country": src["country"], "product": code,
                   "sku": _sku(p.get("product_mpn") or pid), "description": name, "adapter": "adafruit",
                   "url": p.get("product_url") or f"https://www.adafruit.com/product/{pid}"}
        out.items.append((listing, Result(in_stock=in_stock, qty=qty if qty and qty > 0 else None,
                                          price=_money(p.get("product_price"), "USD"))))
    if not _reconnus(out.items):
        out.error = "Aucun produit Raspberry Pi reconnu dans cette source"
    return out


# ------------------------------------------------------------------ prestashop
_PS_IN = {"available", "last_remaining_items"}
_PS_URL = re.compile(r"/(\d+)(?:-\d+)?-[^/]*\.html")
_PS_AVAIL_OUT = re.compile(r"rupture|indisponible|épuisé|out[ -]of[ -]stock|approvisionnement|agotado|esaurito|"
                           r"uitverkocht|ausverkauft|nicht (?:auf lager|verfügbar)|brak", re.I)
_PS_AVAIL_IN = re.compile(r"en stock|disponible|in stock|available|auf lager|verfügbar|op voorraad|"
                          r"disponibile|dostępn", re.I)


def _ps_result(data: dict, l: dict) -> Result:
    qty = data.get("quantity")
    if isinstance(qty, str) and re.fullmatch(r"-?\d+", qty):
        qty = int(qty)
    if isinstance(qty, (int, float)):
        in_stock = qty > 0
    else:
        in_stock = data.get("availability") in _PS_IN
    if data.get("available_for_order") in (False, 0, "0"):
        in_stock = False
    amount = data.get("price_amount")
    price = _money(f"{amount:.2f}" if isinstance(amount, (int, float)) else amount, l.get("currency", "EUR"))
    return Result(in_stock=in_stock, qty=int(qty) if isinstance(qty, (int, float)) and qty > 0 else None,
                  price=price, sku=str(data.get("reference") or "") or None, name=data.get("name") or None)


def _nearest(pattern: str, text: str, pos: int):
    best = None
    for m in re.finditer(pattern, text):
        if best is None or abs(m.start() - pos) < abs(best.start() - pos):
            best = m
    return best


def _parse_ps(soup, text: str, l: dict) -> Optional[Result]:
    """PrestaShop 1.7/8 : JSON du produit dans un attribut, à défaut dans le HTML brut, à défaut le texte."""
    m = _PS_URL.search(urlsplit(l.get("url", "")).path)
    pid = m.group(1) if m else None
    node = soup.select_one("#product-details[data-product]")
    cands = []
    if node is not None:
        cands.append(node["data-product"])
    if pid:
        for tag in soup.find_all(True):
            for v in tag.attrs.values():
                if isinstance(v, str) and '"price_amount"' in v and v.lstrip().startswith("{"):
                    cands.append(v)
    for i, raw in enumerate(cands):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        main = i == 0 and node is not None
        if main or (pid and str(data.get("id_product") or data.get("id")) == pid):
            return _ps_result(data, l)
    if pid:  # JSON encodé dans du script : extraction champ par champ autour du bon id_product
        flat = _html.unescape(text).replace('\\"', '"')
        idm = re.search(rf'"id_product":\s*"?{pid}\b', flat)
        if idm:
            pos = idm.start()
            win = flat[max(0, pos - 500): pos + 12000]
            at = min(pos, 500)
            data = {}
            for key, pat in (("quantity", r'"quantity":\s*"?(-?\d+)'), ("price_amount", r'"price_amount":\s*"?([\d.]+)'),
                             ("availability", r'"availability":\s*"(\w+)"'), ("reference", r'"reference":\s*"([^"]*)"'),
                             ("available_for_order", r'"available_for_order":\s*"?(\w+)')):
                mm = _nearest(pat, win, at)
                if mm:
                    data[key] = mm.group(1)
            if "quantity" in data or "availability" in data:
                if "price_amount" in data:
                    data["price_amount"] = float(data["price_amount"])
                if data.get("available_for_order") in ("false", "0"):
                    data["available_for_order"] = False
                return _ps_result(data, l)
    av = soup.select_one("#product-availability")
    if av is not None and (pid or soup.select_one("body#product")):
        t = " ".join(av.get_text(" ").split())
        if t:
            state = False if _PS_AVAIL_OUT.search(t) else True if _PS_AVAIL_IN.search(t) else None
            if state is not None:
                pn = soup.select_one("[itemprop=price][content], .current-price [content]")
                return Result(in_stock=state, price=_money(pn.get("content"), l.get("currency", "EUR")) if pn else None)
    return None


def _ps_groups(soup) -> dict:
    """Groupes de variantes d'une page PrestaShop : {nom du champ: [(valeur, libellé, sélectionné)]}."""
    groups: dict = {}
    for inp in soup.select('input[name^="group["]'):
        label = inp.get("title") or ""
        if not label:
            sib = inp.find_next_sibling()
            label = sib.get_text(" ", strip=True) if sib else ""
        groups.setdefault(inp["name"], []).append((inp.get("value"), label, inp.has_attr("checked")))
    for sel in soup.select('select[name^="group["]'):
        for o in sel.find_all("option"):
            groups.setdefault(sel["name"], []).append(
                (o.get("value"), o.get("title") or o.get_text(strip=True), o.has_attr("selected")))
    return groups


# ---------------------------------------------------------------------- jsonld
_IN_STOCK = {"instock", "limitedavailability", "onlineonly", "instoreonly"}


def _dicts(o) -> Iterator[dict]:
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _dicts(v)
    elif isinstance(o, list):
        for x in o:
            yield from _dicts(x)


def _is_product(d: dict) -> bool:
    t = d.get("@type")
    ts = t if isinstance(t, list) else [t]
    return any(str(x).endswith("Product") or str(x) == "ProductGroup" for x in ts if x)


def _offers(p: dict) -> list:
    o = p.get("offers")
    items = o if isinstance(o, list) else ([o] if o else [])
    out: list = []
    for x in items:
        if isinstance(x, dict):
            out += _offers(x) if x.get("offers") else [x]
    return out


def _avail(v) -> Optional[str]:
    if isinstance(v, dict):
        v = v.get("@id") or ""
    if not v:
        return None
    return str(v).rsplit("/", 1)[-1].strip().lower()


def _ld_products(soup) -> list:
    products: list = []
    for s in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except ValueError:
            continue
        products += [d for d in _dicts(data) if _is_product(d) and d.get("offers")]
    return products


def _parse_jsonld(soup, l: dict) -> Optional[Result]:
    products = _ld_products(soup)
    if products:
        sku = str(l.get("sku") or "")
        if sku:
            matched = [p for p in products if sku in (str(p.get("sku", "")), str(p.get("mpn", "")))]
            products = matched or products
        p = products[0]
        offers = _offers(p)
        states = [_avail(o.get("availability")) for o in offers]
        known = [s for s in states if s]
        if known:
            in_stock = any(s in _IN_STOCK for s in known)
            pick = next((o for o, s in zip(offers, states) if (s in _IN_STOCK) == in_stock), offers[0])
            price = _money(pick.get("price", pick.get("lowPrice")), pick.get("priceCurrency", ""))
            name = p.get("name") if isinstance(p.get("name"), str) else None
            psku = p.get("sku") or p.get("mpn")
            return Result(in_stock=in_stock, price=price, name=name, sku=str(psku) if psku else None)
    node = soup.find(attrs={"itemprop": "availability"})
    if node is not None:
        val = _avail(node.get("href") or node.get("content") or node.get_text())
        if val:
            pn = soup.find(attrs={"itemprop": "price"})
            price = _money((pn.get("content") or pn.get_text(strip=True)) if pn else None)
            return Result(in_stock=val in _IN_STOCK, price=price)
    return None


def parse_product(text: str, l: dict):
    """Lit une page produit quelconque (PrestaShop, puis données structurées). Renvoie (Result, soup)."""
    soup = BeautifulSoup(text, "lxml")
    res = _parse_ps(soup, text, l) or _parse_jsonld(soup, l)
    return res or Result(error="Aucune donnée de stock lisible sur la page (essayer css)"), soup


def _page(l: dict, http: Callable, parse: Callable) -> Result:
    r = http(l["url"])
    if r.status_code != 200:
        return _http_error(r)
    return parse(r.text)


def check_prestashop(l: dict, http: Callable) -> Result:
    return _page(l, http, lambda t: _parse_ps(BeautifulSoup(t, "lxml"), t, l) or Result(
        error="Pas de données produit PrestaShop lisibles : essayer jsonld ou css"))


def check_jsonld(l: dict, http: Callable) -> Result:
    return _page(l, http, lambda t: _parse_jsonld(BeautifulSoup(t, "lxml"), l) or Result(
        error="Aucune donnée de stock structurée trouvée (essayer prestashop ou css)"))


def check_auto(l: dict, http: Callable) -> Result:
    return _page(l, http, lambda t: parse_product(t, l)[0])


# ------------------------------------------------------------------------- css
DEFAULT_IN = r"en stock|in stock|disponible|ajouter au panier|add to cart"
DEFAULT_OUT = r"rupture|out of stock|épuisé|indisponible|non disponible|sold out|currently unavailable"


def check_css(l: dict, http: Callable) -> Result:
    r = http(l["url"])
    if r.status_code != 200:
        return _http_error(r)
    soup = BeautifulSoup(r.text, "lxml")
    sel = l.get("selector")
    node = soup.select_one(sel) if sel else (soup.body or soup)
    if node is None:
        return Result(error=f"Sélecteur introuvable: {sel}")
    text = " ".join(node.get_text(" ").split())
    if re.search(l.get("out_regex", DEFAULT_OUT), text, re.I):
        in_stock = False
    elif re.search(l.get("in_regex", DEFAULT_IN), text, re.I):
        in_stock = True
    else:
        return Result(error="Statut indéterminé (ajuster selector / in_regex / out_regex)")
    price = None
    if l.get("price_selector"):
        pn = soup.select_one(l["price_selector"])
        price = " ".join(pn.get_text(" ").split()) if pn else None
    return Result(in_stock=in_stock, price=price)


# ------------------------------------------------------------- catalogue HTML
def _host(u: str) -> str:
    return urlsplit(u).netloc.lower().removeprefix("www.")


def _page_title(soup) -> str:
    h1 = soup.find("h1")
    if h1 is not None and h1.get_text(strip=True):
        return " ".join(h1.get_text(" ").split())
    og = soup.find("meta", attrs={"property": "og:title"})
    return " ".join((og.get("content") or "").split()) if og is not None else ""


def discover_html(src: dict, http: Callable, cat=None, tout: bool = False,
                  parse: Optional[Callable] = None, adapter: str = "html") -> Discovery:
    """Suit les liens « Raspberry Pi … » d'une page catégorie puis lit chaque page produit.

    `pages_produits` : pages produit ajoutées à la main (lues à chaque passage).
    `parse(texte, fiche) -> (Result, soup)` : lecture d'une page produit (par défaut PrestaShop puis JSON-LD).
    En mode `tout` (assistant), les liens de kits et d'accessoires sont gardés (produit « x ») sans être lus,
    et les pages lues mais non classées sont gardées (produit « ? »).
    """
    parse = parse or parse_product
    c = _cat(cat)
    allowed = _allowed(src)
    links: dict = {}
    excluded: dict = {}
    urls = src.get("urls") or [src["url"]]
    for ui, base in enumerate(urls):
        for page in range(1, int(src.get("pages", 1)) + 1):
            pu = base if page == 1 else f"{base}{'&' if '?' in base else '?'}page={page}"
            r = http(pu)
            if r.status_code != 200:
                if ui == 0 and page == 1:
                    e = _http_error(r)
                    return Discovery(error=e.error, blocked=e.blocked)
                break
            soup = BeautifulSoup(r.text, "lxml")
            before = len(links)
            for a in soup.find_all("a", href=True):
                img = a.find("img")
                text = a.get_text(" ", strip=True) or a.get("title") or (img.get("alt") if img else "") or ""
                v = c.classer(text)
                url = urljoin(pu, a["href"]).split("#")[0]
                if _host(url) != _host(pu) or url.rstrip("/") in {x.rstrip("/") for x in urls}:
                    continue
                if v.exclu and tout and c.classer(text, sans_exclusion=True).code:
                    excluded.setdefault(url, " ".join(text.split()))
                if not v.code or (allowed and v.code not in allowed):
                    continue
                links.setdefault(url, (v.code, " ".join(text.split())))
            if page > 1 and len(links) == before:
                break
    for extra in src.get("pages_produits") or []:
        links.setdefault(extra, ("?", ""))
    out = Discovery()
    for url, (code, text) in list(links.items())[: int(src.get("max_items", 40))]:
        r = http(url)
        if r.status_code != 200:
            continue
        l = {"url": url, "currency": src.get("currency", "EUR")}
        res, soup = parse(r.text, l)
        if res.error or len(_ld_products(soup)) > 3:   # illisible, ou page de liste
            continue
        name = " ".join((res.name or _page_title(soup) or text).split())
        v = c.classer(name)
        code = v.code or (code if not name and code != "?" else None)
        if not code:
            if not tout and url not in (src.get("pages_produits") or []):
                continue
            code = v.etat
        if allowed and code not in allowed and code not in ("x", "?"):
            continue
        base = {"vendor": src["vendor"], "country": src["country"], "product": code,
                "sku": _sku(res.sku), "description": name, "adapter": adapter, "url": url}
        groups = _ps_groups(soup) if src.get("variants", True) and parse is parse_product else {}
        if len(groups) == 1 and code not in ("x", "?"):
            gname, values = next(iter(groups.items()))
            values = [v for v in values if v[0] and not c.exclu(v[1])]
            if 2 <= len(values) <= 8:
                cur = next((v for v in values if v[2]), None)
                if cur:
                    base["description"] = f"{name} - {cur[1]}"
                for val, label, checked in values:
                    if checked:
                        continue
                    vurl = f"{url}{'&' if '?' in url else '?'}{gname}={val}"
                    vr = http(vurl)
                    if vr.status_code != 200:
                        continue
                    vres, _ = parse(vr.text, l)
                    if not vres.error:
                        out.items.append(({**base, "sku": _sku(vres.sku), "description": f"{name} - {label}",
                                           "url": vurl}, vres))
        out.items.append((base, res))
    if tout:
        for url, text in excluded.items():
            if url not in links:
                out.items.append(({"vendor": src["vendor"], "country": src["country"], "product": "x", "sku": "",
                                   "description": text, "adapter": adapter, "url": url}, Result()))
    if not _reconnus(out.items) and not (tout and out.items):
        out.error = ("Aucun produit Raspberry Pi lisible depuis cette page"
                     if links else "Aucun lien de produit Raspberry Pi trouvé sur cette page")
    return out


def discover_liste(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """Vignettes d'une page de rayon : une requête par page (pipistrelle/rayon.py)."""
    from .rayon import discover_liste as lire_rayon

    return lire_rayon(src, http, cat=cat, tout=tout)


def discover_selecteurs(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """Comme « html », mais chaque page produit est lue avec les sélecteurs CSS validés dans l'assistant."""
    from .selecteurs import parse_selecteurs

    sel = src.get("selecteurs") or {}
    return discover_html(src, http, cat, tout, parse=lambda t, l: parse_selecteurs(t, l, sel), adapter="selecteurs")


# ------------------------------------------------------------------------ auto
def discover_auto(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    u = urlsplit(src["url"])
    origin = f"{u.scheme}://{u.netloc}"
    has_path = bool(u.path.strip("/") or u.query)
    tries = []
    if "/collections/" in u.path:
        tries.append(("shopify_collection", src["url"], {}))
    else:
        tries.append(("shopify_collection", origin + "/collections/vendors", {"query": "q=Raspberry%20Pi"}))
        tries.append(("shopify_collection", origin, {"max_pages": 12}))
        tries.append(("woocommerce", origin, {}))
    if has_path:
        tries.append(("html", src["url"], {}))
        tries.append(("liste", src["url"], {}))      # vignettes du rayon, quand les fiches ne se lisent pas
    last = Discovery(error="Aucune méthode applicable")
    for adapter, url, extra in tries:
        d = DISCOVERERS[adapter]({**src, "adapter": adapter, "url": url, **extra}, http, cat=cat, tout=tout)
        if d.items and not d.error:
            d.resolved = {"adapter": adapter, "url": url, **extra}
            return d
        last = d
        if d.blocked and "Cloudflare" in (d.error or ""):
            break
    return last


ADAPTERS: dict = {"shopify": check_shopify, "prestashop": check_prestashop, "jsonld": check_jsonld,
                  "css": check_css, "auto": check_auto}
DISCOVERERS: dict = {"shopify_collection": discover_shopify, "woocommerce": discover_woocommerce,
                     "html": discover_html, "adafruit": discover_adafruit, "auto": discover_auto,
                     "selecteurs": discover_selecteurs, "liste": discover_liste}


def run(listing: dict, http: Callable) -> Result:
    fn = ADAPTERS.get(listing.get("adapter", "jsonld"))
    if fn is None:
        return Result(error=f"Adaptateur inconnu: {listing.get('adapter')}")
    try:
        return fn(listing, http)
    except requests.RequestException as e:
        return Result(error=_reseau(e))
    except Exception as e:  # un adaptateur ne doit jamais faire tomber le scanner
        return Result(error=f"Erreur interne: {type(e).__name__}: {e}")


def _reseau(e: Exception) -> str:
    detail = str(e) if 0 < len(str(e)) <= 140 and type(e) is requests.ConnectionError else ""
    return f"Réseau: {type(e).__name__}" + (f" ({detail})" if detail else "")


def discover(src: dict, http: Callable, cat=None, tout: bool = False) -> Discovery:
    """Lit un catalogue. `cat` : classement (catalogue en base) ; `tout` : garder aussi kits et produits à classer."""
    fn = DISCOVERERS.get(src.get("adapter", "shopify_collection"))
    if fn is None:
        return Discovery(error=f"Source inconnue: {src.get('adapter')}")
    try:
        return fn(src, http, cat=cat, tout=tout)
    except requests.RequestException as e:
        return Discovery(error=_reseau(e))
    except Exception as e:
        return Discovery(error=f"Erreur interne: {type(e).__name__}: {e}")
