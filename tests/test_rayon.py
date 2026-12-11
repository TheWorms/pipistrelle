"""Lecture d'un rayon par ses vignettes (pipistrelle/rayon.py, méthode « liste », 1.10.0).

Les structures viennent des pages relevées le 11/12/2026 chez les revendeurs « à finir » (Magento, PrestaShop, JTL,
BigCommerce), réduites à l'essentiel.
"""
import os

import pytest

from aide import R, Net, reseau, sans_pause
from pipistrelle import adapters, importer, rayon
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.scanner import Scanner
from pipistrelle.wizard import Assistant

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://rayon.example/pi"


def page(cartes: str, avant: str = "", apres: str = "") -> str:
    return f"<html><body>{avant}<main><h1>Raspberry Pi</h1><ul class='products'>{cartes}</ul></main>{apres}</body></html>"


def magento(nom, lien, ttc, ht, stock=True):
    achat = ('<button class="action tocart primary" title="Add to Cart">Add to Cart</button>' if stock
             else '<div class="stock unavailable"><span>Out of stock</span></div>')
    return (f'<li class="item product product-item"><a href="{lien}" class="product photo"><img alt="{nom}"></a>'
            f'<strong class="product name product-item-name"><a href="{lien}">{nom}</a></strong>'
            f'<div class="price-box"><span class="price-wrapper price-including-tax"><span class="price">{ttc}</span></span>'
            f'<span class="price-wrapper price-excluding-tax"><span class="price">{ht}</span></span></div>'
            f'<a href="/wishlist/add/1" class="action towishlist">Add to Wish List</a>{achat}</li>')


def test_cards_with_tax_included_price_and_stock():
    html = page(magento("Raspberry Pi 5 / 8GB", "/raspberry-pi-5-8gb", "€ 191,95", "€ 158,64")
                + magento("Raspberry Pi 4 Model B 4GB", "/raspberry-pi-4-4gb", "€ 89,95", "€ 74,34", stock=False)
                + magento("Raspberry Pi 5 Starter Kit", "/kit", "€ 129,00", "€ 106,61"),
                avant='<nav><ul><li><a href="/promo">Promo du jour</a> <span>9,95 €</span></li>'
                      '<li><a href="/promo2">Autre promo</a> <span>4,95 €</span></li></ul></nav>')
    lus = rayon.lire_page(html, BASE)
    assert [(v["nom"], v["prix"], v["stock"]) for v in lus] == [
        ("Raspberry Pi 5 / 8GB", "191.95 EUR", True),            # le prix TTC, pas le hors taxes affiché à côté
        ("Raspberry Pi 4 Model B 4GB", "89.95 EUR", False),
        ("Raspberry Pi 5 Starter Kit", "129.00 EUR", True)]       # le menu (dans <nav>) n'est pas une vignette
    assert lus[0]["url"] == "https://rayon.example/raspberry-pi-5-8gb"


def test_discover_keeps_boards_only_in_one_request(tmp_path):
    db = DB(str(tmp_path / "r.db"))
    importer.first_launch_import(db, os.path.join(ROOT, "config.toml"))
    html = page(magento("Raspberry Pi 5 / 8GB", "/raspberry-pi-5-8gb", "€ 191,95", "€ 158,64")
                + magento("Raspberry Pi 4 Model B 4GB", "/raspberry-pi-4-4gb", "€ 89,95", "€ 74,34", stock=False)
                + magento("Raspberry Pi 5 Starter Kit", "/kit", "€ 129,00", "€ 106,61"))
    appels = []
    src = {"vendor": "Rayon", "country": "NL", "adapter": "liste", "url": BASE, "currency": "EUR"}
    from pipistrelle.classify import Catalogue
    d = adapters.discover(src, lambda u: appels.append(u) or R(200, html), cat=Catalogue.depuis_base(db))
    assert appels == [BASE] and not d.error
    assert [(l["product"], l["adapter"], r.in_stock, r.price) for l, r in d.items] == [
        ("PI5", "liste", True, "191.95 EUR"), ("PI4", "liste", False, "89.95 EUR")]
    assert d.notes == {"vignettes": 3, "sans_stock": 0}


