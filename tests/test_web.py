"""Étape 5 : API publique et d'administration, session, CSRF, vue protégée, mandataire HTTPS, page."""
import json
import re
import time

import pytest

from aide import R, Net, reseau, sans_pause
from pipistrelle import auth, importer, settings
from pipistrelle.adapters import Result
from pipistrelle.alerts import Alertes
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.scanner import Scanner
from pipistrelle.web import create_app

ROOT = __file__.rsplit("/tests/", 1)[0]
MDP = "un-mot-de-passe-long"


class Client:
    """Client de test qui garde le jeton CSRF comme le fait l'interface."""

    def __init__(self, app):
        self.c = app.test_client()
        self.csrf = self.c.get("/api/session").get_json()["csrf"]

    def get(self, path, **kw):
        return self.c.get(path, **kw)

    def send(self, method, path, body=None, csrf=True):
        headers = {"X-CSRF-Token": self.csrf} if csrf else {}
        return self.c.open(path, method=method, json=body if body is not None else {}, headers=headers)

    def login(self, user="admin", pwd=MDP):
        r = self.send("POST", "/api/connexion", {"utilisateur": user, "mot_de_passe": pwd})
        if r.status_code == 200:
            self.csrf = r.get_json()["csrf"]
        return r


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPISTRELLE_PUBLIC_URL", raising=False)
    monkeypatch.delenv("PIPISTRELLE_PROXY_FIX", raising=False)
    db = DB(str(tmp_path / "w.db"))
    sans_pause(db)
    importer.first_launch_import(db, f"{ROOT}/config.toml")
    auth.ensure_admin(db, "admin", MDP)
    net = Net()
    rs = reseau(db, net)
    cfg = load_config(None)
    cfg["scan"]["host_delay"] = 0
    sent = []
    alertes = Alertes(db, envoyer=lambda *a: sent.append(a))
    sc = Scanner(cfg, db, alertes, reseau=rs)
    rs.R = sc.R
    app = create_app(cfg, db, scanner=sc, reseau=rs, alertes=alertes, data_dir=str(tmp_path / "data"))
    return db, net, app, sent


def remplir(db):
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    pim = next(s for s in db.sources() if s["vendor"] == "Pimoroni")
    now = int(time.time())
    db.x("INSERT INTO taux(devise,taux,date,maj) VALUES('GBP',0.85,'2026-12-09',?)", (now,))
    for src, prod, desc, prix, st in ((kubii, "PI5", "Raspberry Pi 5 - 8 Go <script>", "95.40 EUR", True),
                                      (pim, "PI5", "Raspberry Pi 5 (8GB RAM)", "76.00 GBP", True),
                                      (pim, "UNOR4", "Arduino Uno R4 Minima", "18.00 GBP", False)):
        l = {"vendor": src["vendor"], "country": src["country"], "product": prod, "sku": "SC1112", "description": desc,
             "url": f"https://{src['vendor'].lower()}.example/{prod}", "adapter": "x"}
        db.upsert_discovered(src["id"], l, Result(in_stock=False, price=prix), now - 600, first_scan=True)
        db.upsert_discovered(src["id"], l, Result(in_stock=st, price=prix), now, first_scan=False)
    return kubii, pim


# ------------------------------------------------------------------------------ page et public
def test_page_and_public_api(env):
    db, net, app, _ = env
    remplir(db)
    c = Client(app)
    page = c.get("/")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and 'src="/static/app.js' in html and "<script>" not in html   # aucun script en ligne
    for txt in ("Cartes en stock", "Ajouter un revendeur", "Réseau et accès", "Cartes suivies", "Quand prévenir",
                "Échelle d'accès par défaut", "Sauvegarde de la configuration"):
        assert txt in html
    csp = page.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and page.headers["X-Frame-Options"] == "DENY"
    d = c.get("/api/fiches").get_json()
    assert len(d["revendeurs"]) == 10 and d["devise"]["devise"] == "EUR"
    pim = next(f for f in d["fiches"] if f["revendeur_nom"] == "Pimoroni" and f["modele"] == "PI5")
    assert pim["prix_converti"] == pytest.approx(89.41, abs=0.01) and pim["devise"] == "GBP" and pim["stock"]
    assert any(f["description"] == "Raspberry Pi 5 - 8 Go <script>" for f in d["fiches"])   # donnée brute, échappée par l'interface
    assert {f["cle"] for f in c.get("/api/familles").get_json()} == {"rpi", "ard", "esp", "opi", "jet"}
    assert c.get("/api/devise").get_json()["taux"]["GBP"] == 0.85
    flux = c.get("/api/flux").get_json()
    assert flux[0]["cle"] == "tout" and flux[0]["url"] == "http://localhost/flux/tout.xml" and flux[0]["en_stock"] == 2
    rss = c.get("/flux/tout.xml")
    assert rss.status_code == 200 and rss.mimetype == "application/rss+xml" and "Pipistrelle : Tout" in rss.get_data(as_text=True)
    assert c.get("/flux/inconnu.xml").status_code == 404
    e = c.get("/api/etat").get_json()
    assert e["scanner"] in (True, False) and "prochain" in e
    assert c.get("/health").get_json()["ok"] is True


