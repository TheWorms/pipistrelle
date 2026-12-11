"""Étape 1 : base, migrations, données de départ, import/export TOML, classement, compte d'administration."""
import json
import os
import sqlite3
import stat
import time
import tomllib

import pytest

from pipistrelle import auth, importer, migrations, settings
from pipistrelle.adapters import Result
from pipistrelle.classify import Catalogue
from pipistrelle.db import DB, parse_price

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "p.db"))


def test_migrations_fresh_database_and_seeds(db):
    assert migrations.version(db.conn) == len(migrations.MIGRATIONS)
    assert db.migrations_appliquees == [1, 2, 3, 4, 5]
    fams = db.q("SELECT * FROM familles ORDER BY rang")
    assert [f["nom"] for f in fams] == ["Raspberry Pi", "Arduino", "ESP32", "Orange Pi", "NVIDIA Jetson", "Radxa"]
    assert [f["active"] for f in fams] == [1, 1, 1, 1, 1, 0] and fams[0]["couleur"] == "#c51a4a"
    mods = db.q("SELECT * FROM modeles ORDER BY rang")
    assert len(mods) == 20 and mods[0]["code"] == "PI5" and json.loads(mods[7]["mots_cles"]) == ["cm5", "compute module 5"]
    assert {m["code"] for m in mods if m["famille"] == "esp"} == {"S3", "C6"}
    assert len(db.q("SELECT * FROM exclusions")) == 17
    assert len(db.q("SELECT * FROM canaux")) == 12 and not any(c["actif"] for c in db.q("SELECT * FROM canaux"))
    assert db.one("SELECT nom FROM regles")["nom"] == "Règle générale"
    assert db.one("SELECT cle FROM flux")["cle"] == "tout"
    assert db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_migrations_are_applied_once_and_upgrade_old_base(tmp_path):
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE listings (id TEXT PRIMARY KEY, vendor TEXT NOT NULL, country TEXT NOT NULL,
          product TEXT NOT NULL, sku TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
          url TEXT NOT NULL, adapter TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}', in_stock INTEGER,
          qty INTEGER, price TEXT, last_checked INTEGER, last_change INTEGER, last_stock INTEGER,
          last_error TEXT, fail_count INTEGER NOT NULL DEFAULT 0, next_check INTEGER NOT NULL DEFAULT 0);
        INSERT INTO listings(id,vendor,country,product,url,adapter,in_stock) VALUES('x','Kubii','FR','PI5','https://k','jsonld',1);
    """)
    c.commit()
    c.close()
    d = DB(path)
    assert d.migrations_appliquees == [1, 2, 3, 4, 5]
    row = d.one("SELECT * FROM listings WHERE id='x'")
    assert row["in_stock"] == 1 and row["suivi"] == 1 and row["source_id"] is None
    d.conn.close()
    again = DB(path)
    assert again.migrations_appliquees == [] and len(again.q("SELECT * FROM familles")) == 6


def test_first_launch_imports_config_once(db):
    cfg_path = os.path.join(ROOT, "config.toml")
    summary = importer.first_launch_import(db, cfg_path)
    assert summary["revendeurs"] == 10
    names = [s["vendor"] for s in db.sources()]
    assert {"Pimoroni", "pi3g (buyzero)", "Kubii", "LDLC", "Gotronic", "Melopero"} <= set(names)
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    assert kubii["adapter"] == "html" and kubii["pages"] == 3 and kubii["currency"] == "EUR" and kubii["actif"] == 1
    gotronic = next(s for s in db.sources() if s["vendor"] == "Gotronic")
    assert len(gotronic["urls"]) == 3
    assert settings.get(db, "scan.intervalle") == 300 and settings.get(db, "scan.alea") == 60
    assert (settings.get(db, "reseau.pause_min"), settings.get(db, "reseau.pause_max")) == (3, 6)
    assert any("Configuration importée" in j["detail"] for j in db.q("SELECT * FROM journal"))
    # pas de second import, même si l'utilisateur a tout supprimé ensuite
    db.x("DELETE FROM sources")
    assert importer.first_launch_import(db, cfg_path) is None and db.sources() == []


def test_first_launch_skips_non_empty_base_and_merges_sources_toml(tmp_path):
    d = DB(str(tmp_path / "a.db"))
    d.sync_sources([{"vendor": "Déjà", "country": "FR", "adapter": "html", "url": "https://deja.example/c"}])
    conf = tmp_path / "config.toml"
    conf.write_text('[[source]]\nvendor = "A"\ncountry = "FR"\nurl = "https://a.example/collections/x"\n')
    assert importer.first_launch_import(d, str(conf)) is None and len(d.sources()) == 1
    e = DB(str(tmp_path / "b.db"))
    (tmp_path / "sources.toml").write_text('[[source]]\nvendor = "B"\ncountry = "DE"\nadapter = "auto"\n'
                                           'url = "https://b.example/"\n')
    assert importer.first_launch_import(e, str(conf))["revendeurs"] == 2
    b = next(s for s in e.sources() if s["vendor"] == "B")
    assert b["currency"] == "EUR" and b["adapter"] == "auto"


def test_legacy_notify_section_becomes_apprise_channels(db):
    data = tomllib.loads("""
