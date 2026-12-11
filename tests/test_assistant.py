"""Étape 3 : assistant d'ajout réel (diagnostic, lecture, fiches, enregistrement) sur des sites simulés."""
import json

import pytest

from aide import R, Net, reseau, sans_pause
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.scanner import Scanner
from pipistrelle.wizard import Assistant

SHOP = "https://shop.example/collections/raspberry-pi"
SHOP_JSON = SHOP + "/products.json?limit=250&page=1"


def shopify_catalog():
    def prod(title, handle, variants):
        return {"title": title, "handle": handle, "variants": [
            {"id": i, "title": t, "sku": s, "price": p, "available": a} for i, t, s, p, a in variants]}
    return {"products": [
        prod("Raspberry Pi 5", "raspberry-pi-5", [(11, "4GB", "SC1111", "55.00", True),
                                                  (12, "8GB", "SC1112", "76.00", True)]),
        prod("Raspberry Pi 4 Model B", "pi4", [(21, "Default Title", "SC0194", "80.00", True)]),
        prod("Raspberry Pi Zero 2 W", "zero-2", [(31, "Default Title", "SC0510", "14.40", False)]),
        prod("Raspberry Pi 5 Starter Kit", "kit", [(41, "Default Title", "K1", "99.70", True)]),
        prod("Active Cooler for Raspberry Pi 5", "cooler", [(51, "Default Title", "C1", "4.80", True)]),
        prod("Carte mystère 3000", "mystere", [(61, "Default Title", "M1", "9.00", True)]),
    ]}


@pytest.fixture
def env(tmp_path):
    db = DB(str(tmp_path / "a.db"))
    sans_pause(db)
    net = Net()
    return db, net, Assistant(db, reseau(db, net))


def shopify_site(net):
    net.site("https://shop.example/robots.txt", R(200, "User-agent: *\nDisallow: /checkout\n"))
    net.site(SHOP, R(200, '<html><script src="https://cdn.shopify.com/s/x.js"></script><script>'
                          'Shopify.currency = {"active":"GBP","rate":"1.0"};</script>Boutique</html>'))
    net.site(SHOP_JSON, R(200, json.dumps(shopify_catalog())))