def test_admin_requires_session_and_csrf(env):
    db, net, app, _ = env
    c = Client(app)
    assert c.get("/api/admin/revendeurs").status_code == 401
    assert c.send("PATCH", "/api/admin/reglages", {"affichage.devise": "GBP"}).status_code == 401
    assert c.send("POST", "/api/connexion", {"utilisateur": "admin", "mot_de_passe": MDP}, csrf=False).status_code == 403
    assert c.login(pwd="faux").status_code == 401
    assert c.login().status_code == 200
    assert c.get("/api/admin/revendeurs").status_code == 200
    r = c.send("PATCH", "/api/admin/reglages", {"affichage.devise": "GBP"}, csrf=False)
    assert r.status_code == 403 and "CSRF" in r.get_json()["erreur"]
    assert c.send("PATCH", "/api/admin/reglages", {"affichage.devise": "GBP"}).status_code == 200
    assert settings.get(db, "affichage.devise") == "GBP"
    s = c.get("/api/session").get_json()
    assert s["connecte"] and s["utilisateur"] == "admin"
    assert c.send("POST", "/api/deconnexion").status_code == 200
    assert c.get("/api/admin/revendeurs").status_code == 401


def test_login_attempts_are_limited(env):
    db, net, app, _ = env
    c = Client(app)
    for _ in range(5):
        assert c.login(pwd="faux").status_code == 401
    assert c.login().status_code == 429
    assert db.one("SELECT COUNT(*) AS n FROM journal WHERE detail LIKE 'Connexion refusée%'")["n"] == 5


def test_protected_public_view(env):
    db, net, app, _ = env
    settings.put(db, "acces.vue_publique", "protegee")
    c = Client(app)
    assert c.get("/api/fiches").status_code == 401 and c.get("/api/listings").status_code == 401
    assert c.get("/").status_code == 200 and c.get("/health").status_code == 200
    assert c.get("/flux/tout.xml").status_code == 200          # les lecteurs RSS ne se connectent pas
    c.login()
    assert c.get("/api/fiches").status_code == 200


def test_reverse_proxy_https_and_public_url(env, monkeypatch, tmp_path):
    db, net, app, _ = env
    c = Client(app)
    r = c.c.get("/api/session")
    assert "Secure" not in r.headers.get("Set-Cookie", "")
    monkeypatch.setenv("PIPISTRELLE_PROXY_FIX", "1")
    monkeypatch.setenv("PIPISTRELLE_PUBLIC_URL", "https://pipistrelle.example.org")
    app2 = create_app(load_config(None), db, data_dir=str(tmp_path / "data"))
    c2 = app2.test_client()
    r = c2.get("/api/session", headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.168.1.10"})
    assert "Secure" in r.headers["Set-Cookie"] and "HttpOnly" in r.headers["Set-Cookie"]
    assert c2.get("/api/flux").get_json()[0]["url"] == "https://pipistrelle.example.org/flux/tout.xml"
    assert "https://pipistrelle.example.org/flux/tout.xml" in c2.get("/flux/tout.xml").get_data(as_text=True)
    csrf = r.get_json()["csrf"]
    for _ in range(5):
        c2.post("/api/connexion", json={"utilisateur": "x", "mot_de_passe": "y"}, headers={
            "X-CSRF-Token": csrf, "X-Forwarded-For": "192.168.1.10"})
    j = db.one("SELECT detail FROM journal WHERE detail LIKE 'Connexion refusée%' ORDER BY id DESC")
    assert j["detail"] == "Connexion refusée depuis 192.168.1.10"          # vraie adresse du client


# ----------------------------------------------------------------------------- administration
def test_vendors_screen_patch_read_delete(env):
    db, net, app, _ = env
    kubii, pim = remplir(db)
    c = Client(app)
    c.login()
    d = c.get("/api/admin/revendeurs").get_json()
    assert len(d["revendeurs"]) == 10 and d["methodes"]["shopify_collection"] == "Catalogue Shopify"
    v = next(x for x in d["revendeurs"] if x["id"] == kubii["id"])
    assert v["methode"] == "Pages HTML" and v["fiches"] == 1 and v["en_stock"] == 1 and v["intervalle"] == 5
    r = c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"actif": False, "intervalle": 15, "familles": ["rpi"],
                                                                 "acces": "vpn", "reparer": False, "alertes": "jamais",
                                                                 "devise": "EUR", "nom": "Kubii FR"})
    v = r.get_json()
    assert not v["actif"] and v["intervalle"] == 15 and v["familles"] == ["rpi"] and v["acces"] == "vpn"
    assert not v["reparer"] and v["alertes"] == "jamais" and v["nom"] == "Kubii FR"
    assert db.one("SELECT vendor FROM listings WHERE source_id=?", (kubii["id"],))["vendor"] == "Kubii FR"
    assert c.get("/api/fiches").get_json()["fiches"][0]["revendeur_nom"] != "Kubii FR"    # inactif : hors vue publique
    assert c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"intervalle": 1}).status_code == 400
    assert c.send("PATCH", "/api/admin/revendeurs/inconnu", {"actif": True}).status_code == 404
    # lecture manuelle en tâche de fond (réseau simulé)
    pim_json = pim["url"] + "/products.json?limit=250&page=1"
    net.add("direct", pim_json, R(200, json.dumps({"products": [{"title": "Raspberry Pi 5", "handle": "p5", "variants": [
        {"id": 1, "title": "Default Title", "price": "76.00", "available": True}]}]})))
    tid = c.send("POST", f"/api/admin/revendeurs/{pim['id']}/lire").get_json()["tache"]
    for _ in range(100):
        t = c.get(f"/api/admin/taches/{tid}").get_json()
        if t["statut"] != "en_cours":
            break
        time.sleep(0.05)
    assert t["statut"] == "fini" and t["resultat"] == {"fiches": 1, "resultat": "direct"}
    v = c.get(f"/api/admin/revendeurs/{pim['id']}").get_json()
    assert v["historique"] == "o" and v["score"] == 100 and "Lecture manuelle via Direct" in v["journal"][0]["detail"]
    # tester tous : la progression revendeur par revendeur est publiée dans la tâche
    for s in db.sources():
        if s["id"] != pim["id"]:
            db.x("UPDATE sources SET actif=0 WHERE id=?", (s["id"],))
    db.x("UPDATE sources SET actif=1 WHERE id=?", (kubii["id"],))                 # Kubii : site injoignable (404)
    tid = c.send("POST", "/api/admin/revendeurs/tester").get_json()["tache"]
    for _ in range(300):
        t = c.get(f"/api/admin/taches/{tid}").get_json()
        if t["statut"] != "en_cours":
            break
        time.sleep(0.05)
    assert t["statut"] == "fini" and t["progression"]["total"] == 2 and t["progression"]["en_cours"] is None
    faits = t["progression"]["faits"]
    assert faits[pim["id"]]["resultat"] == "direct" and faits[kubii["id"]]["resultat"] == "echec"
    assert t["resultat"]["direct"] == 1 and t["resultat"]["echec"] == 1
    assert c.send("DELETE", f"/api/admin/revendeurs/{pim['id']}").status_code == 200
    assert db.one("SELECT COUNT(*) AS n FROM listings WHERE source_id=?", (pim["id"],))["n"] == 0


