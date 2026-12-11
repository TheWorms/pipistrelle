import json
import sqlite3
import time

import pytest

from pipistrelle import adapters, scanner
from pipistrelle.classify import classify
from pipistrelle.config import load_config, normalize_listing, normalize_source
from pipistrelle.db import DB
from pipistrelle.notify import Notifier
from pipistrelle.scanner import Scanner
from pipistrelle.web import create_app


class Resp:
    def __init__(self, text="", status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}

    def json(self):
        return json.loads(self.text)


def fake(pages):
    return lambda url: pages.get(url, Resp("", 404))


def ld(avail):
    data = {"@context": "https://schema.org", "@type": "Product", "sku": "SC1111",
            "offers": {"@type": "Offer", "price": "60.00", "priceCurrency": "EUR",
                       "availability": f"https://schema.org/{avail}"}}
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script></html>'


# ------------------------------------------------------------ classification
@pytest.mark.parametrize("title,code", [
    ("Raspberry Pi 5", "PI5"), ("Raspberry Pi 5 - Version 8Gb", "PI5"), ("Raspberry Pi 5 (16 GB RAM)", "PI5"),
    ("Raspberry Pi 4 Model B", "PI4"), ("Raspberry Pi 4B 1GB/2GB/3GB/4GB", "PI4"),
    ("Raspberry Pi 4 Computer Model B 3GB RAM", "PI4"),
    ("Raspberry Pi 3B+", "PI3"), ("Raspberry Pi 3 A+", "PI3"), ("Raspberry Pi 2 Model B V1.1", "PI2"),
    ("Raspberry Pi Zero 2 W", "PIZERO2"), ("Raspberry Pi Zero 2 WH (with header)", "PIZERO2"),
    ("Raspberry Pi Zero W & WH", "PIZERO"), ("Raspberry Pi Zero v1.3 (NO Wireless)", "PIZERO"),
    ("Raspberry Pi CM4 (Compute Module 4)", "CM4"), ("Raspberry Pi Compute Module 5", "CM5"),
    ("CM5016000, 16GB RAM, Lite, no WiFi", "CM5"), ("Raspberry Pi Compute Module 3", "CM3"),
    ("Raspberry Pi Pico 2 W", "PICO"), ("Raspberry Pi Pico – RP2040 & RP2350 Mikrocontroller Boards", "PICO"),
    ("Raspberry Pi 500+", "PI500"), ("Raspberry Pi 500 (US)", "PI500"), ("Raspberry Pi 400", "PI400"),
    # à exclure : kits, accessoires, produits tiers
    ("Raspberry Pi 5 Starter Kit", None), ("Active Cooler for Raspberry Pi 5", None),
    ("Raspberry Pi 45 W USB-C Power Supply", None), ("Raspberry Pi AI HAT+ (26 TOPS)", None),
    ("Raspberry Pi CM5 (Compute Module 5) IO Board", None), ("Raspberry Pi AI Camera", None),
    ("Pimoroni Pico Plus 2 W", None), ("NVMe Base for Raspberry Pi 5", None),
    ("RP2040-Zero, a Pico-like MCU Board Based on Raspberry Pi MCU RP2040", None),
    ("Joy-Pi Advanced Development Platform (incl. Raspberry Pi 4, 8 GB)", None),
    ("Einsteigerset für Compute Module 4", None), ("Raspberry Pi Compute Module 1", None),
    ("Boîtier officiel Raspberry Pi 5", None), ("Raspberry Pi Debug Probe", None), ("", None),
    ("Melopero CM5 Touch Connect", None), ("Get Started with MicroPython on Raspberry Pi Pico", None),
    ("Raspberry Pi 400 Desktop Computer Unit Only (Italian)", "PI400"),
    ("Raspberry Pi® 5 B 8 GB 4 x 2.4 GHz Raspberry Pi®", "PI5"), ("Carte Raspberry Pi 5 - 4 GB", "PI5"),
    ("Raspberry Pi 4 4GB", "PI4"), ("Raspberry Pi Modele 3 A+", "PI3"),
])
def test_classify(title, code):
    assert classify(title) == code