def test_shopify_diagnostic_reading_products_and_save(env):
    db, net, a = env
    shopify_site(net)
    tid = a.lancer(SHOP, synchrone=True)
    st = a.etat(tid)
    assert st["statut"] == "fini" and not st["verdict"]["echec"]
    checks = {c["cle"]: (c["etat"], c["detail"]) for c in st["checks"]}
    assert checks["acces"][0] == "ok" and checks["robots"][0] == "ok" and checks["protection"][0] == "ok"
    assert checks["plateforme"] == ("ok", "Shopify : la collection entière en 1 requête")
    assert checks["cartes"] == ("ok", "4 fiches sur 3 modèles, 2 kits et accessoires écartés, 1 à classer")
    assert checks["prix"] == ("ok", "Prix en GBP") and checks["stabilite"] == ("ok", "3 lectures identiques")
    v = st["verdict"]
    assert v["score"] == 100 and v["titre"] == "Lisible" and v["methode"] == "Catalogue Shopify" and v["acces"] == "direct"
    assert v["pays"] == "UK" and v["devise"] == "GBP"                     # pays déduit de la devise
    # robots, page, catalogue, 2 relectures : 5 requêtes en tout, pas plus
    assert len(net.requetes("shop.example")) == 5 == st["requetes"]
    lec = st["lecture"]
    assert lec["complet"] and len(lec["echantillons"]) == 3
    champs = {c["champ"]: c for c in lec["champs"]}
    assert champs["prix"]["source"] == "variants[].price" and champs["prix"]["valeurs"][0].endswith("£")
    assert champs["variantes"]["valeurs"][0] == "4GB, 8GB"
    prods = {p["titre"]: p for p in st["produits"]}
    assert prods["Raspberry Pi 5 Starter Kit"]["modele"] == "x" and not prods["Raspberry Pi 5 Starter Kit"]["suivre"]
    assert prods["Carte mystère 3000"]["modele"] == "?"
    assert prods["Raspberry Pi 5 - 8GB"]["suivre"] and prods["Raspberry Pi 5 - 8GB"]["prix"] == "76,00 £"
    # étape 4 : on ne suit pas le Pi 4, on classe la carte mystère en Pi 3
    choix = [{"i": p["i"], "suivre": p["titre"] != "Raspberry Pi 4 Model B"} for p in st["produits"]]
    mystere = prods["Carte mystère 3000"]["i"]
    choix[mystere] = {"i": mystere, "suivre": True, "modele": "PI3"}
    sid = a.enregistrer(tid, {"nom": "Boutique Test", "pays": "UK", "devise": "GBP", "intervalle": 5, "acces": "auto",
                              "produits": choix})
    src = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    assert src["vendor"] == "Boutique Test" and src["adapter"] == "shopify_collection" and src["url"] == SHOP
    assert src["intervalle"] == 300 and src["acces"] == "direct" and src["score"] == 100 and src["last_ok"]
    li = {l["description"]: l for l in db.q("SELECT * FROM listings WHERE source_id=?", (sid,))}
    assert set(li) == {"Raspberry Pi 5 - 4GB", "Raspberry Pi 5 - 8GB", "Raspberry Pi 4 Model B",
                       "Raspberry Pi Zero 2 W", "Carte mystère 3000"}
    assert li["Raspberry Pi 4 Model B"]["suivi"] == 0 and li["Carte mystère 3000"]["modele_force"] == "PI3"
    assert li["Raspberry Pi 5 - 8GB"]["in_stock"] == 1 and li["Raspberry Pi 5 - 8GB"]["price"] == "76.00 GBP"
    assert db.one("SELECT COUNT(*) AS n FROM events WHERE initial=0")["n"] == 0          # pas d'alerte à l'ajout
    assert db.one("SELECT resultat FROM passages")["resultat"] == "direct"
    assert "Revendeur ajouté : 4 fiches sur 3 modèles, accès Direct, score 100" in \
        db.one("SELECT detail FROM journal WHERE type='acces' ORDER BY id DESC")["detail"]
    # le scanner reprend la main : la carte mystère reste en Pi 3, le Pi 4 reste non suivi
    sc = Scanner(load_config(None), db, http=lambda u: net.routes[("direct", u)])
    sc.cfg["scan"]["host_delay"] = 0
    sc.check_source(db.sources()[0])
    li = {l["description"]: l for l in db.q("SELECT * FROM listings WHERE source_id=?", (sid,))}
    assert li["Carte mystère 3000"]["product"] == "PI3" and li["Raspberry Pi 4 Model B"]["suivi"] == 0
    # repasser dans l'assistant met à jour le même revendeur
    tid2 = a.lancer(SHOP, source_id_=sid, synchrone=True)
    sid2 = a.enregistrer(tid2, {"nom": "Boutique Test", "pays": "UK", "intervalle": 10})
    assert sid2 == sid and len(db.sources()) == 1 and db.sources()[0]["intervalle"] == 600


def test_cloudflare_site_repaired_through_flaresolverr(env):
    db, net, a = env
    shopify_site(net)
    challenge = R(403, "<title>Just a moment...</title>", {"cf-mitigated": "challenge"})
    for acces in ("direct", "vpn"):
        for url in ("https://shop.example/robots.txt", SHOP, SHOP_JSON):
            net.add(acces, url, challenge)
    st = a.etat(a.lancer(SHOP, synchrone=True))
    checks = {c["cle"]: c for c in st["checks"]}
    assert checks["acces"]["etat"] == "fx" and checks["protection"]["etat"] == "fx"
    assert "Défi Cloudflare : passé par FlareSolverr" == checks["protection"]["detail"]
    assert [r[1] for r in checks["acces"]["rep"]] == ["ko", "ko", "ko", "ok"]
    assert checks["acces"]["rep"][0][0] == "Direct : défi Cloudflare"
    assert st["ladder"] == {"direct": "ko", "proxy": "ko", "vpn": "ko", "flare": "ok"}
    v = st["verdict"]
    assert v["acces"] == "flare" and v["titre"] == "Lisible après réparation" and v["score"] == 100 - 10 - 15
    sid = a.enregistrer(st["id"], {"nom": "Pi Hut", "pays": "UK"})
    assert db.one("SELECT acces FROM sources WHERE id=?", (sid,))["acces"] == "flare"
    assert db.one("SELECT resultat FROM passages")["resultat"] == "repare"