def test_catalogue_screen(env):
    db, net, app, _ = env
    c = Client(app)
    c.login()
    cle = c.send("POST", "/api/admin/familles", {"nom": "Seeed XIAO", "couleur": "#7a4fd6"}).get_json()["cle"]
    assert cle == "seeedxiao"
    assert c.send("POST", "/api/admin/modeles", {"nom": "XIAO ESP32-C6", "code": "xiao-c6", "famille": cle,
                                                 "mots_cles": "xiao esp32-c6, xiao esp32c6"}).get_json()["code"] == "XIAOC6"
    r = c.send("POST", "/api/admin/detection", {"titre": "Seeed XIAO ESP32-C6"}).get_json()
    assert r["code"] == "XIAOC6" and r["famille"] == "Seeed XIAO" and r["mot"] == "xiao esp32-c6"
    assert c.send("POST", "/api/admin/modeles", {"nom": "Doublon", "code": "XIAOC6", "famille": cle}).status_code == 400
    c.send("PATCH", "/api/admin/familles/" + cle, {"active": False})
    assert c.send("POST", "/api/admin/detection", {"titre": "Seeed XIAO ESP32-C6"}).get_json()["code"] == "C6"
    c.send("POST", "/api/admin/exclusions", {"mot": "Housse"})
    assert c.send("POST", "/api/admin/detection", {"titre": "Housse Raspberry Pi 5"}).get_json()["exclu"] == "housse"
    c.send("DELETE", "/api/admin/exclusions/housse")
    assert c.send("POST", "/api/admin/detection", {"titre": "Housse Raspberry Pi 5"}).get_json()["code"] == "PI5"
    c.send("PATCH", "/api/admin/modeles/PI5", {"mots_cles": "raspberry pi 5, rpi5", "nom": "Pi 5 (toutes RAM)"})
    cartes = c.get("/api/admin/cartes").get_json()
    pi5 = cartes["familles"][0]["modeles"][0]
    assert pi5["nom"] == "Pi 5 (toutes RAM)" and pi5["mots_cles"] == ["raspberry pi 5", "rpi5"]
    assert "housse" not in cartes["exclusions"]
    assert c.send("DELETE", "/api/admin/familles/" + cle).status_code == 400   # modèles encore rattachés
    assert c.send("DELETE", "/api/admin/modeles/XIAOC6").status_code == 200
    assert c.send("DELETE", "/api/admin/familles/" + cle).status_code == 200