# ------------------------------------------------------------------ adapters
def test_shopify_in_and_out():
    body = {"variants": [{"id": 1, "available": False, "price": 6000},
                         {"id": 2, "available": True, "price": 6500, "inventory_quantity": 3}]}
    http = fake({"https://s.example/products/pi5.js": Resp(json.dumps(body))})
    r = adapters.run({"url": "https://s.example/products/pi5?variant=1", "adapter": "shopify", "currency": "EUR"}, http)
    assert r.in_stock is True and r.qty == 3 and r.price == "65.00 EUR"
    r = adapters.run({"url": "https://s.example/products/pi5", "adapter": "shopify", "variant_id": 1}, http)
    assert r.in_stock is False and r.price == "60.00"


def test_prestashop_data_product():
    def page(data):
        attr = json.dumps(data).replace('"', "&quot;")
        return Resp(f'<div id="product-details" data-product="{attr}"></div>')

    l = {"url": "u", "adapter": "prestashop"}
    r = adapters.run(l, fake({"u": page({"quantity": 402, "price_amount": 59.4, "availability": "available"})}))
    assert r.in_stock is True and r.qty == 402 and r.price == "59.40 EUR"
    r = adapters.run(l, fake({"u": page({"quantity": 0, "price_amount": 105, "availability": "unavailable"})}))
    assert r.in_stock is False and r.price == "105.00 EUR"
    r = adapters.run(l, fake({"u": page({"availability": "last_remaining_items", "reference": "SC1112"})}))
    assert r.in_stock is True and r.sku == "SC1112"
    r = adapters.run(l, fake({"u": page({"quantity": 5, "available_for_order": False})}))
    assert r.in_stock is False
    assert adapters.run(l, fake({"u": Resp("<html></html>")})).error


def test_jsonld_states():
    for avail, expected in [("InStock", True), ("OutOfStock", False), ("PreOrder", False), ("SoldOut", False)]:
        r = adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp(ld(avail))}))
        assert r.in_stock is expected, avail
        assert r.price == "60.00 EUR"


def test_jsonld_graph_sku_aggregate_microdata():
    graph = {"@graph": [
        {"@type": "Product", "sku": "OTHER", "offers": {"availability": "InStock"}},
        {"@type": "Product", "sku": "SC1111", "offers": [{"availability": "OutOfStock", "price": "5"}]},
    ]}
    html = f'<script type="application/ld+json">{json.dumps(graph)}</script>'
    assert adapters.run({"url": "u", "adapter": "jsonld", "sku": "SC1111"}, fake({"u": Resp(html)})).in_stock is False
    agg = {"@type": "Product", "offers": {"@type": "AggregateOffer", "offers": [
        {"availability": "OutOfStock"}, {"availability": "http://schema.org/InStock", "price": "9"}]}}
    html = f'<script type="application/ld+json">{json.dumps(agg)}</script>'
    assert adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp(html)})).in_stock is True
    micro = '<link itemprop="availability" href="https://schema.org/InStock"><meta itemprop="price" content="12.5">'
    r = adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp(micro)}))
    assert r.in_stock is True and r.price == "12.5"
    assert adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp("<html></html>")})).error


def test_css_out_checked_before_in():
    l = {"url": "u", "adapter": "css", "selector": "#s", "price_selector": ".p"}
    r = adapters.run(l, fake({"u": Resp('<div id="s">Produit indisponible</div><span class="p">45,00 €</span>')}))
    assert r.in_stock is False and r.price == "45,00 €"
    assert adapters.run(l, fake({"u": Resp('<div id="s">En stock</div>')})).in_stock is True
    assert adapters.run(l, fake({"u": Resp('<div id="s">???</div>')})).error


def test_blocked_cloudflare_and_errors():
    r = adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp("", 429)}))
    assert r.blocked and "429" in r.error
    r = adapters.run({"url": "u", "adapter": "jsonld"}, fake({"u": Resp("", 403, {"cf-mitigated": "challenge"})}))
    assert r.blocked and "Cloudflare" in r.error and "flaresolverr" in r.error
    assert adapters.run({"url": "u", "adapter": "nope"}, fake({})).error

    def boom(url):
        raise ValueError("x")

    assert "Erreur interne" in adapters.run({"url": "u", "adapter": "jsonld"}, boom).error
    assert "Erreur interne" in adapters.discover({"url": "https://x/c", "vendor": "v", "country": "FR"}, boom).error