[notify]
ntfy_url = "https://ntfy.sh/sujet-essai"
telegram_token = "123:abc"
telegram_chat_id = "42"
webhook_url = "https://discord.com/api/webhooks/1/tok"
products = ["pi5", "cm5"]
countries = ["fr"]
[scan]
flaresolverr_url = "http://fs:8191/v1"
[[source]]
vendor = "The Pi Hut"
country = "UK"
url = "https://thepihut.com/collections/raspberry-pi-boards"
fetch = "flaresolverr"
""")
    out = importer.import_data(db, data)
    assert out["canaux"] == 3
    on = {c["type"]: json.loads(c["champs"]) for c in db.q("SELECT * FROM canaux WHERE actif=1")}
    assert on["ntfy"]["sujet"] == "https://ntfy.sh/sujet-essai" and on["telegram"]["discussion"] == "42"
    assert on["discord"]["webhook"].endswith("/1/tok")
    r = db.one("SELECT * FROM regles")
    assert json.loads(r["modeles"]) == ["PI5", "CM5"] and json.loads(r["pays"]) == ["FR"]
    assert settings.get(db, "flare.url") == "http://fs:8191/v1"
    assert db.sources()[0]["acces"] == "flare" and db.sources()[0]["currency"] == "GBP"


def test_export_toml_round_trip_without_secrets(db, tmp_path):
    importer.first_launch_import(db, os.path.join(ROOT, "config.toml"))
    db.x("UPDATE canaux SET actif=1, champs=? WHERE type='ntfy'",
         (json.dumps({"sujet": "https://ntfy.sh/x", "priorite": "Haute", "jeton": "tk_SECRET"}),))
    db.x("INSERT INTO proxys(nom,type,adresse,utilisateur,mot_de_passe,pays) VALUES('NL','SOCKS5','nl.example:1080',"
         "'moi','MOTDEPASSE','NL')")
    db.x("UPDATE familles SET couleur='#123456' WHERE cle='ard'")
    db.x("INSERT INTO flux(nom,cle,modeles,pays) VALUES('Pi 5 en France','pi5-fr','[\"PI5\"]','[\"FR\"]')")
    settings.put(db, "affichage.devise", "GBP")
    text = importer.export_toml(db)
    assert "tk_SECRET" not in text and "MOTDEPASSE" not in text
    data = tomllib.loads(text)
    assert len(data["famille"]) == 6 and data["famille"][1]["couleur"] == "#123456"
    assert data["famille"][0]["modele"][0] == {"code": "PI5", "nom": "Pi 5", "mots_cles": ["raspberry pi 5"],
                                               "actif": True}
    assert len(data["source"]) == 10 and data["reglages"]["affichage"]["devise"] == "GBP"
    other = DB(str(tmp_path / "copie.db"))
    other.x("DELETE FROM modeles")
    importer.import_text(other, text)
    assert len(other.sources()) == 10 and len(other.q("SELECT * FROM modeles")) == 20
    assert settings.get(other, "affichage.devise") == "GBP"
    assert other.one("SELECT * FROM proxys")["mot_de_passe"] == ""
    assert other.one("SELECT * FROM flux WHERE cle='pi5-fr'")["nom"] == "Pi 5 en France"
    ntfy = json.loads(other.one("SELECT champs FROM canaux WHERE type='ntfy'")["champs"])
    assert ntfy == {"sujet": "https://ntfy.sh/x", "priorite": "Haute"}
    with pytest.raises(ValueError):
        importer.import_text(other, "pas du = = toml")


def test_catalogue_from_base_follows_mockup_rule(db):
    cat = Catalogue.depuis_base(db)
    assert cat.classer("Arduino UNO R4 WiFi ABX00087").code == "UNOR4"
    assert cat.classer("Raspberry Pi 500+").code == "PI500"            # le mot-clé le plus long l'emporte
    assert cat.classer("Raspberry Pi Zero 2 W").code == "PIZERO2"
    v = cat.classer("Kit Arduino Uno R4 Starter")
    assert v.code is None and v.exclu == "kit" and v.etat == "x"
    assert cat.classer("Starter kits Raspberry Pi 5").etat == "x"       # pluriel d'un mot d'exclusion
    assert cat.classer("Radxa ROCK 5B+").etat == "?"                    # famille Radxa masquée au départ
    assert cat.classer("Seeed XIAO ESP32-C6").code == "C6"
    assert cat.classer("Raspberry Pi 5, what else").code == "PI5"       # « hat » seulement en mot entier
    # le cache suit les modifications du catalogue
    db.x("UPDATE familles SET active=1 WHERE cle='rad'")
    db.toucher_catalogue()
    assert Catalogue.depuis_base(db).classer("Radxa ROCK 5B+").code == "ROCK5"
    db.x("UPDATE modeles SET actif=0 WHERE code='PI500'")
    db.x("INSERT INTO exclusions(mot) VALUES('nvme')")
    db.toucher_catalogue()
    cat = Catalogue.depuis_base(db)
    # Pi 500 désactivé : « Raspberry Pi 500+ » est à classer (avant la 1.12.4, « pi 5 » trouvé dans « pi 500 »
    # le rangeait en Pi 5)
    assert cat.classer("Raspberry Pi 500+").etat == "?" and cat.classer("NVMe Base for Raspberry Pi 5").etat == "x"


def test_developer_kits_and_keywords_holding_an_excluded_word():
    cat = Catalogue([("ORIN", ["orin nano"]), ("GROVEAI", ["grove ai hat"]), ("S3", ["esp32-s3"]),
                     ("THING", ["thing plus esp32"]), ("PI5", ["raspberry pi 5"])], ["kit", "hat", "case", "starter"])
    assert cat.classer("NVIDIA Jetson Orin Nano Super Developer Kit").code == "ORIN"     # la carte, pas un lot
    assert cat.classer("ESP32-S3-DevKitC-1 Development Kit").code == "S3"
    assert cat.classer("Jetson Orin Nano Developer Kit + Case").etat == "x"              # un vrai lot
    assert cat.classer("Raspberry Pi 5 Starter Kit").etat == "x"
    assert cat.classer("Seeed Grove AI HAT for Edge Computing").code == "GROVEAI"        # « hat » dans le mot-clé
    assert cat.classer("Raspberry Pi 5 PoE HAT").etat == "x"
    assert cat.classer("SparkFun Thing Plus - ESP32 WROOM").code == "THING"              # « - » entre deux mots
    modules = Catalogue([("AGX", ["agx orin 32gb"]), ("PICO", ["raspberry pi pico"]), ("LPMU", ["lattepanda mu"])], ["module"])
    assert modules.classer("NVIDIA Jetson AGX Orin 32GB Compute Module").code == "AGX"          # la carte
    assert modules.classer("LattePanda Mu - A Micro x86 Compute Module (N100)").code == "LPMU"
    assert modules.classer("2-Channel RS232 Module for Raspberry Pi Pico").etat == "x"          # un module d'extension
    marque = Catalogue([("PI5", ["raspberry pi 5"])], ["raspberry"])
    assert marque.classer("Raspberry Pi 5").etat == "x"            # mot exclu en tête du mot-clé : toujours écarté


def test_settings_defaults_and_checks(db):
    assert settings.get(db, "affichage.devise") == "EUR" and settings.get(db, "reseau.echelle")[0] == "direct"
    settings.put(db, "reseau.echelle", ["vpn", "direct", "flare", "proxy"])
    assert settings.get(db, "reseau.echelle") == ["vpn", "direct", "flare", "proxy"]
    for key, bad in [("reseau.echelle", ["direct"]), ("affichage.devise", "XYZ"), ("scan.intervalle", 10),
                     ("reseau.cookies", "oui"), ("inconnu.cle", 1), ("taux.manuels", {"GBP": -1})]:
        with pytest.raises(ValueError):
            settings.put(db, key, bad)
    with pytest.raises(ValueError):                 # rien n'est écrit si une valeur est refusée
        settings.put_many(db, {"affichage.devise": "USD", "scan.intervalle": 5})
    assert settings.get(db, "affichage.devise") == "EUR"


def test_admin_account_created_once_with_pbkdf2(db, tmp_path):
    assert auth.ensure_admin(db, None, None) is False
    assert auth.ensure_admin(db, "admin", "un-long-secret") is True
    assert db.one("SELECT hash FROM admin")["hash"].startswith("pbkdf2:sha256:")
    assert auth.ensure_admin(db, "autre", "autre-secret") is True and auth.admin_user(db) == "admin"
    assert auth.check_login(db, "admin", "un-long-secret") and not auth.check_login(db, "admin", "faux")
    assert not auth.check_login(db, "autre", "un-long-secret")
    with pytest.raises(ValueError):
        auth.set_admin(db, "admin", "court")
    k1 = auth.secret_key(str(tmp_path / "data"))
    assert len(k1) == 64 and auth.secret_key(str(tmp_path / "data")) == k1
    mode = stat.S_IMODE(os.stat(tmp_path / "data" / "secret_key").st_mode)
    assert mode == 0o600


def test_parse_price():
    assert parse_price("76.00 GBP") == (76.0, "GBP")
    assert parse_price("99,90 € TTC") == (99.9, "EUR")
    assert parse_price("1 299,00 €") == (1299.0, "EUR")
    assert parse_price("1,299.00 USD") == (1299.0, "USD")
    assert parse_price("$5.00") == (5.0, "USD")
    assert parse_price("12.5", "CHF") == (12.5, "CHF")
    assert parse_price(None) is None and parse_price("gratuit") is None


def test_price_drop_is_reported(db):
    db.sync_listings([{"vendor": "K", "country": "FR", "product": "PI5", "sku": "", "description": "Pi 5",
                       "url": "https://k/p", "adapter": "jsonld"}])
    lid = db.own_listings()[0]["id"]
    now = int(time.time())
    db.record(lid, Result(in_stock=True, price="100.00 EUR"), now, now)
    assert db.record(lid, Result(in_stock=True, price="97.00 EUR"), now, now) is None      # -3 % : rien
    ev = db.record(lid, Result(in_stock=True, price="90.00 EUR"), now, now)
    assert ev["type"] == "price_drop" and ev["old_price"] == "97.00 EUR" and ev["price"] == "90.00 EUR"
    assert db.one("SELECT COUNT(*) AS n FROM events")["n"] == 1      # la baisse n'est pas un évènement de stock