def test_allowed_rungs_are_respected(env):
    db, net, a = env
    shopify_site(net)
    net.add("direct", SHOP, R(403))
    st = a.etat(a.lancer(SHOP, echelons=["direct"], synchrone=True))
    assert st["verdict"]["echec"] and st["verdict"]["titre"] == "Illisible"
    assert not [c for c in net.calls if c[0] != "direct"]
    with pytest.raises(ValueError):
        a.enregistrer(st["id"], {"nom": "X"})


def test_robots_disallow_stops_the_wizard(env):
    db, net, a = env
    net.site("https://shop.example/robots.txt", R(200, "User-agent: *\nDisallow: /collections/"))
    st = a.etat(a.lancer(SHOP, synchrone=True))
    assert st["verdict"]["echec"] == "interdit par robots.txt"
    assert [c[1] for c in net.calls] == ["https://shop.example/robots.txt"]


# --------------------------------------------------------------- site sur mesure (sélecteurs)
CUSTOM = "https://gotro.example/cat-cartes.htm"


def custom_site(net, n=3):
    rows = "".join(f'<a href="/p{i}.htm">Carte Raspberry Pi 5 - {g} GB</a>' for i, g in zip(range(n), (8, 4, 2)))
    net.site("https://gotro.example/robots.txt", R(404))
    net.site(CUSTOM, R(200, f"<html><body><nav><a href='/contact'>Contact</a></nav>{rows}"
                            "<a href='/kit.htm'>Kit Raspberry Pi 5 complet</a></body></html>"))
    for i, (g, prix, stock, code) in enumerate([(8, "99,90", "En stock", "38580"), (4, "79,90", "Rupture", "38575"),
                                                 (2, "59,90", "En stock", "36437")][:n]):
        net.site(f"https://gotro.example/p{i}.htm", R(200, f"""<html><body><div class="fiche">
            <h1>Carte Raspberry Pi 5 - {g} GB</h1>
            <table><tr class="produit"><td class="prix"><span class="ttc">{prix} € TTC</span></td>
            <td class="dispo">{stock}</td><td class="code">Code : {code}</td></tr></table></div></body></html>"""))


def test_custom_site_selectors_proposed_applied_and_used_by_scanner(env):
    db, net, a = env
    custom_site(net)
    st = a.etat(a.lancer(CUSTOM, synchrone=True))
    v = st["verdict"]
    assert v["plateforme"] == "inconnue" and v["adapter"] == "selecteurs" and not v["echec"]
    assert {c["cle"]: c["etat"] for c in st["checks"]}["cartes"] == "wa"
    lec = st["lecture"]
    assert not lec["complet"] and len(lec["echantillons"]) == 3
    champs = {c["champ"]: c for c in lec["champs"]}
    assert champs["nom"]["ok"] and champs["nom"]["valeurs"][0] == "Carte Raspberry Pi 5 - 8 GB"
    assert not champs["prix"]["ok"] and not champs["stock"]["ok"]
    prop = {k: champs[k]["proposition"] for k in ("prix", "stock", "reference")}
    assert prop["prix"]["selecteur"] and prop["prix"]["valeurs"][0].startswith("99,90")
    assert prop["stock"]["valeurs"] == ["En stock", "Rupture", "En stock"]
    assert prop["reference"]["valeurs"] == ["38580", "38575", "36437"]
    with pytest.raises(ValueError):                       # pas d'enregistrement tant qu'un champ manque
        a.enregistrer(st["id"], {"nom": "Gotro"})
    n_avant = len(net.calls)
    st = a.appliquer(st["id"], {k: p["selecteur"] for k, p in prop.items()})
    assert len(net.calls) == n_avant                      # relu sur les pages gardées, sans requête
    assert st["lecture"]["complet"]
    prods = {p["titre"]: p for p in st["produits"]}
    assert prods["Carte Raspberry Pi 5 - 4 GB"]["stock"] is False and prods["Carte Raspberry Pi 5 - 8 GB"]["suivre"]
    assert prods["Kit Raspberry Pi 5 complet"]["modele"] == "x"
    assert "Sélecteur Prix validé" in db.one("SELECT detail FROM journal ORDER BY id LIMIT 1")["detail"]
    sid = a.enregistrer(st["id"], {"nom": "Gotro", "pays": "FR"})
    src = db.sources()[0]
    assert src["adapter"] == "selecteurs" and src["selecteurs"]["stock"] == prop["stock"]["selecteur"]
    # le scanner lit le site avec l'adaptateur « selecteurs »
    net.site("https://gotro.example/p1.htm", net.routes[("direct", "https://gotro.example/p0.htm")])
    sc = Scanner(load_config(None), db, http=lambda u: net.routes.get(("direct", u), R(404)))
    sc.cfg["scan"]["host_delay"] = 0
    assert sc.check_source(src) == 3
    li = {l["sku"]: l for l in db.q("SELECT * FROM listings WHERE source_id=?", (sid,))}
    assert li["38580"]["in_stock"] == 1 and li["38580"]["price"] == "99.90 EUR"
    # page produit ajoutée à la main
    net.site("https://gotro.example/p9.htm", net.routes[("direct", "https://gotro.example/p0.htm")])
    tid = a.lancer(CUSTOM, source_id_=sid, synchrone=True)
    a.appliquer(tid, src["selecteurs"])
    st = a.ajouter_page(tid, "https://gotro.example/p9.htm")
    assert st["pages"][-1] == {"url": "https://gotro.example/p9.htm", "type": "produit", "detail": "1 fiche"}
    a.enregistrer(tid, {"nom": "Gotro"})
    assert db.sources()[0]["pages_produits"] == ["https://gotro.example/p9.htm"]