# ------------------------------------------------------------------ catalogues
def shopify_catalog(pi5_8gb=False):
    return {"products": [
        {"title": "Raspberry Pi 5", "handle": "raspberry-pi-5", "variants": [
            {"id": 11, "title": "4GB", "sku": "SC1111", "price": "55.00", "available": True},
            {"id": 12, "title": "8GB", "sku": "SC1112", "price": "76.00", "available": pi5_8gb},
            {"id": 13, "title": "8GB Starter Kit", "sku": "K", "price": "120.00", "available": True}]},
        {"title": "Raspberry Pi Zero 2 W", "handle": "zero-2", "variants": [
            {"id": 21, "title": "Default Title", "sku": "SC0510", "price": "14.40", "available": False}]},
        {"title": "Raspberry Pi 5 Starter Kit", "handle": "kit", "variants": [
            {"id": 31, "title": "Default Title", "price": "99", "available": True}]},
        {"title": "Active Cooler for Raspberry Pi 5", "handle": "cooler", "variants": [
            {"id": 41, "title": "Default Title", "price": "5", "available": True}]},
    ]}


SRC_URL = "https://shop.example/collections/boards"
SRC_JSON = SRC_URL + "/products.json?limit=250&page=1"


def test_discover_shopify_filters_and_variants():
    src = {"vendor": "Shop", "country": "UK", "url": SRC_URL, "currency": "GBP"}
    d = adapters.discover(src, fake({SRC_JSON: Resp(json.dumps(shopify_catalog()))}))
    got = {l["description"]: (l["product"], r.in_stock, r.price, l["url"]) for l, r in d.items}
    assert got == {
        "Raspberry Pi 5 - 4GB": ("PI5", True, "55.00 GBP", "https://shop.example/products/raspberry-pi-5?variant=11"),
        "Raspberry Pi 5 - 8GB": ("PI5", False, "76.00 GBP", "https://shop.example/products/raspberry-pi-5?variant=12"),
        "Raspberry Pi Zero 2 W": ("PIZERO2", False, "14.40 GBP", "https://shop.example/products/zero-2"),
    }
    d = adapters.discover({**src, "products": ["pizero2"]}, fake({SRC_JSON: Resp(json.dumps(shopify_catalog()))}))
    assert [l["product"] for l, _ in d.items] == ["PIZERO2"]
    d = adapters.discover(src, fake({SRC_JSON: Resp("", 403, {"cf-mitigated": "challenge"})}))
    assert d.blocked and "Cloudflare" in d.error
    assert adapters.discover(src, fake({SRC_JSON: Resp("<html>défi</html>")})).error


def test_discover_shopify_pagination():
    many = {"products": [{"title": f"Raspberry Pi 4 Model B rev{i}", "handle": f"p{i}",
                          "variants": [{"id": i, "title": "Default Title", "price": "1", "available": True}]}
                         for i in range(250)]}
    pages = {SRC_JSON: Resp(json.dumps(many)),
             SRC_URL + "/products.json?limit=250&page=2": Resp(json.dumps(shopify_catalog()))}
    d = adapters.discover({"vendor": "S", "country": "UK", "url": SRC_URL}, fake(pages))
    assert len(d.items) == 253