def test_old_price_range_and_discount_outside_price_block():
    carte = ('<div class="col product-wrapper"><a href="/Raspberry-Pi-500-Plus"><img alt=""></a>'
             '<div class="productbox-title" itemprop="name"><a href="/Raspberry-Pi-500-Plus">Raspberry Pi 500+</a></div>'
             '<div class="ribbon">Sie sparen 59,00 €</div>'
             '<div class="price productbox-price"><span class="first-range-price">290,00 € - </span>'
             '<span class="second-range-price">349,00 €</span><span class="price-old">424,00 €</span></div>'
             '<div class="availability pdp-avail-instock">Sofort verfügbar</div></div>')
    autre = carte.replace("500+", "400").replace("500-Plus", "400").replace("pdp-avail-instock", "x").replace(
        "Sofort verfügbar", "Ausverkauft")
    lus = rayon.lire_page(f"<html><body><div class='row'>{carte}{autre}</div></body></html>", BASE)
    assert [(v["nom"], v["prix"], v["stock"]) for v in lus] == [
        ("Raspberry Pi 500+", "290.00 EUR", True), ("Raspberry Pi 400", "290.00 EUR", False)]


def test_notify_button_means_out_of_stock_and_split_amounts():
    def carte(nom, lien, prix, bouton):
        return (f'<article class="product-miniature"><a class="thumb" href="{lien}"></a>'
                f'<h3 class="product-title"><a href="{lien}">{nom}</a></h3>'
                f'<div class="product-price">{prix}</div><button>{bouton}</button></article>')
    html = ("<html><body><header><div class='list'>"        # tout le rayon dans un <header> (balisage bancal)
            + carte("Raspberry Pi 5/8GB", "/pi5", "$175<small> .00</small>", "Choose Options")
            + carte("Raspberry Pi Zero 2 W", "/zero2", "$17<small> .25</small>", "Notify Me")
            + carte("Raspberry Pi Pico 2", "/pico2", "<b>7,900</b> 원", "장바구니 담기")
            + "</div></header></body></html>")
    lus = rayon.lire_page(html, BASE, devise="USD")
    assert [(v["nom"], v["prix"], v["stock"]) for v in lus] == [
        ("Raspberry Pi 5/8GB", "175.00 USD", True), ("Raspberry Pi Zero 2 W", "17.25 USD", False),
        ("Raspberry Pi Pico 2", "7900.00 USD", True)]


def test_unknown_stock_needs_a_decision_and_explicit_selectors(tmp_path):
    db = DB(str(tmp_path / "r.db"))
    importer.first_launch_import(db, os.path.join(ROOT, "config.toml"))
    from pipistrelle.classify import Catalogue
    cat = Catalogue.depuis_base(db)

    def carte(nom, lien, prix):
        return (f'<div class="card"><h3 class="product-title"><a href="{lien}">{nom}</a></h3>'
                f'<div class="product-price">{prix}</div></div>')
    html = f"<html><body><div class='grid'>{carte('Raspberry Pi Pico', '/pico', 'From $4.00')}" \
           f"{carte('Raspberry Pi 400', '/pi400', '$70.00')}</div></body></html>"
    src = {"vendor": "Sans stock", "country": "US", "adapter": "liste", "url": BASE, "currency": "USD"}
    d = adapters.discover(src, lambda u: R(200, html), cat=cat)
    assert not d.items and "ne dit rien du stock" in d.error and d.notes["sans_stock"] == 2
    d = adapters.discover({**src, "stock_defaut": True}, lambda u: R(200, html), cat=cat)
    assert [(l["product"], r.in_stock, r.price) for l, r in d.items] == [("PICO", True, "4.00 USD"), ("PI400", True, "70.00 USD")]
    # sélecteurs posés à la main : ils remplacent la recherche automatique
    sel = {"carte": "div.card", "nom": "h3", "prix": ".product-price", "lien": "h3 a"}
    lus = rayon.lire_page(html, BASE, "USD", sel)
    assert [(v["nom"], v["prix"], v["url"]) for v in lus] == [
        ("Raspberry Pi Pico", "4.00 USD", "https://rayon.example/pico"),
        ("Raspberry Pi 400", "70.00 USD", "https://rayon.example/pi400")]
    assert adapters.discover(src, lambda u: R(200, "<html><body><p>Chargement…</p></body></html>"), cat=cat).error \
        .startswith("Aucune vignette produit trouvée")
    assert adapters.discover(src, lambda u: R(403, "Forbidden"), cat=cat).error


