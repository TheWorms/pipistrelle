"""Catalogue des cartes (pipistrelle/donnees/catalogue-cartes.toml) et revendeurs vérifiés (pipistrelle/donnees/revendeurs-conseilles.toml)."""
import os
import subprocess
import sys
import tomllib

from pipistrelle import importer
from pipistrelle.classify import Catalogue
from pipistrelle.db import DB

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOGUE = os.path.join(ROOT, "pipistrelle", "donnees", "catalogue-cartes.toml")
REVENDEURS = os.path.join(ROOT, "pipistrelle", "donnees", "revendeurs-conseilles.toml")


def _base(tmp_path, *fichiers):
    db = DB(str(tmp_path / "c.db"))
    for f in fichiers:
        importer.import_text(db, open(f, encoding="utf-8").read())
    return db


def test_catalogue_file_is_what_the_script_makes():
    sortie = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "catalogue-cartes.py")],
                            capture_output=True, text=True, check=True).stdout
    assert sortie == open(CATALOGUE, encoding="utf-8").read()


def test_catalogue_codes_and_keywords():
    data = tomllib.load(open(CATALOGUE, "rb"))
    codes, mots = {}, {}
    for f in data["famille"]:
        for m in f["modele"]:
            assert m["code"] not in codes, m["code"]
            codes[m["code"]] = f["cle"]
            assert m["mots_cles"], m["code"]
            for k in m["mots_cles"]:
                assert k not in mots, f"{k} : {mots.get(k)} et {m['code']}"      # un mot-clé, un seul modèle
                mots[k] = m["code"]
    assert len(data["famille"]) == 41 and len(codes) == 633
    # les codes déjà en place gardent leur famille : les fiches existantes restent rangées
    anciens = {"PI5": "rpi", "PI500": "rpi", "PI4": "rpi", "PI400": "rpi", "PI3": "rpi", "PIZERO2": "rpi",
               "PIZERO": "rpi", "CM5": "rpi", "CM4": "rpi", "PICO": "rpi", "UNOR4": "ard", "UNOQ": "ard",
               "NANOESP": "ard", "MEGA": "ard", "S3": "esp", "C6": "esp", "ORIN": "jet", "OPI5": "opi",
               "OPIZ3": "opi", "ROCK5": "rad"}
    assert {c: codes[c] for c in anciens} == anciens


def test_catalogue_classifies_real_shop_titles(tmp_path):
    """Titres relevés chez les revendeurs le 11/12/2026."""
    db = _base(tmp_path, CATALOGUE)
    cat = Catalogue.depuis_base(db)
    attendus = {
        "NVIDIA Jetson Orin Nano Super Developer Kit": "ORIN",
        "Raspberry Pi 3 Model B+ BCM2837 1.4GHz": "PI3BP",
        "Raspberry Pi Zero WH (with Pre-soldered Header)": "PIZEROWH",
        "Raspberry Pi Zero 2 W met Header": "PIZERO2",
        "Raspberry Pi 500+ - United Kingdom": "PI500P",
        "Raspberry Pi Compute Module 4S - 16GB / 1GB": "CM4S",
        "Raspberry Pi Pico 2 W - With Headers": "PICO2W",
        "Radxa ROCK 5B Blue Edition - 16GB": "ROCK5",
        "Radxa Cubie A7Z - 2GB w/GPIO": "RXCUBIEA7Z",
        "Radxa CM5 / Radxa CM5 Lite---Special time-limited discount - CM5 / 16GB / 128GB": "RXCM5",
        "ODROID-N2+ - 4GB (no guide)": "ODN2P",
        "Odroid H4 Ultra": "ODH4ULTRA",
        "Odroid M1S With 4GB RAM [10000] - With I/O Header": "ODM1S",
        "Firefly ROC-RK3588S-PC ARM Single Board Computer - 8G RAM+64G ROM": "FFROCRK3588SPC",
        "LattePanda Mu - A Micro x86 Compute Module (N100 CPU,8GB RAM,64GB eMMC)": "LPMU",
        "Khadas VIM3 - Pro - 4GB RAM 32GB eMMC": "KHVIM3",
        "PINE H64 Model B - 2GB": "PNPINEH64B",
        "Banana Pi BPI-M4 Zero 4GB DDR3 32GB eMMC": "BPIM4ZERO",
        "MangoPi MQ-Pro 512MB": "MGMQPRO",
        "Arduino Nano 33 BLE Sense Rev2": "ARNANO33BLESENSE",
        "Arduino® Nano ESP32 with headers": "NANOESP",
        "Arduino® UNO R4 WiFi": "ARUNOR4WIFI",
        "Adafruit Feather RP2040": "AFFEATHERRP2040",
        "ZimaBlade": "ZBZIMABLADE",
    }
    assert {t: cat.classer(t).etat for t in attendus} == attendus
    assert cat.classer("Raspberry Pi 5 Starter Kit").etat == "x"


def test_several_shopify_collections_for_one_vendor():
    from pipistrelle import adapters
    pages = {"https://b.example/collections/a/products.json?limit=250&page=1": {"products": [
                 {"id": 1, "title": "Raspberry Pi 5", "handle": "pi5", "variants": [{"id": 11, "title": "Default Title", "price": "60", "available": True}]}]},
             "https://b.example/collections/b/products.json?limit=250&page=1": {"products": [
                 {"id": 1, "title": "Raspberry Pi 5", "handle": "pi5", "variants": [{"id": 11, "title": "Default Title", "price": "60", "available": True}]},
                 {"id": 2, "title": "Raspberry Pi 4 Model B", "handle": "pi4", "variants": [{"id": 21, "title": "Default Title", "price": "40", "available": False}]}]}}
    vus = []

    class Rep:
        def __init__(self, d): self.status_code, self._d = 200, d
        def json(self): return self._d

    def http(u):
        vus.append(u)
        return Rep(pages[u])
    d = adapters.discover({"vendor": "B", "country": "FR", "adapter": "shopify_collection", "currency": "EUR",
                           "url": "https://b.example/collections/a",
                           "urls": ["https://b.example/collections/a", "https://b.example/collections/b"]}, http)
    assert len(vus) == 2 and sorted(l["product"] for l, _ in d.items) == ["PI4", "PI5"]     # le doublon compté une fois