def test_discover_woocommerce():
    def prod(i, name, stock, price="5795"):
        return {"id": i, "name": name, "permalink": f"https://woo.example/p/{i}/", "sku": f"S{i}", "type": "simple",
                "is_in_stock": stock, "prices": {"price": price, "currency_code": "EUR", "currency_minor_unit": 2}}

    base = "https://woo.example/wp-json/wc/store/v1/products?search={}&per_page=100&page=1"
    pages = {
        base.format("raspberry%20pi"): Resp(json.dumps([
            prod(1, "Raspberry Pi 5 2GB RAM", True), prod(2, "Raspberry Pi AI Camera", True),
            prod(3, "Raspberry Pi Zero 2 W &#8211; board", False, "1832")])),
        base.format("compute%20module"): Resp(json.dumps([
            prod(1, "Raspberry Pi 5 2GB RAM", True), prod(4, "CM5016000, 16GB RAM, Lite, no WiFi", False, "37562")])),
    }
    d = adapters.discover({"vendor": "Woo", "country": "IT", "adapter": "woocommerce",
                           "url": "https://woo.example/"}, fake(pages))
    got = {l["product"]: (l["description"], r.in_stock, r.price) for l, r in d.items}
    assert got == {"PI5": ("Raspberry Pi 5 2GB RAM", True, "57.95 EUR"),
                   "PIZERO2": ("Raspberry Pi Zero 2 W – board", False, "18.32 EUR"),
                   "CM5": ("CM5016000, 16GB RAM, Lite, no WiFi", False, "375.62 EUR")}


# ---------------------------------------------------------------- flaresolverr
def test_flaresolverr_wrapper(monkeypatch):
    cfg = load_config(None)
    get = scanner.make_flaresolverr(cfg)
    assert get("https://x").status_code == 503          # non configuré
    cfg["scan"]["flaresolverr_url"] = "http://fs:8191/v1"
    calls = []

    class R:
        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    def post(url, json=None, timeout=None):
        calls.append((url, json))
        return R({"status": "ok", "solution": {"status": 200,
                 "response": '<html><body><pre>{"products": [1, 2]}</pre></body></html>'}})

    monkeypatch.setattr(scanner.requests, "post", post)
    r = get("https://shop/products.json")
    assert r.status_code == 200 and r.json() == {"products": [1, 2]}
    assert calls[0][0] == "http://fs:8191/v1" and calls[0][1]["cmd"] == "request.get"
    monkeypatch.setattr(scanner.requests, "post", lambda *a, **k: R({"status": "error", "message": "timeout"}))
    assert get("https://shop/x").status_code == 503


# --------------------------------------------------------------- flux complet
@pytest.fixture
def env(tmp_path):
    cfg = load_config(None)
    cfg["scan"].update(host_delay=0, interval=60, jitter=0)
    cfg["server"]["db"] = str(tmp_path / "t.db")
    cfg["listing"] = [
        normalize_listing({"vendor": "Kubii", "country": "fr", "product": "pi5", "sku": "SC1111",
                           "description": "RPi 5 4GB", "url": "https://k/p5"}),
        normalize_listing({"vendor": "PiHut", "country": "UK", "product": "PI4",
                           "description": "RPi 4 8GB", "url": "https://h/p4"}),
    ]
    db = DB(cfg["server"]["db"])
    db.sync_listings(cfg["listing"])
    return cfg, db


def recording(cfg, monkeypatch):
    sent = []
    n = Notifier(cfg)
    monkeypatch.setattr(n, "notify", lambda l, e: sent.append((l["vendor"], l["description"], e["type"], e["initial"])))
    return n, sent


def test_transitions_notifications_feed_api(env, monkeypatch):
    cfg, db = env
    pages = {"https://k/p5": Resp(ld("OutOfStock")), "https://h/p4": Resp(ld("OutOfStock"))}
    notifier, sent = recording(cfg, monkeypatch)
    sc = Scanner(cfg, db, notifier, http=lambda u: pages[u])

    sc.scan_once()                       # 1er passage : rupture partout, aucun évènement
    assert sent == [] and all(l["in_stock"] == 0 for l in db.listings())

    pages["https://k/p5"] = Resp(ld("InStock"))
    sc.scan_once()                       # retour en stock chez Kubii
    assert sent == [("Kubii", "RPi 5 4GB", "in_stock", False)]
    k = next(l for l in db.listings() if l["vendor"] == "Kubii")
    assert k["in_stock"] == 1 and k["last_stock"] and k["price"] == "60.00 EUR"

    sc.scan_once()                       # pas de changement -> pas de nouvelle notif
    assert len(sent) == 1
    pages["https://k/p5"] = Resp(ld("OutOfStock"))
    sc.scan_once()
    assert sent[-1][2] == "out_of_stock"

    app = create_app(cfg, db).test_client()
    assert [x["vendor"] for x in app.get("/api/listings?country=fr").get_json()] == ["Kubii"]
    xml = app.get("/feed/").get_data(as_text=True)
    assert "Stock Alert (FR): RPi 5 4GB is In Stock at Kubii" in xml and xml.count("<item>") == 1
    assert app.get("/feed.xml?vendor=PiHut").get_data(as_text=True).count("<item>") == 0
    assert app.get("/").status_code == 200 and app.get("/health").get_json()["listings"] == 2