def test_wizard_falls_back_to_listing_and_scanner_reads_one_page(tmp_path):
    """Boutique sans données structurées dont les liens « Raspberry Pi 5 » mènent à des pages illisibles : l'assistant
    retient la lecture du rayon, et le scanner ne demande ensuite que la page du rayon."""
    db = DB(str(tmp_path / "a.db"))
    sans_pause(db)
    net = Net()
    a = Assistant(db, reseau(db, net))
    html = page(magento("Raspberry Pi 5 / 8GB", "/raspberry-pi-5-8gb", "€ 191,95", "€ 158,64")
                + magento("Raspberry Pi 4 Model B 4GB", "/raspberry-pi-4-4gb", "€ 89,95", "€ 74,34", stock=False)
                + magento("Raspberry Pi 5 Starter Kit", "/kit", "€ 129,00", "€ 106,61"))
    net.site("https://rayon.example/robots.txt", R(200, "User-agent: *\nDisallow:\n"))
    net.site(BASE, R(200, html))
    for p in ("raspberry-pi-5-8gb", "raspberry-pi-4-4gb", "kit"):
        net.site(f"https://rayon.example/{p}", R(200, "<html><body><h1>Sous-rayon</h1><p>Voir les produits.</p></body></html>"))
    st = a.etat(a.lancer(BASE, synchrone=True))
    v = st["verdict"]
    assert v["adapter"] == "liste" and not v["echec"], v
    checks = {c["cle"]: c for c in st["checks"]}
    assert checks["cartes"]["etat"] == "ok" and "2 fiches sur 2 modèles" in checks["cartes"]["detail"]
    assert "1 requête(s) par passage" in checks["cout"]["detail"]
    sid = a.enregistrer(st["id"], {"nom": "Rayon", "pays": "NL"})
    src = db.sources()[0]
    assert src["adapter"] == "liste"
    appels = []
    sc = Scanner(load_config(None), db, http=lambda u: appels.append(u) or net.routes.get(("direct", u), R(404)))
    sc.cfg["scan"]["host_delay"] = 0
    assert sc.check_source(src) == 2 and appels == [BASE]
    li = {l["product"]: l for l in db.q("SELECT * FROM listings WHERE source_id=?", (sid,))}
    assert li["PI5"]["in_stock"] == 1 and li["PI5"]["price"] == "191.95 EUR" and li["PI4"]["in_stock"] == 0


def test_bundled_listing_vendors(tmp_path):
    db = DB(str(tmp_path / "b.db"))
    importer.imports_inclus(db)
    liste = [s for s in db.sources() if s["adapter"] == "liste"]
    passe8 = {"Botland", "Elecrow", "Elty", "Kamami", "Nettop", "PiShop", "SEMAF", "SOS Solutions", "SparkFun"}
    assert passe8 <= {s["vendor"] for s in liste}
    assert {s["vendor"] for s in liste if not s["actif"] and s["vendor"] in passe8} == {"Elecrow", "PiShop", "SparkFun"}
    assert all(s["intervalle"] == 900 for s in liste if s["vendor"] in passe8)       # hors d'Europe : désactivés
    assert len(next(s for s in liste if s["vendor"] == "Botland")["urls"]) == 3