def test_network_screen(env):
    db, net, app, _ = env
    c = Client(app)
    c.login()
    d = c.get("/api/admin/reseau").get_json()
    assert d["reglages"]["reseau.echelle"] == ["direct", "proxy", "vpn", "flare"] and d["proxys"] == []
    assert c.send("PATCH", "/api/admin/reseau", {"reseau.echelle": ["direct", "vpn", "proxy", "flare"],
                                                 "reseau.robots": False}).status_code == 200
    assert settings.get(db, "reseau.echelle")[1] == "vpn" and settings.get(db, "reseau.robots") is False
    assert c.send("PATCH", "/api/admin/reseau", {"reseau.echelle": ["direct"]}).status_code == 400
    net.add("proxy:nl.example:1080", "https://ipinfo.io/json", R(200, json.dumps({"ip": "203.0.113.7", "country_iso": "NL"})))
    r = c.send("POST", "/api/admin/proxys", {"nom": "NL", "type": "SOCKS5", "adresse": "nl.example:1080",
                                             "utilisateur": "moi", "mot_de_passe": "secret", "pays": "nl"}).get_json()
    assert r["test"]["ok"] and r["test"]["ip"] == "203.0.113.7"
    px = c.get("/api/admin/reseau").get_json()["proxys"][0]
    assert px["etat"] == "ok" and px["mot_de_passe"] is True and px["pays"] == "NL"      # le mot de passe ne sort pas
    assert c.send("POST", "/api/admin/proxys", {"type": "FTP", "adresse": "x"}).status_code == 400
    sv = c.get("/api/admin/reseau/services?frais=1").get_json()
    assert sv["vpn"]["joignable"] is False and sv["flare"]["joignable"] is False


def test_alerts_screen_and_test_button(env):
    db, net, app, sent = env
    c = Client(app)
    c.login()
    d = c.get("/api/admin/alertes").get_json()
    assert len(d["canaux"]) == 12 and d["regles"][0]["evenements"] and d["flux"][0]["cle"] == "tout"
    ntfy = next(x for x in d["canaux"] if x["type"] == "ntfy")
    assert c.send("PATCH", f"/api/admin/canaux/{ntfy['id']}", {"actif": True}).status_code == 400   # sujet manquant
    c.send("PATCH", f"/api/admin/canaux/{ntfy['id']}", {"champs": {"sujet": "https://ntfy.sh/essai", "jeton": "tk_secret"}})
    assert c.send("PATCH", f"/api/admin/canaux/{ntfy['id']}", {"actif": True}).status_code == 200
    d = c.get("/api/admin/alertes").get_json()
    ntfy = next(x for x in d["canaux"] if x["type"] == "ntfy")
    assert ntfy["champs"]["jeton"] == {"defini": True} and "tk_secret" not in json.dumps(d)
    assert c.send("POST", f"/api/admin/canaux/{ntfy['id']}/test").get_json() == {"ok": True}
    assert sent[-1][0] == "ntfy" and "Message de test" in sent[-1][3]
    rid = d["regles"][0]["id"]
    assert c.send("PATCH", f"/api/admin/regles/{rid}", {"modeles": ["pi5"], "prix_max": "120,5", "silence_debut": 23,
                                                         "silence_fin": 7, "regroupement": 10,
                                                         "evenements": ["retour_stock", "pirate"]}).status_code == 200
    r = c.get("/api/admin/alertes").get_json()["regles"][0]
    assert r["modeles"] == ["PI5"] and r["prix_max"] == 120.5 and r["evenements"] == ["retour_stock"]
    assert c.send("PATCH", f"/api/admin/regles/{rid}", {"silence_debut": 25}).status_code == 400
    f = c.send("POST", "/api/admin/flux", {"nom": "Pi 5 en France", "modeles": ["PI5"], "pays": ["FR"]}).get_json()
    assert f["cle"] == "pi-5-en-france" and c.get("/flux/pi-5-en-france.xml").status_code == 200
    assert c.send("POST", "/api/admin/flux", {"nom": "Pi 5 en France"}).status_code == 400
    tout = next(x for x in c.get("/api/admin/alertes").get_json()["flux"] if x["cle"] == "tout")
    assert c.send("DELETE", f"/api/admin/flux/{tout['id']}").status_code == 400