def test_source_end_to_end(env, monkeypatch):
    cfg, db = env
    src = normalize_source({"vendor": "Shop", "country": "uk", "url": SRC_URL, "currency": "GBP"})
    db.sync_sources([src])
    pages = {SRC_JSON: Resp(json.dumps(shopify_catalog())),
             "https://k/p5": Resp(ld("OutOfStock")), "https://h/p4": Resp(ld("OutOfStock"))}
    notifier, sent = recording(cfg, monkeypatch)
    sc = Scanner(cfg, db, notifier, http=lambda u: pages[u])

    sc.scan_once()                       # 1er passage : 3 fiches créées, état initial (pas d'alerte réelle)
    shop = [l for l in db.listings() if l["vendor"] == "Shop"]
    assert len(shop) == 3 and len(db.listings()) == 5
    assert sent == [("Shop", "Raspberry Pi 5 - 4GB", "in_stock", True)]
    assert db.due(int(time.time()) + 10 ** 6) and all(d["vendor"] != "Shop" for d in db.due(int(time.time()) + 10 ** 6))

    pages[SRC_JSON] = Resp(json.dumps(shopify_catalog(pi5_8gb=True)))
    sc.scan_once()                       # la 8GB revient en stock -> vraie alerte
    assert sent[-1] == ("Shop", "Raspberry Pi 5 - 8GB", "in_stock", False)

    cat = shopify_catalog(pi5_8gb=True)  # un nouveau produit apparaît, déjà en stock -> vraie alerte aussi
    cat["products"].append({"title": "Raspberry Pi 500+", "handle": "pi500p", "variants": [
        {"id": 51, "title": "Default Title", "price": "180.00", "available": True}]})
    pages[SRC_JSON] = Resp(json.dumps(cat))
    sc.scan_once()
    assert sent[-1] == ("Shop", "Raspberry Pi 500+", "in_stock", False)

    pages[SRC_JSON] = Resp("", 403, {"cf-mitigated": "challenge"})
    sc.scan_once()                       # source bloquée : erreur visible, fiches conservées
    s = db.sources()[0]
    assert "Cloudflare" in s["last_error"] and s["fail_count"] == 1 and s["found"] == 4
    assert len([l for l in db.listings() if l["vendor"] == "Shop"]) == 4

    api = create_app(cfg, db).test_client().get("/api/sources").get_json()
    assert api[0]["vendor"] == "Shop" and "Cloudflare" in api[0]["last_error"]

    db.sync_sources([])                  # source retirée de la config -> ses fiches partent, pas les autres
    db.sync_listings(cfg["listing"])
    assert sorted(l["vendor"] for l in db.listings()) == ["Kubii", "PiHut"]


def test_first_pass_in_stock_not_notified_by_default(env):
    cfg, db = env
    n = Notifier(cfg)
    l = db.listings()[0]
    ev = {"type": "in_stock", "initial": True}
    assert not n.wanted(l, ev)
    cfg["notify"]["notify_initial"] = True
    assert n.wanted(l, ev)
    cfg["notify"]["countries"] = ["DE"]
    assert not n.wanted(l, ev)