def test_javascript_shop_is_read_once_rendered_by_flaresolverr(tmp_path):
    """Boutique rendue en JavaScript (1.10.1) : la page arrive vide, FlareSolverr la rend ; l'assistant lit le rayon
    rendu, et le scanner passe ensuite toujours par FlareSolverr en laissant la page se construire."""
    db = DB(str(tmp_path / "a.db"))
    sans_pause(db)
    net = Net()
    rs = reseau(db, net)
    a = Assistant(db, rs)
    coquille = '<html><body><div id="__nuxt"></div><script src="/_nuxt/app.js"></script></body></html>'
    rendue = page(magento("Raspberry Pi 5 / 8GB", "/raspberry-pi-5-8gb", "€ 191,95", "€ 158,64")
                  + magento("Raspberry Pi 4 Model B 4GB", "/raspberry-pi-4-4gb", "€ 89,95", "€ 74,34", stock=False))
    net.site("https://rayon.example/robots.txt", R(200, "User-agent: *\nDisallow:\n"))
    for acces in ("direct", "proxy", "vpn"):
        net.add(acces, BASE, R(200, coquille))
    net.add("flare", BASE, R(200, rendue))
    st = a.etat(a.lancer(BASE, synchrone=True))
    v = st["verdict"]
    assert v["adapter"] == "liste" and v["acces"] == "flare" and not v["echec"], v
    checks = {c["cle"]: c for c in st["checks"]}
    assert checks["cartes"]["detail"].startswith("Page rendue par le navigateur (FlareSolverr) : 2 fiches")
    rendus = [c for c in net.calls if c[0] == "flare"]
    assert rendus and all(c[2]["waitInSeconds"] == 4 for c in rendus)          # la page a le temps de se construire
    sid = a.enregistrer(st["id"], {"nom": "Rayon JS", "pays": "NL"})
    src = db.full_row(db.one("SELECT * FROM sources WHERE id=?", (sid,)))
    assert (src["adapter"], src["acces"], src["acces_mode"], src["rendu_attente"]) == ("liste", "flare", "flare", 4)
    # le scanner : FlareSolverr seulement, jamais de retour à l'accès direct (la page y revient vide)
    net.calls.clear()
    sc = Scanner(load_config(None), db, reseau=rs)
    sc.cfg["scan"]["host_delay"] = 0
    assert sc.check_source(src) == 2
    pages = [c for c in net.calls if c[1] == BASE]
    assert [c[0] for c in pages] == ["flare"] and pages[0][2]["waitInSeconds"] == 4


def test_no_rendering_attempt_without_flaresolverr(tmp_path):
    db = DB(str(tmp_path / "a.db"))
    sans_pause(db)
    from pipistrelle import settings
    settings.put(db, "flare.url", "")
    net = Net()
    a = Assistant(db, reseau(db, net))
    net.site("https://rayon.example/robots.txt", R(200, "User-agent: *\nDisallow:\n"))
    net.site(BASE, R(200, '<html><body><div id="app"></div><script src="/app.js"></script></body></html>'))
    st = a.etat(a.lancer(BASE, synchrone=True))
    assert st["verdict"]["echec"] and not [c for c in net.calls if c[0] == "flare"]