def test_journal_settings_account_export_import(env):
    db, net, app, _ = env
    c = Client(app)
    c.login()
    db.journal("erreur", "Collection vide", "Elektor")
    j = c.get("/api/admin/journal?type=erreur").get_json()["journal"]
    assert j[0]["detail"] == "Collection vide" and j[0]["revendeur_id"]
    assert all(x["type"] == "erreur" for x in j)
    g = c.get("/api/admin/reglages").get_json()
    assert g["reglages"]["affichage.devise"] == "EUR" and g["utilisateur"] == "admin"
    assert c.send("PATCH", "/api/admin/reglages", {"scan.intervalle": 30}).status_code == 400
    assert c.send("PATCH", "/api/admin/reglages", {"taux.source": "manuel", "taux.manuels": {"GBP": 0.9}}).status_code == 200
    assert c.send("POST", "/api/admin/compte", {"actuel": "faux", "mot_de_passe": "nouveau-mdp-long"}).status_code == 403
    assert c.send("POST", "/api/admin/compte", {"actuel": MDP, "utilisateur": "thib2",
                                                "mot_de_passe": "nouveau-mdp-long"}).status_code == 200
    assert auth.check_login(db, "thib2", "nouveau-mdp-long")
    assert c.get("/api/admin/revendeurs").status_code == 200          # la session suit le nouveau nom
    text = c.get("/api/admin/export").get_data(as_text=True)
    assert "[[source]]" in text and 'devise = "EUR"' in text
    r = c.send("POST", "/api/admin/import", {"texte": '[[famille]]\nnom = "Teensy"\ncouleur = "#123456"\n'
                                                      '[[famille.modele]]\ncode = "T41"\nnom = "Teensy 4.1"\n'
                                                      'mots_cles = ["teensy 4.1"]\n'})
    assert r.get_json()["familles"] == 1 and db.one("SELECT nom FROM modeles WHERE code='T41'")["nom"] == "Teensy 4.1"
    assert c.send("POST", "/api/admin/import", {"texte": "= ="}).status_code == 400


def test_wizard_through_api(env):
    db, net, app, _ = env
    shop = "https://neuf.example/collections/rpi"
    net.site("https://neuf.example/robots.txt", R(404))
    net.site(shop, R(200, '<html>cdn.shopify.com <script>Shopify.currency = {"active":"EUR"};</script></html>'))
    net.site(shop + "/products.json?limit=250&page=1", R(200, json.dumps({"products": [
        {"title": "Raspberry Pi 5", "handle": "p5", "variants": [{"id": 1, "title": "8GB", "sku": "SC1112",
                                                                  "price": "80.00", "available": True},
                                                                 {"id": 2, "title": "4GB", "sku": "SC1111",
                                                                  "price": "60.00", "available": False}]},
        {"title": "Raspberry Pi Pico 2", "handle": "pico", "variants": [{"id": 3, "title": "Default Title",
                                                                         "sku": "SC1632", "price": "5.00",
                                                                         "available": True}]}]})))
    c = Client(app)
    c.login()
    assert c.send("POST", "/api/admin/assistant", {"url": "pas une adresse"}).status_code == 400
    tid = c.send("POST", "/api/admin/assistant", {"url": shop, "echelons": ["direct", "vpn"]}).get_json()["id"]
    for _ in range(200):
        st = c.get(f"/api/admin/assistant/{tid}").get_json()
        if st["statut"] != "en_cours":
            break
        time.sleep(0.05)
    assert st["statut"] == "fini" and st["verdict"]["score"] == 100 and st["lecture"]["complet"]
    assert st["echelons"] == ["direct", "vpn"]
    sid = c.send("POST", f"/api/admin/assistant/{tid}/enregistrer", {"nom": "Neuf", "pays": "FR", "intervalle": 10}).get_json()["source_id"]
    fiches = [f for f in c.get("/api/fiches").get_json()["fiches"] if f["revendeur"] == sid]
    assert sorted((f["description"], f["stock"], f["prix_converti"]) for f in fiches) == [
        ("Raspberry Pi 5 - 4GB", False, 60.0), ("Raspberry Pi 5 - 8GB", True, 80.0), ("Raspberry Pi Pico 2", True, 5.0)]
    assert c.get("/api/admin/assistant/inconnu").status_code == 404


def test_static_files_and_escaping_in_script():
    js = open(f"{ROOT}/pipistrelle/static/app.js", encoding="utf-8").read()
    assert "const E = s =>" in js and "innerHTML" in js
    # toute interpolation de valeur dans du HTML passe par E(), U() ou un nombre ; repère grossier des oublis :
    # (textContent et toast() n'interprètent pas le HTML : lignes ignorées)
    lignes = [ln for ln in js.splitlines() if "textContent" not in ln and "toast(" not in ln]
    suspects = [m for ln in lignes for m in re.findall(r"\$\{([^}]{1,60})\}", ln)
                if re.search(r"\.(nom|titre|description|detail|url|erreur|libelle|message)\b", m)
                and not re.search(r"\b(E|U|money|agoS|plural)\(", m)]
    assert suspects == [], suspects
    css = open(f"{ROOT}/pipistrelle/static/app.css", encoding="utf-8").read()
    assert "fonts.googleapis" not in css and "polices/inter-latin-400-normal.woff2" in css


def test_waitress_keeps_forwarded_headers_only_behind_proxy(monkeypatch):
    from waitress.adjustments import Adjustments

    from pipistrelle.__main__ import options_waitress
    monkeypatch.delenv("PIPISTRELLE_PROXY_FIX", raising=False)
    assert "clear_untrusted_proxy_headers" not in options_waitress()
    assert Adjustments(**options_waitress()).clear_untrusted_proxy_headers is True
    monkeypatch.setenv("PIPISTRELLE_PROXY_FIX", "1")
    assert Adjustments(**options_waitress()).clear_untrusted_proxy_headers is False