def test_errors_keep_state_and_back_off(env):
    cfg, db = env
    pages = {"https://k/p5": Resp(ld("InStock")), "https://h/p4": Resp(ld("InStock"))}
    sc = Scanner(cfg, db, Notifier(cfg), http=lambda u: pages[u])
    sc.scan_once()
    pages["https://k/p5"] = Resp("", 403)
    for l in db.own_listings():
        sc.check_one(l)
    k = next(l for l in db.own_listings() if l["vendor"] == "Kubii")
    assert k["in_stock"] == 1 and "403" in k["last_error"] and k["fail_count"] == 1
    assert time.time() + 50 < k["next_check"] <= time.time() + 60 + 30     # premier échec : un intervalle (10 min au plus)
    for l in db.own_listings():
        sc.check_one(l)
    k = next(l for l in db.own_listings() if l["vendor"] == "Kubii")
    assert k["fail_count"] == 2 and k["next_check"] > time.time() + 100       # puis attente exponentielle (60 s x 2)


def test_sync_removes_dropped_listings_and_handles_empty(env):
    cfg, db = env
    db.sync_listings(cfg["listing"][:1])
    assert db.count() == 1
    db.sync_listings([])
    assert db.count() == 0


def test_migration_from_v1_database(tmp_path):
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE listings (id TEXT PRIMARY KEY, vendor TEXT NOT NULL, country TEXT NOT NULL,
          product TEXT NOT NULL, sku TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
          url TEXT NOT NULL, adapter TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}', in_stock INTEGER,
          qty INTEGER, price TEXT, last_checked INTEGER, last_change INTEGER, last_stock INTEGER,
          last_error TEXT, fail_count INTEGER NOT NULL DEFAULT 0, next_check INTEGER NOT NULL DEFAULT 0);
        INSERT INTO listings(id,vendor,country,product,url,adapter) VALUES('x','Kubii','FR','PI5','https://k','jsonld');
    """)
    c.commit()
    c.close()
    db = DB(path)
    assert db.own_listings()[0]["vendor"] == "Kubii" and db.sources() == []


def test_config_validation_and_shipped_configs():
    with pytest.raises(ValueError):
        normalize_listing({"vendor": "x"})
    with pytest.raises(ValueError):
        normalize_source({"vendor": "x", "country": "FR"})
    for name in ("config.toml", "config.example.toml"):
        cfg = load_config(name)
        assert cfg["source"], name
        assert all(s["adapter"] in adapters.DISCOVERERS for s in cfg["source"])
        assert all(l["adapter"] in adapters.ADAPTERS for l in cfg["listing"])


# ------------------------------------------------- v3 : HTML, auto, probe, SKU
def ps_page(pid, name, qty, price, ref, groups="", wrap="attr"):
    data = {"id_product": pid, "name": name, "quantity": qty, "price_amount": price, "reference": ref,
            "availability": "available" if qty else "unavailable"}
    enc = json.dumps(data).replace('"', "&quot;")
    body = (f'<div class="js-x" data-json="{enc}"></div>' if wrap == "attr"
            else f"<script>var p = '{enc}';</script>")
    return Resp(f'<html><body id="product"><h1>{name}</h1>{groups}{body}</body></html>')


def test_sku_normalisation():
    assert adapters._sku("RP-SC0510-PiZero2W") == "SC0510" and adapters._sku("SC0510WH") == "SC0510WH"
    assert adapters._sku("20589") == "20589" and adapters._sku(None) == ""


def test_prestashop_json_elsewhere_and_text_fallback():
    url = "https://k.example/fr/cartes/4106-1832-raspberry-pi-5-327.html"
    l = {"url": url, "adapter": "prestashop"}
    for wrap in ("attr", "script"):
        r = adapters.run(l, fake({url: ps_page(4106, "Raspberry Pi 5", 402, 59.4, "SC1110", wrap=wrap)}))
        assert r.in_stock is True and r.qty == 402 and r.price == "59.40 EUR" and r.sku == "SC1110", wrap
    other = ps_page(9999, "Kit", 5, 10, "K")          # JSON d'un autre produit : ignoré
    assert adapters.run(l, fake({url: other})).error
    txt = '<body id="product"><span id="product-availability"> Rupture de stock </span></body>'
    assert adapters.run(l, fake({url: Resp(txt)})).in_stock is False
    txt = '<body id="product"><span id="product-availability">Disponible</span><span itemprop="price" content="18"></span></body>'
    r = adapters.run(l, fake({url: Resp(txt)}))
    assert r.in_stock is True and r.price == "18 EUR"
    assert adapters.run({**l, "adapter": "auto"}, fake({url: Resp(ld("InStock"))})).in_stock is True


CAT = "https://k.example/fr/197-cartes"
P5 = "https://k.example/fr/cartes/4106-1831-raspberry-pi-5-327.html"
PZ = "https://k.example/fr/cartes/3455-raspberry-pi-zero-2-w-505.html"
KIT = "https://k.example/fr/kits/4122-kit-starter-raspberry-pi-5-327.html"
NAV = "https://k.example/fr/233-raspberry-pi-5"
GROUPS = ('<input type="radio" name="group[5]" value="26" title="4 GB" checked>'
          '<input type="radio" name="group[5]" value="27" title="8 GB">'
          '<input type="radio" name="group[5]" value="28" title="8 GB + Kit">')


def html_shop():
    cat = (f'<a href="{NAV}">Raspberry Pi 5</a><a href="{P5}#/ram-4_gb"><img alt="x"></a>'
           f'<h3><a href="{P5}#/ram-4_gb">Raspberry Pi 5</a></h3><a href="/fr/cartes/3455-raspberry-pi-zero-2-w-505.html">'
           f'Raspberry Pi Zero 2 W</a><a href="{KIT}">Kit Starter Raspberry Pi 5</a>'
           '<a href="https://other.example/x">Raspberry Pi 4</a>')
    return {CAT: Resp(cat), NAV: Resp("<html><h1>Raspberry Pi 5</h1></html>"),
            P5: ps_page(4106, "Raspberry Pi 5", 12, 60.0, "SC1111", GROUPS),
            P5 + "?group[5]=27": ps_page(4106, "Raspberry Pi 5", 0, 85.0, "SC1112", GROUPS),
            PZ: Resp(ld("InStock").replace("</html>", "<h1>Raspberry Pi Zero 2 W</h1></html>"))}


def test_discover_html_with_variants():
    src = {"vendor": "K", "country": "FR", "adapter": "html", "url": CAT}
    d = adapters.discover(src, fake(html_shop()))
    got = {l["description"]: (l["product"], l["sku"], r.in_stock, r.price, l["url"]) for l, r in d.items}
    assert got == {
        "Raspberry Pi 5 - 4 GB": ("PI5", "SC1111", True, "60.00 EUR", P5),
        "Raspberry Pi 5 - 8 GB": ("PI5", "SC1112", False, "85.00 EUR", P5 + "?group[5]=27"),
        "Raspberry Pi Zero 2 W": ("PIZERO2", "SC1111", True, "60.00 EUR", PZ),
    }
    assert adapters.discover(src, fake({CAT: Resp("<a href='/x'>Contact</a>")})).error
    assert adapters.discover(src, fake({CAT: Resp("", 403)})).blocked


def test_discover_auto_resolves_and_stops_on_cloudflare():
    site = {"vendor": "S", "country": "UK", "adapter": "auto", "url": "https://shop.example/"}
    whole = "https://shop.example/products.json?limit=250&page=1"
    d = adapters.discover(site, fake({whole: Resp(json.dumps(shopify_catalog()))}))
    assert len(d.items) == 3 and d.resolved["adapter"] == "shopify_collection" and d.resolved["max_pages"] == 12
    d = adapters.discover({**site, "url": CAT, "vendor": "K"}, fake(html_shop()))
    assert len(d.items) == 3 and d.resolved == {"adapter": "html", "url": CAT}
    calls = []

    def cf(url):
        calls.append(url)
        return Resp("", 403, {"cf-mitigated": "challenge"})

    assert "Cloudflare" in adapters.discover(site, cf).error and len(calls) == 1


def test_discover_adafruit():
    api = [{"product_id": 5812, "product_name": "Raspberry Pi 5 - 4GB RAM", "product_stock": "2",
            "product_price": "60.00", "product_url": "https://www.adafruit.com/product/5812"},
           {"product_id": 1, "product_name": "Raspberry Pi Zero 2 W", "product_stock": "0", "product_price": "15.00"},
           {"product_id": 2, "product_name": "Case for Raspberry Pi 5", "product_stock": "in stock"}]
    d = adapters.discover({"vendor": "Adafruit", "country": "US", "adapter": "adafruit", "url": "x"},
                          fake({"https://www.adafruit.com/api/products": Resp(json.dumps(api))}))
    got = {l["product"]: (r.in_stock, r.qty, r.price) for l, r in d.items}
    assert got == {"PI5": (True, 2, "60.00 USD"), "PIZERO2": (False, None, "15.00 USD")}


def test_probe_writes_sources_and_config_merges(tmp_path, monkeypatch, capsys):
    from pipistrelle import __main__ as cli
    cand = tmp_path / "cand.toml"
    cand.write_text('[[source]]\nvendor = "Shop"\ncountry = "uk"\nadapter = "auto"\nurl = "https://shop.example/"\n'
                    'currency = "GBP"\n[[source]]\nvendor = "Dead"\ncountry = "DE"\nadapter = "auto"\n'
                    'url = "https://dead.example/"\n')
    conf = tmp_path / "config.toml"
    conf.write_text('[[source]]\nvendor = "Mine"\ncountry = "FR"\nurl = "https://mine.example/collections/x"\n')
    pages = {"https://shop.example/products.json?limit=250&page=1": Resp(json.dumps(shopify_catalog()))}
    monkeypatch.setattr(cli, "_http", lambda args, cfg: fake(pages))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)

    class A:
        config, candidates, only, fetch = str(conf), str(cand), "", ""

    cli.cmd_probe(A)
    out = capsys.readouterr().out
    assert "OK     3 fiches, 1 en stock" in out and "ÉCHEC" in out
    cfg = load_config(str(conf))
    assert [(s["vendor"], s["adapter"]) for s in cfg["source"]] == [("Mine", "shopify_collection"),
                                                                    ("Shop", "shopify_collection")]
    assert cfg["source"][1]["max_pages"] == 12 and cfg["source"][1]["currency"] == "GBP"
    cli.cmd_probe(A)                      # relance : pas de doublon
    assert len(load_config(str(conf))["source"]) == 2


def test_candidates_file_is_valid():
    import os
    import tomllib
    with open(os.path.join(os.path.dirname(adapters.__file__), "candidates.toml"), "rb") as f:
        cands = [normalize_source(s, i) for i, s in enumerate(tomllib.load(f)["source"])]
    assert len(cands) >= 28 and all(c["adapter"] in adapters.DISCOVERERS for c in cands)
    assert len({(c["vendor"].lower(), c["country"]) for c in cands}) == len(cands)


def test_listing_shows_source_error_and_page_renders(env):
    cfg, db = env
    db.sync_sources([normalize_source({"vendor": "Shop", "country": "UK", "url": SRC_URL})])
    pages = {SRC_JSON: Resp(json.dumps(shopify_catalog())), "https://k/p5": Resp(ld("InStock")),
             "https://h/p4": Resp(ld("InStock"))}
    sc = Scanner(cfg, db, Notifier(cfg), http=lambda u: pages[u])
    sc.scan_once()
    assert all(l["last_error"] is None and l["last_checked"] for l in db.listings())
    pages[SRC_JSON] = Resp("", 429)
    sc.scan_once()
    shop = [l for l in db.listings() if l["vendor"] == "Shop"]
    assert shop and all("429" in l["last_error"] for l in shop)
    html = create_app(cfg, db).test_client().get("/").get_data(as_text=True)
    for label in ("Revendeurs", "Pays", "Modèles", "Mise à jour", "Dernier stock", "Son d'alerte", "Actualisation automatique"):
        assert label in html


def test_default_currency_by_country():
    assert normalize_source({"vendor": "x", "country": "fr", "url": "u"})["currency"] == "EUR"
    assert normalize_source({"vendor": "x", "country": "UK", "url": "u", "currency": "USD"})["currency"] == "USD"
    assert normalize_listing({"vendor": "x", "country": "se", "product": "pi5", "url": "u"})["currency"] == "SEK"