def test_more_languages_swiss_francs_and_local_dollars():
    """Passe 9 : « CHF 49.90 », « Varastossa », « Sofort verfügbar », « Indisponível », et le « $ » d'une boutique
    australienne ou canadienne, qui est sa propre devise."""
    def carte(nom, lien, prix, etat):
        return (f'<div class="product-thumb"><h4 class="name"><a href="{lien}">{nom}</a></h4>'
                f'<span class="price">{prix}</span><div class="status">{etat}</div></div>')
    html = "<html><body><div class='row'>" + carte("Luckfox Pico Max RV1106", "/luckfox-max", "CHF 49.90", "Varastossa") \
        + carte("Raspberry Pi Pico 2", "/pico2", "ab 9,25 €", "Sofort verfügbar") \
        + carte("Raspberry Pi 5 4GB", "/pi5", "124,23 €", "Indisponível") \
        + carte("Raspberry Pi 4 2GB", "/pi4", "76,24 €", "Tilapäisesti loppu varastosta") + "</div></body></html>"
    lus = rayon.lire_page(html, BASE, devise="CHF")
    assert [(v["prix"], v["stock"]) for v in lus] == [("49.90 CHF", True), ("9.25 EUR", True), ("124.23 EUR", False),
                                                     ("76.24 EUR", False)]
    aus = "<html><body><ul>" + magento("Raspberry Pi 5 Model B 8GB", "/pi5-8", "$281.01", "$255.46") \
        + magento("Raspberry Pi Pico 2", "/pico-2", "US$5.00", "US$4.55") + "</ul></body></html>"
    assert [v["prix"] for v in rayon.lire_page(aus, BASE, devise="AUD")] == ["281.01 AUD", "5.00 USD"]
    assert [v["prix"] for v in rayon.lire_page(aus, BASE, devise="USD")] == ["281.01 USD", "5.00 USD"]


def test_bundled_vendors_from_the_deeper_search(tmp_path):
    db = DB(str(tmp_path / "b.db"))
    importer.imports_inclus(db)
    par_nom = {s["vendor"]: s for s in db.sources()}
    assert len(par_nom["OpenELAB"]["urls"]) == 2 and par_nom["OpenELAB"]["urls"][1].endswith("/waveshare-luckfox")
    assert par_nom["MonRaspberry"]["queries"] == ["raspberry pi", "banana pi"]
    assert len(par_nom["ES France"]["urls"]) >= 3 and par_nom["ES France"]["intervalle"] == 1800
    for nom, pays, devise, actif in (("TiendaTec", "ES", "EUR", 1), ("Bastelgarage", "CH", "CHF", 1),
                                     ("Roboter-Bausatz", "DE", "EUR", 1), ("Partco", "FI", "EUR", 1),
                                     ("Core Electronics", "AU", "AUD", 0), ("PiShop Canada", "CA", "CAD", 0)):
        s = par_nom[nom]
        assert (s["adapter"], s["country"], s["currency"], s["actif"]) == ("liste", pays, devise, actif), nom


def test_availability_label_colour_and_tax_excluded_text():
    """Passe 10 : PrestaShop 1.6 dit le stock par la couleur du libellé (ES France), et un prix
    « HT » affiché à côté du « TTC » est ignoré."""
    def carte(nom, lien, classe, texte_dispo, prix):
        return (f'<li class="ajax_block_product"><a class="product-name" href="{lien}"><h2>{nom}</h2></a>'
                f'<div class="content_price">{prix}</div>'
                f'<span class="availability"><span class="{classe}">{texte_dispo}</span></span></li>')
    html = "<html><body><ul>" \
        + carte("Carte-mère de développement : Tinker Board 2S", "/tb2s", "label-success", "Expédition : 3 jours ouvrables",
                '<span class="price product-price">123,00 €</span>') \
        + carte("Module IA embarqué : Jetson Orin NX 16 GB", "/orin-nx", "label-danger", "Nous consulter",
                '<span class="price product-price">92,30 € HT</span> <span class="price product-price">110,76 € TTC</span>') \
        + "</ul></body></html>"
    assert [(v["prix"], v["stock"]) for v in rayon.lire_page(html, BASE)] == [("123.00 EUR", True), ("110.76 EUR", False)]