def test_products_not_to_fetch_hide_at_once_and_come_back(env):
    """Cartes suivies → Mots d'exclusion : aperçu, masquage immédiat, retour quand le mot est retiré."""
    db, net, app, _ = env
    kubii, pim = remplir(db)
    now = int(time.time())
    for desc, prod in (("CoreElec 32GB Preinstalled SDCard Raspberry Pi 4", "PI4"),
                       ("Raspberry Pi 3 Model B+", "PI3")):
        l = {"vendor": "Pimoroni", "country": "UK", "product": prod, "sku": "", "description": desc,
             "url": f"https://pimoroni.example/{prod}-x", "adapter": "x"}
        db.upsert_discovered(pim["id"], l, Result(in_stock=True, price="10.00 GBP"), now, first_scan=True)
    # une fiche décochée à la main dans l'assistant ne doit jamais revenir d'office
    db.x("UPDATE listings SET suivi=0 WHERE description='Arduino Uno R4 Minima'")
    c = Client(app)
    c.login()
    a = c.send("POST", "/api/admin/exclusions/apercu", {"mot": "SDCard"}).get_json()
    assert a["n"] == 1 and a["exemples"] == [["CoreElec 32GB Preinstalled SDCard Raspberry Pi 4", "Pimoroni"]]
    r = c.send("POST", "/api/admin/exclusions", {"mot": "SDCard"}).get_json()
    assert r["mots"] == ["sdcard"] and r["masquees"] == 1
    sd = db.one("SELECT suivi, ecarte FROM listings WHERE description LIKE 'CoreElec%'")
    assert sd == {"suivi": 0, "ecarte": "sdcard"}
    assert not any("CoreElec" in f["description"] for f in c.get("/api/fiches").get_json()["fiches"])
    # le catalogue a changé : la fiche « 3 Model B+ » est rangée sous son modèle sans attendre le scanner
    db.x("INSERT INTO modeles(code,nom,famille,mots_cles,actif,rang) VALUES('PI3BP','Pi 3 Model B+','rpi',"
         "'[\"raspberry pi 3 model b+\"]',1,9)")
    r = c.send("DELETE", "/api/admin/exclusions/sdcard").get_json()
    assert r["rendues"] == 1 and r["reclassees"] == 1
    assert db.one("SELECT suivi, ecarte FROM listings WHERE description LIKE 'CoreElec%'") == {"suivi": 1, "ecarte": None}
    assert db.one("SELECT product FROM listings WHERE description='Raspberry Pi 3 Model B+'")["product"] == "PI3BP"
    assert db.one("SELECT suivi FROM listings WHERE description='Arduino Uno R4 Minima'")["suivi"] == 0
    # mots conseillés : livrés avec Pipistrelle, aperçu puis ajout en une fois
    ex = c.get("/api/admin/exclusions").get_json()
    assert "sdcard" in ex["conseilles"] and "tool" in ex["conseilles"] and "kit" not in ex["conseilles"]
    a = c.send("POST", "/api/admin/exclusions/apercu", {"conseilles": True}).get_json()
    assert a["n"] == 1 and len(a["mots"]) == len(ex["conseilles"])
    r = c.send("POST", "/api/admin/exclusions", {"conseilles": True}).get_json()
    assert r["masquees"] == 1 and c.get("/api/admin/exclusions").get_json()["conseilles"] == []
    assert "Exclusion ajoutée" in db.q("SELECT detail FROM journal ORDER BY id DESC")[0]["detail"]


def test_journal_retention_setting_purges_old_lines(env):
    db, net, app, _ = env
    now = int(time.time())
    src = db.sources()[0]
    for jours in (1, 40, 100, 200):
        db.journal("acces", f"ligne de {jours} jours", "Essai", ts=now - jours * 86400)
        db.x("INSERT INTO passages(source_id,ts,resultat,acces,fiches,requetes,duree_ms,detail) VALUES(?,?,?,?,?,?,?,?)",
             (src["id"], now - jours * 86400, "direct", "direct", 1, 1, 10, ""))
    c = Client(app)
    c.login()
    j = c.get("/api/admin/journal").get_json()
    assert j["conservation"] == 0 and j["total"] >= 4                      # par défaut : tout est gardé
    assert c.send("PATCH", "/api/admin/reglages", {"journal.conservation": 45}).status_code == 400
    r = c.send("PATCH", "/api/admin/reglages", {"journal.conservation": 90}).get_json()
    assert r["purge"] == {"journal": 2, "passages": 2}
    restent = [x["detail"] for x in db.q("SELECT detail FROM journal WHERE revendeur='Essai' ORDER BY ts")]
    assert restent == ["ligne de 40 jours", "ligne de 1 jours"]
    r = c.send("PATCH", "/api/admin/reglages", {"journal.conservation": 30}).get_json()
    assert r["purge"]["journal"] == 1 and c.get("/api/admin/journal").get_json()["conservation"] == 30
    assert db.purger_journaux(0) == {"journal": 0, "passages": 0}


