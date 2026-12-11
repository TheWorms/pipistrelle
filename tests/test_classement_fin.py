"""Classement plus fin (1.9.0) : cartes d'accueil après « for / pour… », caractéristiques qui n'écartent plus une carte.

Titres relevés chez les revendeurs le 11/12/2026 (corpus de 14 981 titres relu avant et après la règle).
"""
import os
import tomllib

import pytest

from pipistrelle import importer
from pipistrelle.classify import Catalogue
from pipistrelle.db import DB

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DONNEES = os.path.join(ROOT, "pipistrelle", "donnees")


@pytest.fixture(scope="module")
def catalogues(tmp_path_factory):
    """(catalogue de base, catalogue avec les mots d'exclusion conseillés)."""
    db = DB(str(tmp_path_factory.mktemp("c") / "c.db"))
    importer.first_launch_import(db, os.path.join(ROOT, "config.toml"))
    importer.imports_inclus(db)
    base = Catalogue.depuis_base(db)
    mots = tomllib.load(open(os.path.join(DONNEES, "exclusions-conseillees.toml"), "rb"))["catalogue"]["exclusions"]
    for m in mots:
        db.x("INSERT OR IGNORE INTO exclusions(mot) VALUES(?)", (m.lower(),))
    db.toucher_catalogue()
    return base, Catalogue.depuis_base(db)


# une vraie carte dont le titre cite une caractéristique, ou un usage après son nom : reconnue, même avec les mots conseillés
CARTES = [
    ("Radxa ROCK 5T 16GB (PoE Not Installed)", "poe"),
    ("Raspberry Pi 5 16GB RAM, 2,4GHz, WiFi DualBand, Bluetooth, PCIe 2.0, 2x CSI/DSI, 2x USB 3.0, 2x...", "pcie"),
    ("Radxa ZERO 3E - Tiny RK3566 SBC, USB 3.0, USB OTG, Gigabit Ethernet, PoE, MIPI CSI", "poe"),
    ("Banana Pi BPI-P2 Zero with Allwinner H3(option H2+/H5) chip design,PoE support, 512M RAM ,8GB eMMC", "poe"),
    ("Raspberry Pi 4 Model-B 1/2/4/8GB RAM PoE Enabled", "poe"),
    ("Rock Pi 4 Model A 4GB V1.4 (ohne WLAN/Bluetooth/PoE)", "poe"),
    ("LattePanda Sigma - x86 Windows / Linux Single Board Computer Server (16GB RAM, 500GB SSD, WiFi 6E)", "ssd"),
    ("Raspberry Pi 500+ US (premium desktop computer RPi5 16GBRAM, 256GB NVMe)", "nvme"),
    ("RASPBERRY PI 4 MODEL B 4GB, USB3.0, 2×HDMI 4Kp60,2.4/5.0GHz 802.11b/g/n/ac BLE5.0", "hdmi"),
    ("SparkFun Thing Plus - ESP32 WROOM (USB-C)", "usb"),
    ("ZimaBoard 2 - Mini-serveur domestique pour vos grandes idées", "pour"),
    ("Raspberry Pi Zero 2 W for Pi Hole", "for"),
    ("Banana Pi BPI-CM4 computer module with Amlogic A3111D ,Compatible with raspberry Pi CM4", "compatible"),
    ("ESP32-WROOM-32 Development Board WiFi+Bluetooth Ultra Low Power Dual Core", "power"),
]
# un accessoire ou un lot : écarté avec les mots conseillés (colonne 2 : aussi écarté sans eux, par la règle intégrée)
ACCESSOIRES = [
    ("Mini Carrier Board for LattePanda Mu & Mu Ultra Compute Module", True),
    ("X242 AGX Thor Carrier Board", False),
    ("PoE+ HAT for Raspberry Pi 5", True),
    ("Boîtier officiel pour Raspberry Pi 5 rouge et blanc", True),
    ("offizielles Gehäuse für Raspberry Pi 5, rot/weiß", True),
    ("Precision RTC Module for Raspberry Pi Pico, Onboard DS3231 Chip", True),
    ("Odroid M.2 4x1 Card - For Odroid H4 & H3 Series", True),
    ("Raspberry Pi 5用アクティブクーラー", True),
    ("Raspberry Pi 5 PCIe Gigabit RJ45 ETH RTL8111H Pi5", False),         # « PCIe » hors liste de caractéristiques
    ("BeagleBone Green HDMI Cape", False),
    ("Offizielles Raspberry Pi 4 micro-HDMI Adapterkabel", False),
    ("Sada s Raspberry Pi 5 (8GB RAM), Pironman 5, 512GB SSD + příslušenství", False),     # lot : « + »
    ("CanaKit Raspberry Pi 5 8GB Desktop PC with 512GB SSD (Assembled)", False),
    ("Raspberry Pi 5 PoE+ HAT", False),
]


@pytest.mark.parametrize("titre,mot", CARTES)
def test_real_boards_are_kept(catalogues, titre, mot):
    base, conseille = catalogues
    assert any(m == mot for m, _rx in conseille._ex), mot          # le mot conseillé est bien là, et ne l'écarte plus
    v = conseille.classer(titre)
    assert v.code and not v.exclu, (titre, v)
    assert base.classer(titre).code == v.code


@pytest.mark.parametrize("titre,sans_mots", ACCESSOIRES)
def test_accessories_are_set_aside(catalogues, titre, sans_mots):
    base, conseille = catalogues
    assert conseille.classer(titre).exclu, titre
    if sans_mots:
        assert base.classer(titre).exclu, titre


def test_carrier_board_is_filed_under_its_own_model_not_the_board_it_hosts(catalogues):
    """Feuille de route : « JNX42 carrier board for NVIDIA Jetson Orin » (Auvidea) était rangée en Jetson, le mot-clé
    le plus long l'emportant. Le nom placé après « for » désigne la carte d'accueil : c'est la JNX42 d'Auvidea."""
    base, conseille = catalogues
    for cat in (base, conseille):                    # le mot conseillé « carrier » ne l'écarte pas non plus
        v = cat.classer("JNX42 carrier board for NVIDIA Jetson Orin")
        assert v.code == "AVJNX42" and not v.exclu, v
    assert base.classer("Auvidea JNX42").code == "AVJNX42"
    # un accessoire sans modèle à lui : écarté, pas rangé sous la carte d'accueil
    v = base.classer("Aluminium heatsink for NVIDIA Jetson Orin Nano")
    assert v.exclu == "for" and v.code is None
    # sans les exclusions (assistant : « à quoi ressemble ce titre ? »), la carte d'accueil reste retrouvée
    assert base.classer("Aluminium heatsink for NVIDIA Jetson Orin Nano", sans_exclusion=True).code
    # le nom de la carte placé avant « for » : c'est bien le produit
    avant = base.classer("NVIDIA Jetson Orin Nano Developer Kit for robotics")
    assert avant.code and not avant.exclu