# ------------------------------------------------------------------------- PrestaShop
def ps_page(pid, name, qty, price, ref, groups=""):
    data = {"id_product": pid, "name": name, "quantity": qty, "price_amount": price, "reference": ref,
            "availability": "available" if qty else "unavailable"}
    enc = json.dumps(data).replace('"', "&quot;")
    return R(200, f'<html><head><script>var prestashop = {{}};</script></head><body id="product"><h1>{name}</h1>'
                  f'{groups}<div id="product-details" data-product="{enc}"></div></body></html>')


def test_prestashop_reads_data_product(env):
    db, net, a = env
    cat = "https://ps.example/fr/12-cartes"
    links = "".join(f'<a href="https://ps.example/fr/cartes/{i}-carte-{i}.html">{t}</a>'
                    for i, t in ((101, "Raspberry Pi 5"), (102, "Raspberry Pi 4"), (103, "Raspberry Pi Zero 2 W")))
    net.site("https://ps.example/robots.txt", R(404))
    net.site(cat, R(200, f"<html><script>var prestashop = {{}};</script>{links}</html>"))
    net.site("https://ps.example/fr/cartes/101-carte-101.html", ps_page(101, "Raspberry Pi 5", 12, 95.4, "SC1112"))
    net.site("https://ps.example/fr/cartes/102-carte-102.html", ps_page(102, "Raspberry Pi 4", 0, 89.9, "SC0195"))
    net.site("https://ps.example/fr/cartes/103-carte-103.html", ps_page(103, "Raspberry Pi Zero 2 W", 3, 18, "SC0510"))
    st = a.etat(a.lancer(cat, synchrone=True))
    assert st["verdict"]["plateforme"] == "PrestaShop" and st["verdict"]["adapter"] == "html"
    champs = {c["champ"]: c for c in st["lecture"]["champs"]}
    assert champs["stock"]["source"] == "data-product.quantity" and st["lecture"]["complet"]
    assert "En stock (12 pièces)" in champs["stock"]["valeurs"] and champs["prix"]["valeurs"][0].endswith("€")
    sid = a.enregistrer(st["id"], {"nom": "PS"})
    assert len(db.q("SELECT * FROM listings WHERE source_id=? AND suivi=1", (sid,))) == 3


def test_invalid_address_and_unknown_task(env):
    db, net, a = env
    with pytest.raises(ValueError):
        a.lancer("ftp://x")
    with pytest.raises(KeyError):
        a.etat("inconnu")