def test_recommended_vendors_import(tmp_path):
    db = _base(tmp_path, CATALOGUE, REVENDEURS)
    rows = db.q("SELECT vendor, country, adapter, url, actif, intervalle FROM sources")
    assert len(rows) == 29 and len({r["vendor"].lower() for r in rows}) == 29
    assert {r["adapter"] for r in rows} == {"shopify_collection", "woocommerce", "html"}
    assert all(r["intervalle"] in (600, 1800) for r in rows)                        # secondes
    assert {r["vendor"] for r in rows if not r["actif"]} == {"Ameridroid", "Switch Science", "Akizuki Denshi", "Evelta",
                                                             "CrazyPi", "Direnc.net", "ZimaBoard (Zimaspace)"}
    deja = {s["vendor"].lower() for s in tomllib.load(open(os.path.join(ROOT, "config.toml"), "rb"))["source"]}
    assert not deja & {r["vendor"].lower() for r in rows}                           # rien d'écrasé


def test_bundled_files_are_imported_once_at_startup(tmp_path, monkeypatch):
    db = DB(str(tmp_path / "d.db"))
    importer.first_launch_import(db, os.path.join(ROOT, "config.toml"))           # les 10 revendeurs d'origine
    faits = importer.imports_inclus(db)
    assert [f for f, _ in faits] == ["catalogue-cartes.toml", "revendeurs-conseilles.toml",
                                     "revendeurs-conseilles-2.toml", "revendeurs-conseilles-3.toml",
                                     "revendeurs-conseilles-4.toml", "revendeurs-conseilles-5.toml",
                                     "revendeurs-conseilles-6.toml", "revendeurs-conseilles-7.toml",
                                     "revendeurs-conseilles-8.toml"]
    assert db.one("SELECT COUNT(*) AS n FROM familles")["n"] == 41
    assert db.one("SELECT COUNT(*) AS n FROM modeles")["n"] == 633
    assert db.one("SELECT COUNT(*) AS n FROM sources")["n"] == 10 + 29 + 8 + 7 + 9 + 8 + 2 + 60 + 18   # 61 lignes dans le 7 : 60 nouveaux
    assert "Revendeurs de rpilocator ajouté" in db.q("SELECT detail FROM journal ORDER BY id DESC")[0]["detail"]
    # rpilocator : activés seulement les rayons lus en direct ; les autres passent par FlareSolverr ou restent à finir
    rpi = {r["vendor"]: db.full_row(r) for r in db.q("SELECT * FROM sources WHERE vendor IN ('Pi-Shop.ch', 'Reichelt', "
                                                    "'Yadom', 'Digi-Key', 'Thingbits', 'Welectron')")}
    assert rpi["Pi-Shop.ch"]["actif"] == 1 and rpi["Reichelt"]["actif"] == 1 and rpi["Thingbits"]["actif"] == 0
    assert rpi["Yadom"]["actif"] == 0 and rpi["Yadom"]["acces"] == "flare" and rpi["Digi-Key"]["acces"] == "flare"
    assert rpi["Welectron"]["stock_defaut"] is True and rpi["Welectron"]["actif"] == 0
    assert db.full_row(db.one("SELECT * FROM sources WHERE vendor='Orange Pi Shop'"))["max_pages"] == 1
    pihut = db.full_row(db.one("SELECT * FROM sources WHERE vendor='The Pi Hut'"))
    assert len(pihut["urls"]) == 2 and pihut["actif"] == 1 and pihut["intervalle"] == 600   # second rayon, reste inchangé
    assert db.one("SELECT actif FROM sources WHERE vendor LIKE 'ZimaBoard%'")["actif"] == 1
    assert db.full_row(db.one("SELECT * FROM sources WHERE vendor='Banana-Pi.eu'"))["queries"] == ["banana pi", "bpi"]
    db.x("DELETE FROM sources WHERE vendor='The Pi Hut'")                            # supprimé à la main
    assert importer.imports_inclus(db) == []                                         # une seule fois
    assert db.one("SELECT COUNT(*) AS n FROM sources")["n"] == 150
    # nouvelle version d'un fichier livré : réimport, mais les interrupteurs de l'administrateur sont gardés
    db.x("UPDATE familles SET active=0 WHERE cle='bpi'")
    db.x("UPDATE modeles SET actif=0 WHERE code='PI5'")
    monkeypatch.setattr(importer, "INCLUS", [("catalogue-cartes.toml", "import.catalogue_cartes", 99, "Catalogue")])
    assert [f for f, _ in importer.imports_inclus(db)] == ["catalogue-cartes.toml"]
    assert db.one("SELECT active FROM familles WHERE cle='bpi'")["active"] == 0
    assert db.one("SELECT actif FROM modeles WHERE code='PI5'")["actif"] == 0


def test_bundled_files_ship_in_the_image():
    ignore = open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8").read().split()
    assert "pipistrelle" not in ignore and not any(x.startswith("pipistrelle/") for x in ignore)
    assert "COPY pipistrelle ./pipistrelle" in open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    for fichier, *_ in importer.INCLUS:
        assert os.path.exists(os.path.join(importer.DONNEES, fichier))