def test_home_blocks_settings(env):
    """Réglages → Affichage : blocs de l'accueil (affichés, stock ou rupture, ordre, pays, regroupement, nombre)."""
    db, net, app, _ = env
    remplir(db)
    c = Client(app)
    a = c.get("/api/fiches").get_json()["affichage"]
    assert a == {"mur": True, "mur_stock": "tous", "mur_tri": "catalogue", "mur_pays": "", "mur_familles": True,
                 "mur_max": 0}
    c.login()
    r = c.send("PATCH", "/api/admin/reglages", {"affichage.mur": False, "affichage.mur_stock": "stock",
                                                 "affichage.mur_tri": "prix", "affichage.mur_pays": "fr",
                                                 "affichage.mur_familles": False, "affichage.mur_max": 8})
    assert r.status_code == 200, r.get_json()
    a = c.get("/api/fiches").get_json()["affichage"]
    assert a == {"mur": False, "mur_stock": "stock", "mur_tri": "prix", "mur_pays": "FR", "mur_familles": False,
                 "mur_max": 8}
    for mauvais in ({"affichage.mur_tri": "hasard"}, {"affichage.mur_stock": "les deux"},
                    {"affichage.mur_pays": "France"}, {"affichage.mur_max": 500}):
        assert c.send("PATCH", "/api/admin/reglages", mauvais).status_code == 400, mauvais
    pays = c.get("/api/admin/reglages").get_json()["pays_revendeurs"]
    assert pays[0] == {"code": "FR", "nom": "France"} and {"code": "UK", "nom": "Royaume-Uni"} in pays


def test_theme_chosen_in_settings_and_served_with_the_page(env):
    db, net, app, _ = env
    c = Client(app)
    page = c.get("/").get_data(as_text=True)
    assert '<html lang="fr">' in page and 'id="thm"' not in page                  # automatique : selon l'appareil
    c.login()
    assert c.send("PATCH", "/api/admin/reglages", {"affichage.theme": "sombre"}).status_code == 200
    assert '<html lang="fr" data-theme="dark">' in c.get("/").get_data(as_text=True)
    assert c.send("PATCH", "/api/admin/reglages", {"affichage.theme": "clair"}).status_code == 200
    assert '<html lang="fr" data-theme="light">' in c.get("/").get_data(as_text=True)
    assert c.send("PATCH", "/api/admin/reglages", {"affichage.theme": "violet"}).status_code == 400


def test_long_scan_intervals(env):
    """Réglages → Scanner : intervalles jusqu'à 48 h, par défaut, par revendeur et en attente après erreur."""
    db, net, app, _ = env
    c = Client(app)
    c.login()
    for k, v in (("scan.intervalle", 3600), ("scan.intervalle", 172800), ("scan.attente_max", 86400)):
        assert c.send("PATCH", "/api/admin/reglages", {k: v}).status_code == 200, (k, v)
    assert settings.get(db, "scan.intervalle") == 172800 and settings.get(db, "scan.attente_max") == 86400
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    assert c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"intervalle": 2880}).status_code == 200
    assert db.one("SELECT intervalle FROM sources WHERE id=?", (kubii["id"],))["intervalle"] == 172800
    v = next(x for x in c.get("/api/admin/revendeurs").get_json()["revendeurs"] if x["id"] == kubii["id"])
    assert v["intervalle"] == 2880                                                   # en minutes pour l'écran
    assert c.get("/api/etat").get_json()["intervalle"] == 172800


def test_coin_boutique_and_vendor_list_filter(env):
    """1.8.0 : chaque bloc de Cartes suivies donne ses revendeurs avec leur pays (coin boutique) ;
    la liste des revendeurs se filtre : tous, activés, désactivés."""
    db, net, app, _ = env
    kubii, pim = remplir(db)
    c = Client(app)
    c.login()
    fams = {f["cle"]: f for f in c.get("/api/admin/cartes").get_json()["familles"]}
    rpi = next(f for f in fams.values() if any(m["code"] == "PI5" for m in f["modeles"]))
    assert rpi["revendeurs"] == ["Kubii", "Pimoroni"]
    assert rpi["boutiques"] == [{"nom": "Kubii", "pays": kubii["country"]}, {"nom": "Pimoroni", "pays": pim["country"]}]
    vides = [f for f in fams.values() if not f["fiches"]]
    assert vides and all(f["boutiques"] == [] for f in vides)
    # un revendeur désactivé ne compte plus dans le coin
    c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"actif": False})
    rpi = next(f for f in c.get("/api/admin/cartes").get_json()["familles"] if f["cle"] == rpi["cle"])
    assert [b["nom"] for b in rpi["boutiques"]] == ["Pimoroni"]
    # la page porte le choix tous / activés / désactivés et le message quand rien ne reste
    html = c.get("/").get_data(as_text=True)
    assert 'id="vtvue" role="radiogroup"' in html and all(f'value="{v}"' in html for v in ("tous", "actifs", "off"))
    assert 'data-vide="vt"' in html
    js = open(f"{ROOT}/pipistrelle/static/app.js", encoding="utf-8").read()
    assert "GARDE.vt" in js and "pipistrelle-vue-vt" in js and "function coinBoutique" in js