def test_wix_shop_catalogue_embedded_in_the_page(tmp_path):
    """Boutique Wix (Khadas, 11/12/2026) : nom, prix et stock sont dans le JSON de la page."""
    import json
    produits = [{"id": "a", "price": 329, "isInStock": True, "urlPart": "vim4", "name": "VIM4", "currency": "USD",
                 "formattedPrice": "$329.00"},
                {"id": "b", "price": 199.9, "isInStock": False, "urlPart": "edge2", "name": "Edge2", "currency": "USD"},
                {"id": "c", "price": 10, "isInStock": True, "urlPart": "new-vim-heatsink", "name": "New VIMs Heatsink",
                 "currency": "USD"}]
    html = ('<html><body><div data-hook="product-list"><a href="/product-page/vim4">VIM4</a> $329.00</div>'
            '<script type="application/json">{"catalog":{"category":{"name":"All","productsWithMetaData":{"list":'
            + json.dumps(produits) + ',"totalCount":3}}}}</script></body></html>')
    url = "https://www.khadas.example/shop?Category=VIM4"
    assert rayon.lire_page(html, url, "USD") == [
        {"nom": "VIM4", "url": "https://www.khadas.example/product-page/vim4", "prix": "329.00 USD", "stock": True},
        {"nom": "Edge2", "url": "https://www.khadas.example/product-page/edge2", "prix": "199.90 USD", "stock": False},
        {"nom": "New VIMs Heatsink", "url": "https://www.khadas.example/product-page/new-vim-heatsink",
         "prix": "10.00 USD", "stock": True}]
    db = DB(str(tmp_path / "k.db"))
    importer.imports_inclus(db)
    from pipistrelle.classify import Catalogue
    d = adapters.discover({"vendor": "Khadas", "country": "CN", "adapter": "liste", "url": url, "currency": "USD"},
                          lambda u: R(200, html), cat=Catalogue.depuis_base(db))
    assert [(l["product"], r.in_stock, r.price) for l, r in d.items] == [("KHVIM4", True, "329.00 USD"),
                                                                        ("KHEDGE2", False, "199.90 USD")]
    assert rayon.lire_page('<html>"productsWithMetaData":{"list":[{cassé</html>', url) == []      # JSON abîmé : rien


def test_bundled_vendors_for_families_without_a_shop(tmp_path):
    """Passe 11 : Auvidea et ArmSoM ont leur premier revendeur, AAEON UP sa boutique, ES France sa page Raspberry Pi."""
    db = DB(str(tmp_path / "b.db"))
    importer.imports_inclus(db)
    par_nom = {s["vendor"]: s for s in db.sources()}
    assert par_nom["ES France"]["urls"][-1] == "https://www.es-france.com/2080_raspberry-pi" and len(par_nom["ES France"]["urls"]) == 4
    assert (par_nom["Auvidea"]["adapter"], par_nom["Auvidea"]["queries"], par_nom["Auvidea"]["currency"]) == ("woocommerce", ["jnx"], "EUR")
    assert (par_nom["UP Shop"]["adapter"], par_nom["UP Shop"]["currency"]) == ("liste", "USD")
    seules = db.own_listings()
    assert ("ArmSoM", "ASSIGE7", "jsonld", "https://www.armsom.org/product-page/sige7") in [
        (l["vendor"], l["product"], l["adapter"], l["url"]) for l in seules]
    assert db.one("SELECT 1 AS x FROM modeles WHERE code='ASSIGE7'")          # le modèle existe dans le catalogue


def test_cents_in_their_own_tag_and_lone_regular_price():
    """Passe 12 : « 31<div>50</div><div>zł</div> » (Elektroweb) vaut 31,50 zł ; « product-price--regular » seul
    (Pi-Shop.hu) est le prix, pas un ancien prix barré ; deux vignettes au même prix restent deux vignettes."""
    def carte(nom, lien, prix):
        return f'<article class="product-miniature"><h3><a href="{lien}">{nom}</a></h3>{prix}<button>Do koszyka</button></article>'
    html = "<html><body><div class='list'>" \
        + carte("Orange Pi Zero 2W 4GB", "/opi", '<span class="price">31<div><div>50</div><div>zł</div></div></span>') \
        + carte("Raspberry Pi 5 4GB", "/pi5", '<span class="product-price product-price--regular">159.000 Ft</span>') \
        + carte("Raspberry Pi 5 8GB", "/pi5-8", '<span class="product-price product-price--regular">159.000 Ft</span>') \
        + "</div></body></html>"
    lus = rayon.lire_page(html, BASE, devise="HUF")
    assert [(v["nom"], v["prix"]) for v in lus] == [("Orange Pi Zero 2W 4GB", "31.50 PLN"), ("Raspberry Pi 5 4GB", "159000.00 HUF"),
                                                    ("Raspberry Pi 5 8GB", "159000.00 HUF")]
    assert rayon._prix_texte("1 250 zł") == "1 250 zł" and rayon._prix_texte("12 99 €") == "12,99 €"


