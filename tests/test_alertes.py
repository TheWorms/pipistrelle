"""Étape 4 : canaux Apprise, règles d'alerte, regroupement, silence, taux BCE et flux RSS (sans Internet)."""
import json
import time

import apprise
import feedparser
import pytest

from aide import R
from pipistrelle import alerts, rates, settings
from pipistrelle.adapters import Result
from pipistrelle.alerts import Alertes, apprise_url
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.publique import compte_flux, fiches, rss
from pipistrelle.scanner import Scanner

ECB = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
 <gesmes:subject>Reference rates</gesmes:subject>
 <Cube><Cube time='2026-12-09'><Cube currency='USD' rate='1.0800'/><Cube currency='GBP' rate='0.8500'/>
 <Cube currency='CHF' rate='0.9400'/></Cube></Cube></gesmes:Envelope>"""


@pytest.fixture
def db(tmp_path):
    d = DB(str(tmp_path / "al.db"))
    d.x("INSERT INTO taux(devise,taux,date,maj) VALUES('GBP',0.85,'2026-12-09',?),('USD',1.08,'2026-12-09',?)",
        (int(time.time()), int(time.time())))
    return d


# --------------------------------------------------------------------------- canaux
@pytest.mark.parametrize("kind,champs,attendu", [
    ("telegram", {"jeton": "123456:ABC", "discussion": "42"}, "tgram://123456:ABC/42"),
    ("discord", {"webhook": "https://discord.com/api/webhooks/111/tokXYZ"}, "discord://111/tokXYZ"),
    ("slack", {"webhook": "https://hooks.slack.com/services/T0/B0/XX"}, "slack://T0/B0/XX"),
    ("ntfy", {"sujet": "https://ntfy.sh/mon-sujet", "priorite": "Haute"}, "ntfys://ntfy.sh/mon-sujet?priority=high"),
    ("ntfy", {"sujet": "http://ntfy.lan:8080/rpi", "priorite": "basse", "jeton": "tk"},
     "ntfy://ntfy.lan:8080/rpi?priority=low&token=tk"),
    ("gotify", {"serveur": "https://gotify.lan", "jeton": "Axx"}, "gotifys://gotify.lan/Axx"),
    ("pushover", {"utilisateur": "ukey", "jeton": "atok"}, "pover://ukey@atok"),
    ("bluesky", {"identifiant": "@pipi.bsky.social", "mot_de_passe": "abcd-efgh"}, "bsky://pipi.bsky.social@abcd-efgh"),
    ("mastodon", {"instance": "https://mastodon.social", "jeton": "t", "destinataire": "pseudo"},
     "mastodons://t@mastodon.social/%40pseudo"),
    ("matrix", {"serveur": "https://matrix.org", "salon": "!rpi:matrix.org", "utilisateur": "pipi",
                "mot_de_passe": "s3cret"}, "matrixs://pipi:s3cret@matrix.org/%21rpi%3Amatrix.org"),
    ("webhook", {"url": "https://n8n.lan/webhook/rpi", "format": "JSON"}, "jsons://n8n.lan/webhook/rpi"),
    ("webhook", {"url": "http://n8n.lan:5678/hook", "format": "XML"}, "xml://n8n.lan:5678/hook"),
    ("homeassistant", {"url": "http://homeassistant.lan:8123", "jeton": "ey.J"}, "hassio://homeassistant.lan:8123/ey.J"),
])
def test_apprise_urls_are_built_and_accepted(kind, champs, attendu):
    url = apprise_url(kind, champs)
    assert url == attendu
    assert apprise.Apprise.instantiate(url) is not None, url


def test_email_url_and_missing_fields():
    url = apprise_url("courriel", {"serveur": "smtp.exemple.fr:465", "utilisateur": "moi@exemple.fr",
                                   "mot_de_passe": "p@ss word", "destinataire": "toi@exemple.fr"})
    assert url.startswith("mailtos://moi%40exemple.fr:p%40ss%20word@smtp.exemple.fr:465?") and "mode=ssl" in url
    assert apprise.Apprise.instantiate(url) is not None
    assert "mode=starttls" in apprise_url("courriel", {"serveur": "smtp.x.fr", "destinataire": "a@exemple.fr"})
    with pytest.raises(ValueError, match="jeton"):
        apprise_url("telegram", {"discussion": "1"})
    with pytest.raises(ValueError, match="Discord"):
        apprise_url("discord", {"webhook": "https://exemple.fr/pas-un-webhook"})
    assert "click=https%3A%2F%2Fk%2Fp" in apprise_url("ntfy", {"sujet": "https://ntfy.sh/s"}, click="https://k/p")


def test_secrets_are_masked_and_kept():
    champs = {"jeton": "123:ABC", "discussion": "42"}
    assert alerts.public_fields("telegram", champs) == {"jeton": {"defini": True}, "discussion": "42"}
    merged = alerts.merge_fields("telegram", champs, {"jeton": "", "discussion": "43", "pirate": "x"})
    assert merged == {"jeton": "123:ABC", "discussion": "43"}


# ---------------------------------------------------------------------------- moteur
class Boite:
    def __init__(self, panne=None):
        self.msgs, self.panne = [], panne

    def __call__(self, kind, champs, titre, corps, lien):
        if kind == self.panne:
            raise RuntimeError("service en panne")
        self.msgs.append((kind, titre, corps, lien))


def fiche(**kw):
    base = {"vendor": "Pimoroni", "country": "UK", "product": "PI5", "description": "Raspberry Pi 5 (8GB RAM)",
            "url": "https://shop.pimoroni.com/products/pi5", "source_id": "pim", "currency": "GBP"}
    return {**base, **kw}


def engine(db, boite, clock):
    db.x("UPDATE canaux SET actif=1, champs=? WHERE type='ntfy'", (json.dumps({"sujet": "https://ntfy.sh/x"}),))
    return Alertes(db, envoyer=boite, now=lambda: clock[0], heure=lambda: clock[1])


def test_rules_message_and_grouping(db):
    boite, clock = Boite(), [1_000_000, 14]
    al = engine(db, boite, clock)
    ev = {"type": "in_stock", "initial": False, "nouveau": False, "price": "76.00 GBP", "qty": 4}
    al.notify(fiche(), ev)
    assert boite.msgs == [("ntfy", "🟢 Raspberry Pi 5 (8GB RAM) en stock chez Pimoroni (UK)",
                           "89,41 € (76,00 £) · 4 pièces\nhttps://shop.pimoroni.com/products/pi5",
                           "https://shop.pimoroni.com/products/pi5")]
    assert "envoyé sur ntfy" in db.one("SELECT detail FROM journal WHERE type='alerte'")["detail"]
    # deux autres alertes du même revendeur dans les 10 minutes : regroupées
    clock[0] += 60
    al.notify(fiche(description="Raspberry Pi 4 (4GB RAM)", product="PI4"), {**ev, "price": "50.00 GBP"})
    al.notify(fiche(description="Raspberry Pi Zero 2 W", product="PIZERO2"), {**ev, "nouveau": True})
    assert len(boite.msgs) == 1 and al.tick() == 0
    clock[0] += 600
    assert al.tick() == 1
    titre, corps = boite.msgs[-1][1], boite.msgs[-1][2]
    assert titre == "🟢 2 alertes chez Pimoroni" and "Nouveau : Raspberry Pi Zero 2 W" in corps
    assert db.one("SELECT COUNT(*) AS n FROM alertes_attente")["n"] == 0
    # autre revendeur : envoyé tout de suite
    al.notify(fiche(vendor="Kubii", country="FR", source_id="kub", currency="EUR"), {**ev, "price": "95.40 EUR"})
    assert boite.msgs[-1][2].startswith("95,40 € · 4 pièces")


def test_rule_filters_events_silence_and_initial(db):
    boite, clock = Boite(), [1_000_000, 14]
    al = engine(db, boite, clock)
    rid = db.one("SELECT id FROM regles")["id"]
    db.x("UPDATE regles SET modeles=?, pays=?, prix_max=100, regroupement=0 WHERE id=?",
         (json.dumps(["PI5", "CM5"]), json.dumps(["FR", "UK"]), rid))
    ev = {"type": "in_stock", "initial": False, "nouveau": False, "price": "76.00 GBP"}
    al.notify(fiche(product="PI4"), ev)                                      # modèle hors règle
    al.notify(fiche(country="DE"), ev)                                       # pays hors règle
    al.notify(fiche(), {**ev, "price": "90.00 GBP"})                         # 105,88 € > 100 €
    al.notify(fiche(), {**ev, "initial": True})                              # premier passage
    al.notify(fiche(), {"type": "out_of_stock", "initial": False})
    al.notify(fiche(), {"type": "price_drop", "price": "70.00 GBP", "old_price": "76.00 GBP"})  # non coché
    assert boite.msgs == []
    db.x("UPDATE regles SET evenements=? WHERE id=?", (json.dumps(["retour_stock", "baisse_prix"]), rid))
    al.notify(fiche(), {"type": "price_drop", "price": "70.00 GBP", "old_price": "76.00 GBP"})
    assert boite.msgs[-1][1] == "🔻 Raspberry Pi 5 (8GB RAM) : baisse de prix chez Pimoroni (UK)"
    assert boite.msgs[-1][2].startswith("89,41 € → 82,35 € (70,00 £)")
    # silence de 23 h à 7 h, sauf Pi 5
    db.x("UPDATE regles SET silence_debut=23, silence_fin=7, silence_sauf=?, modeles='[]' WHERE id=?",
         (json.dumps(["PI5"]), rid))
    clock[1] = 2
    n = len(boite.msgs)
    al.notify(fiche(product="CM5", description="CM5"), ev)
    assert len(boite.msgs) == n and "heures de silence" in db.one(
        "SELECT detail FROM journal ORDER BY id DESC")["detail"]
    al.notify(fiche(), ev)
    assert len(boite.msgs) == n + 1


def test_vendor_events_channel_failure_and_test_button(db):
    boite = Boite(panne="telegram")
    clock = [1_000_000, 12]
    al = engine(db, boite, clock)
    db.x("UPDATE canaux SET actif=1, champs=? WHERE type='telegram'", (json.dumps({"jeton": "1:a", "discussion": "2"}),))
    al.revendeur("echec_1h", {"vendor": "LDLC", "id": "ldlc", "url": "https://ldlc"}, "HTTP 403")
    assert boite.msgs[-1][1] == "🔴 LDLC en échec depuis 1 h"
    tg = db.one("SELECT * FROM canaux WHERE type='telegram'")
    assert "service en panne" in tg["derniere_erreur"]
    assert "échec sur Telegram" in db.one("SELECT detail FROM journal ORDER BY id DESC")["detail"]
    rid = db.one("SELECT id FROM regles")["id"]
    db.x("UPDATE regles SET evenements='[\"retour_stock\"]' WHERE id=?", (rid,))
    al.revendeur("acces_repare", {"vendor": "LDLC", "id": "ldlc"}, "Direct : 403 → VPN : OK")
    assert len(boite.msgs) == 1                                              # évènement non coché
    ntfy = db.one("SELECT id FROM canaux WHERE type='ntfy'")["id"]
    assert al.tester(ntfy) == {"ok": True} and "Message de test de Pipistrelle (ntfy)" in boite.msgs[-1][2]
    assert al.tester(tg["id"])["ok"] is False
    assert db.one("SELECT dernier_test FROM canaux WHERE id=?", (ntfy,))["dernier_test"] == 1_000_000


def test_scanner_feeds_alert_engine(db, tmp_path):
    boite, clock = Boite(), [time.time(), 12]
    al = engine(db, boite, clock)
    cfg = load_config(None)
    cfg["scan"]["host_delay"] = 0
    db.sync_sources([{"vendor": "Shop", "country": "UK", "adapter": "shopify_collection",
                      "url": "https://s.example/collections/c", "currency": "GBP"}])
    cat = {"products": [{"title": "Raspberry Pi 5", "handle": "p", "variants": [
        {"id": 1, "title": "Default Title", "price": "76.00", "available": False}]}]}
    sc = Scanner(cfg, db, al, http=lambda u: R(200, json.dumps(cat)) if "products.json" in u else R(404))
    sc.scan_once()
    cat["products"][0]["variants"][0]["available"] = True
    sc.scan_once()
    assert boite.msgs and "Raspberry Pi 5 en stock chez Shop (UK)" in boite.msgs[-1][1]
    j = [r["detail"] for r in db.q("SELECT detail FROM journal WHERE type='stock'")]
    assert j == ["Raspberry Pi 5 en stock à 76,00 £"]


# ----------------------------------------------------------------------------- taux
def test_ecb_rates_refresh_fallback_and_format(db):
    date, r = rates.parse_ecb(ECB)
    assert date == "2026-12-09" and r == {"USD": 1.08, "GBP": 0.85, "CHF": 0.94}
    calls = []
    assert rates.refresh(db, fetch=lambda u: calls.append(u) or R(200, ECB), force=True)
    assert calls == [rates.ECB_URL] and rates.taux(db)["CHF"] == 0.94
    assert not rates.refresh(db, fetch=lambda u: calls.append(u) or R(200, ECB))          # déjà lu aujourd'hui
    assert len(calls) == 1
    assert not rates.refresh(db, fetch=lambda u: R(503), now=time.time() + 86400)
    assert "Taux de la BCE non relus" in db.one("SELECT detail FROM journal")["detail"]
    assert rates.taux(db)["GBP"] == 0.85                                                 # ancien cache gardé
    settings.put(db, "taux.source", "manuel")
    settings.put(db, "taux.manuels", {"GBP": 0.9, "USD": 1.1, "CHF": 0.95})
    assert rates.taux(db) == {"EUR": 1.0, "GBP": 0.9, "USD": 1.1, "CHF": 0.95}
    assert round(rates.convertir(76, "GBP", "EUR", rates.taux(db)), 2) == 84.44
    assert rates.convertir(10, "XXX", "EUR", rates.taux(db)) is None
    assert rates.formater(1234.5, "EUR") == "1 234,50 €" and rates.formater(76, "GBP") == "76,00 £"


# ------------------------------------------------------------------------------- RSS
def remplir(db):
    db.sync_sources([{"vendor": "Kubii", "country": "FR", "adapter": "html", "url": "https://k.example/c",
                      "currency": "EUR"},
                     {"vendor": "Pimoroni", "country": "UK", "adapter": "shopify_collection",
                      "url": "https://p.example/collections/c", "currency": "GBP"}])
    ids = {s["vendor"]: s["id"] for s in db.sources()}
    now = int(time.time())
    for vendor, product, desc, price in (("Kubii", "PI5", "Raspberry Pi 5 - 8 Go", "95.40 EUR"),
                                         ("Pimoroni", "PI5", "Raspberry Pi 5 (8GB RAM)", "76.00 GBP"),
                                         ("Pimoroni", "CM5", "CM5 4GB <Lite> & co", "58.00 GBP")):
        l = {"vendor": vendor, "country": "FR" if vendor == "Kubii" else "UK", "product": product, "sku": "SC1",
             "description": desc, "url": f"https://{vendor.lower()}.example/{product}", "adapter": "x"}
        db.upsert_discovered(ids[vendor], l, Result(in_stock=False, price=price), now, first_scan=True)
        db.upsert_discovered(ids[vendor], l, Result(in_stock=True, price=price), now + 60, first_scan=False)
    return ids


def test_named_rss_feeds_are_valid_and_filtered(db):
    ids = remplir(db)
    db.x("INSERT INTO flux(nom,cle,modeles,pays) VALUES('Pi 5 en France','pi5-fr','[\"PI5\"]','[\"FR\"]')")
    tout = db.one("SELECT * FROM flux WHERE cle='tout'")
    xml = rss(db, tout, "https://pipistrelle.example.org/")
    d = feedparser.parse(xml)
    assert not d.bozo and d.version == "rss20" and len(d.entries) == 3
    assert d.feed.title == "Pipistrelle : Tout" and d.feed.link == "https://pipistrelle.example.org/"
    e = {x.title: x for x in d.entries}
    assert "Raspberry Pi 5 (8GB RAM) en stock chez Pimoroni (UK)" in e
    assert "Prix : 89,41 € (76,00 £)" in e["Raspberry Pi 5 (8GB RAM) en stock chez Pimoroni (UK)"].description
    assert "CM5 4GB <Lite> & co en stock chez Pimoroni (UK)" in e               # échappé puis relu tel quel
    fr = db.one("SELECT * FROM flux WHERE cle='pi5-fr'")
    d = feedparser.parse(rss(db, fr, "https://pipistrelle.example.org"))
    assert [x.title for x in d.entries] == ["Raspberry Pi 5 - 8 Go en stock chez Kubii (FR)"]
    assert compte_flux(db, tout) == 3 and compte_flux(db, fr) == 1
    # fiche non suivie, revendeur désactivé ou famille masquée : hors flux et hors vue publique
    db.x("UPDATE sources SET actif=0 WHERE id=?", (ids["Kubii"],))
    assert compte_flux(db, fr) == 0 and len(feedparser.parse(rss(db, fr, "https://x")).entries) == 0
    db.x("UPDATE listings SET suivi=0 WHERE product='CM5'")
    assert {f["modele"] for f in fiches(db)} == {"PI5"}
    settings.put(db, "affichage.devise", "GBP")
    pim = next(f for f in fiches(db) if f["revendeur_nom"] == "Pimoroni")
    assert pim["prix_converti"] == 76.0 and pim["devise"] == "GBP" and pim["stock"]