def test_general_interval_applies_to_vendors_with_their_own(env):
    """11/12/2026, retour d'usage : « j'ai changé le délai du scan mais je ne suis pas certain que ce soit appliqué ».
    Il ne l'était pas : chaque revendeur importé a son intervalle propre (600 à 1800 s), qui remplaçait le réglage
    général. Désormais le plus long des deux s'applique, et le prochain passage est recalculé à l'enregistrement."""
    db, net, app, _ = env
    sc = Scanner(load_config(None), db, Alertes(db, envoyer=lambda *a: None))
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    now = int(time.time())
    db.x("UPDATE sources SET intervalle=600, last_checked=?, fail_count=0, next_check=? WHERE id=?",
         (now - 300, now + 300, kubii["id"]))
    autre = next(s for s in db.sources() if s["id"] != kubii["id"])
    db.x("UPDATE sources SET intervalle=1800, last_checked=?, fail_count=0, next_check=? WHERE id=?",
         (now - 60, now + 1740, autre["id"]))
    c = Client(app)
    c.login()
    # 6 h : le prochain passage de chacun est repoussé à son dernier passage + 6 h
    r = c.send("PATCH", "/api/admin/reglages", {"scan.intervalle": 21600}).get_json()
    assert r["reprogrammes"] >= 2
    nc = db.one("SELECT next_check FROM sources WHERE id=?", (kubii["id"],))["next_check"]
    assert nc == now - 300 + 21600
    assert now + 21600 <= sc._next_check(0, 600) <= now + 21600 + 120          # après un passage aussi
    v = next(x for x in c.get("/api/admin/revendeurs").get_json()["revendeurs"] if x["id"] == kubii["id"])
    assert v["intervalle"] == 10 and v["intervalle_applique"] == 360
    assert "Intervalle des passages : 6 h" in json.dumps(c.get("/api/admin/journal").get_json(), ensure_ascii=False)
    # retour à 5 min : Kubii reprend son intervalle propre, plus long (10 min) ; un revendeur réservé par le
    # scanner (next_check = maintenant + 600, lu il y a 1 h, sans intervalle propre) n'est pas relancé une 2e fois
    db.x("UPDATE sources SET intervalle=NULL, last_checked=?, next_check=? WHERE id=?", (now - 3600, now + 600, autre["id"]))
    c.send("PATCH", "/api/admin/reglages", {"scan.intervalle": 300})
    assert db.one("SELECT next_check FROM sources WHERE id=?", (kubii["id"],))["next_check"] == now - 300 + 600
    assert db.one("SELECT next_check FROM sources WHERE id=?", (autre["id"],))["next_check"] == now + 600
    assert now + 600 <= sc._next_check(0, 600) <= now + 600 + 120
    v = next(x for x in c.get("/api/admin/revendeurs").get_json()["revendeurs"] if x["id"] == kubii["id"])
    assert v["intervalle_applique"] == 10
    # même valeur renvoyée : rien n'est recalculé
    assert c.send("PATCH", "/api/admin/reglages", {"scan.intervalle": 300}).get_json()["reprogrammes"] is None
    # l'intervalle propre d'un revendeur suit la même règle, tout de suite
    c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"intervalle": 120})
    assert db.one("SELECT next_check FROM sources WHERE id=?", (kubii["id"],))["next_check"] == now - 300 + 7200


def test_stock_shows_check_time_also_for_non_direct_access():
    """11/12/2026, retour d'usage : la colonne Contrôle disait « via FlareSolverr » au lieu de l'heure du dernier contrôle."""
    js = open(f"{ROOT}/pipistrelle/static/app.js", encoding="utf-8").read()
    ligne = next(ln for ln in js.splitlines() if "const ctl = " in ln)
    assert "${quand}${ICO_ACCES[p.acces]" in ligne and "${quand}</span>" in ligne     # 1.8.3 : icône, plus le texte
    assert all(f"  {k}: ico(" in js for k in ("flare", "vpn", "proxy"))


def test_title_tester_explains_host_board(env):
    """1.9.0 : le testeur de titre dit quand une carte n'est citée que comme carte d'accueil d'un accessoire."""
    db, net, app, _ = env
    c = Client(app)
    c.login()
    r = c.send("POST", "/api/admin/detection", {"titre": "Aluminium heatsink for Raspberry Pi 5"}).get_json()
    assert r["etat"] == "x" and r["accueil"] is True and r["exclu"] == "for" and r["code"] is None
    r = c.send("POST", "/api/admin/detection", {"titre": "Raspberry Pi 5 8GB for commercial customers"}).get_json()
    assert r["code"] == "PI5" and r["accueil"] is False and r["exclu"] is None
    js = open(f"{ROOT}/pipistrelle/static/app.js", encoding="utf-8").read()
    assert "r.accueil ?" in js