def test_shop_that_only_marks_out_of_stock_and_family_limit(tmp_path):
    """ArmSoM (Wix) : seule la rupture est écrite sur la vignette ; la source le dit (stock_defaut) et se limite à sa
    famille : « CM5 » seul y désigne le module d'ArmSoM, jamais le Compute Module 5 du Raspberry Pi."""
    db = DB(str(tmp_path / "a.db"))
    importer.imports_inclus(db)
    def art(nom, lien, prix, rupture=False):
        return (f'<article><a href="{lien}"><img alt="{nom}"></a><div><h2><a href="{lien}">{nom}</a></h2><p>{prix}</p>'
                f'<a class="store-product-link" href="{lien}">{"Out of stock · " if rupture else ""}View product</a></div></article>')
    html = "<html><body><section>" + art("Sige7", "/product-page/sige7", "$255.00") + art("Sige1", "/product-page/sige1", "$105.00", True) \
        + art("CM5", "/product-page/cm5", "$36.00") + "</section></body></html>"
    src = next(s for s in db.sources() if s["vendor"] == "ArmSoM")
    sc = Scanner(load_config(None), db, http=lambda u: R(200, html, url=u))
    sc.cfg["scan"]["host_delay"] = 0
    assert sc.check_source(src) == 2
    lignes = {r["product"]: r for r in db.q("SELECT * FROM listings WHERE source_id=?", (src["id"],))}
    assert sorted(lignes) == ["ASSIGE1", "ASSIGE7"]                            # pas de « CM5 » du Raspberry Pi
    assert lignes["ASSIGE7"]["in_stock"] == 1 and lignes["ASSIGE1"]["in_stock"] == 0
    # la fiche Sige7 suivie une à une depuis la 1.11.1 est reprise par la source, sans doublon
    assert [l["product"] for l in db.own_listings() if l["vendor"] == "ArmSoM"] == []


def test_bundled_vendors_from_the_complete_search(tmp_path):
    db = DB(str(tmp_path / "b.db"))
    importer.imports_inclus(db)
    par_nom = {s["vendor"]: s for s in db.sources()}
    assert par_nom["Adafruit"]["actif"] == 1 and par_nom["Adafruit"]["adapter"] == "liste"       # activé bien qu'hors d'Europe
    assert par_nom["Ameridroid"]["actif"] == 1                                                   # MangoPi
    assert par_nom["AAEON eShop"]["actif"] == 1                                                  # seule boutique AAEON
    assert {n for n in ("Open-Tronics", "RobotPiShop", "FriendlyELEC") if not par_nom[n]["actif"]} == {
        "Open-Tronics", "RobotPiShop", "FriendlyELEC"}
    fe = par_nom["FriendlyELEC"]
    assert fe["adapter"] == "selecteurs" and fe["selecteurs"]["stock"] == "li:has(> span.check-box)"
    beagle = [(l["vendor"], l["product"]) for l in db.own_listings() if l["product"] == "BBBBONEBLACK"]
    assert sorted(beagle) == [("Botland", "BBBBONEBLACK"), ("Kiwi Electronics", "BBBBONEBLACK")]
    from pipistrelle.web import PAYS
    assert all(s["country"] in PAYS for s in db.sources())                     # chaque pays a son nom (et son drapeau)
