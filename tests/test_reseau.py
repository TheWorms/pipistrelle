"""Étape 2 : accès réseau, échelle de réparation, identité, robots.txt, passages et santé (sans Internet)."""
import json
import time

import pytest
import requests

from pipistrelle import adapters, network, settings
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.network import Passage, Reponse, Reseau, Rythme, entetes, etat_revendeur, refus, score
from pipistrelle.robots import Robots, from_response
from pipistrelle.scanner import Scanner

VPN = "http://gluetun:8888"


class R:
    def __init__(self, status=200, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}

    def json(self):
        return json.loads(self.text)


class Net:
    """Transport simulé : réponses par (accès, adresse) ; accès déduit du proxy utilisé."""

    def __init__(self):
        self.routes, self.calls, self.down = {}, [], set()

    def add(self, acces, url, resp):
        self.routes[(acces, url)] = resp

    def __call__(self, method, url, *, session=None, proxies=None, headers=None, json_body=None, timeout=None):
        if method == "POST" and url.endswith("/v1") and json_body.get("cmd", "").startswith("sessions."):
            self.calls.append(("flare-session", json_body["cmd"], json_body))
            if "flare" in self.down:
                raise requests.ConnectionError("refusée")
            if json_body["cmd"] == "sessions.list":
                return R(200, json.dumps({"status": "ok", "sessions": getattr(self, "flare_sessions", [])}))
            return R(200, json.dumps({"status": "ok", "message": "The session has been removed."}))
        if method == "POST" and url.endswith("/v1"):
            acces = "flare"
            self.calls.append((acces, json_body["url"], json_body))
            if acces in self.down:
                raise requests.ConnectionError("refusée")
            r = self.routes.get((acces, json_body["url"]))
            if r is None:
                return R(200, json.dumps({"status": "error", "message": "inconnu"}))
            return R(200, json.dumps({"status": "ok", "solution": {"status": r.status_code, "response": r.text,
                                                                     "headers": r.headers, "url": json_body["url"]}}))
        p = (proxies or {}).get("https")
        acces = "direct" if not p else "vpn" if p == VPN else "proxy:" + p.split("://")[-1].split("@")[-1]
        self.calls.append((acces, url, headers))
        if acces in self.down or (acces.startswith("proxy") and "proxy" in self.down):
            raise requests.exceptions.ProxyError("proxy arrêté")
        return self.routes.get((acces, url), R(404, "introuvable"))


@pytest.fixture
def db(tmp_path):
    d = DB(str(tmp_path / "r.db"))
    settings.put(d, "reseau.pause_min", 0)
    settings.put(d, "reseau.pause_max", 0)
    return d


def reseau(db, net):
    return Reseau(db, transport=net, rythme=Rythme(sleep=lambda s: None), env={})


SRC = {"id": "s1", "vendor": "Shop", "country": "UK", "adapter": "shopify_collection",
       "url": "https://shop.example/collections/boards", "currency": "GBP", "acces": "direct", "acces_mode": "auto",
       "echelons": "[]", "reparer": 1, "retour_direct": 1}
JSON_URL = SRC["url"] + "/products.json?limit=250&page=1"
CAT = json.dumps({"products": [{"title": "Raspberry Pi 5", "handle": "pi5", "variants": [
    {"id": 1, "title": "Default Title", "sku": "SC1112", "price": "76.00", "available": True}]}]})


# ------------------------------------------------------------------ refus et protections
def test_refusal_detection():
    assert refus(R(403)) == "accès refusé (403)" and refus(R(429)) == "trop de requêtes (429)"
    assert refus(R(403, "", {"cf-mitigated": "challenge"})) == "défi Cloudflare"
    assert refus(R(503, "<title>Just a moment...</title>")) == "défi Cloudflare"
    assert refus(R(200, "   ")) == "page vide"
    assert refus(R(200, "<html>Please verify you are not a robot: captcha</html>")) == "page anti-robot"
    assert refus(R(200, '<script src="https://geo.captcha-delivery.com/x.js"></script>')) == "captcha DataDome"
    assert refus(R(200, "<html>" + "x" * 5000 + "</html>")) is None and refus(R(404)) is None
    assert network.protection(R(200, "ok", {"server": "cloudflare", "cf-ray": "1"})) == "Cloudflare (sans défi)"


def test_browser_identity_is_coherent():
    chrome = entetes(network.PROFILS[0], "fr-FR,fr;q=0.9")
    v = network.PROFILS[0]["ua"].split("Chrome/")[1].split(".")[0]
    assert f'v="{v}"' in chrome["sec-ch-ua"] and chrome["Accept-Language"] == "fr-FR,fr;q=0.9"
    assert chrome["sec-ch-ua-platform"] == '"Linux"' and chrome["Sec-Fetch-Mode"] == "navigate"
    firefox = entetes(network.PROFILS[2], "fr")
    assert "sec-ch-ua" not in firefox and "Firefox/" in firefox["User-Agent"]


# ------------------------------------------------------------------------- robots.txt
def test_robots_rfc9309():
    rb = Robots("""
User-agent: *
Disallow: /checkout
Disallow: /collections/*sort_by*
Disallow: /*.json$
Allow: /collections/*/products.json
Crawl-delay: 4

User-agent: GPTBot
Disallow: /
""")
    assert rb.allowed("https://s/collections/boards")
    assert not rb.allowed("https://s/checkout/123")
    assert not rb.allowed("https://s/collections/x?sort_by=price")
    assert not rb.allowed("https://s/products/a.json")
    assert rb.allowed("https://s/collections/boards/products.json")       # règle la plus longue : allow
    assert rb.allowed("https://s/collections/boards/products.json?limit=250&page=1")
    assert rb.crawl_delay() == 4 and not rb.allowed("https://s/", "GPTBot/1.0")
    mine = Robots("User-agent: *\nDisallow:\n\nUser-agent: Pipistrelle\nDisallow: /cat\n")
    assert not mine.allowed("https://s/cat/1") and mine.allowed("https://s/autre")
    assert Robots("User-agent: *\nAllow: /p\nDisallow: /p\n").allowed("https://s/p")     # égalité : allow
    assert from_response(404, "")[0].allowed("https://s/x")
    assert not from_response(500, "")[0].allowed("https://s/x")


# ------------------------------------------------------------------------------ rythme
def test_rythme_spacing_random_pause_and_429():
    now = [100.0]
    slept = []

    def sleep(s):
        slept.append(round(s, 2))
        now[0] += s

    ry = Rythme(sleep=sleep, clock=lambda: now[0])
    ry.attendre("a", 3, 6)
    ry.attendre("a", 3, 6)
    ry.attendre("b", 3, 6)                     # autre site : pas d'attente
    assert len(slept) == 1 and 3 <= slept[0] <= 6
    ry.ralentir("a", "30")
    assert ry.facteur("a") == 2
    before = now[0]
    ry.attendre("a", 1, 1)
    assert now[0] - before >= 29               # Retry-After respecté
    ry.detendre("a")
    assert 1 <= ry.facteur("a") < 2


# ------------------------------------------------------------------------- échelle
def test_ladder_repairs_direct_refusal_through_vpn(db):
    net = Net()
    net.add("direct", JSON_URL, R(403, "non"))
    net.add("vpn", JSON_URL, R(200, CAT))
    p = Passage(reseau(db, net), SRC)
    d = adapters.discover(SRC, p.get)
    assert not d.error and len(d.items) == 1
    assert p.actuel == "vpn" and p.repare and p.resultat(False) == "repare"
    assert p.resume_reparation() == "Direct : accès refusé (403) → Proxy : aucun proxy joignable → VPN : OK"
    # robots.txt lu d'abord (404 = tout autorisé), puis le catalogue : direct refusé, VPN accepté
    assert [(c[0], c[1]) for c in net.calls] == [("direct", "https://shop.example/robots.txt"), ("direct", JSON_URL),
                                                 ("vpn", JSON_URL)]


def test_proxy_rotation_on_refusal_and_fixed_mode(db):
    for nom, addr in (("A", "a.example:3128"), ("B", "b.example:1080")):
        db.x("INSERT INTO proxys(nom,type,adresse,etat) VALUES(?,?,?, 'ok')", (nom, "HTTP" if nom == "A" else "SOCKS5",
                                                                            addr))
    net = Net()
    net.add("proxy:a.example:3128", JSON_URL, R(429))
    net.add("proxy:b.example:1080", JSON_URL, R(200, CAT))
    net.add("direct", JSON_URL, R(403))
    rs = reseau(db, net)
    p = Passage(rs, {**SRC, "echelons": '["direct","proxy"]'})
    assert p.get(JSON_URL).status_code == 200 and p.actuel == "proxy"
    assert "Proxy A : trop de requêtes (429)" in p.resume_reparation()
    p2 = Passage(rs, {**SRC, "acces": "proxy"})                # le proxy B qui a marché est essayé en premier
    p2.robots_actif = False
    p2.get(JSON_URL)
    assert [c[0] for c in net.calls][-1] == "proxy:b.example:1080"
    settings.put(db, "reseau.rotation", "fixe")
    assert len(rs.proxys_pour("s1")) == 1
    url = network.proxy_url({"type": "SOCKS5", "adresse": "h:1080", "utilisateur": "moi", "mot_de_passe": "p@ss"})
    assert url == "socks5h://moi:p%40ss@h:1080"


def test_return_to_direct_and_kill_switch(db):
    net = Net()
    net.add("direct", JSON_URL, R(200, CAT))
    src = {**SRC, "acces": "vpn", "essai_direct": 0}
    p = Passage(reseau(db, net), src)
    p.robots_actif = False
    p.get(JSON_URL)
    assert p.retour_direct and p.actuel == "direct" and not p.repare and p.resultat(False) == "direct"
    # essai récent : on reste sur le VPN ; Gluetun arrêté + coupe-circuit : aucun autre accès
    net.down.add("vpn")
    p = Passage(reseau(db, net), {**src, "essai_direct": int(time.time())})
    p.robots_actif = False
    with pytest.raises(requests.ConnectionError):
        p.get(JSON_URL)
    assert p.coupe and [c[0] for c in net.calls][-1] == "vpn"
    settings.put(db, "vpn.coupe_circuit", False)
    net.add("flare", JSON_URL, R(200, CAT))
    p = Passage(reseau(db, net), {**src, "essai_direct": int(time.time())})
    p.robots_actif = False
    assert p.get(JSON_URL).status_code == 200 and p.actuel == "flare"


def test_robots_disallow_blocks_page(db):
    net = Net()
    net.add("direct", "https://shop.example/robots.txt", R(200, "User-agent: *\nDisallow: /collections/"))
    p = Passage(reseau(db, net), SRC)
    d = adapters.discover(SRC, p.get)
    assert d.error == "Interdit par robots.txt" and p.interdits == 1
    assert [c[1] for c in net.calls] == ["https://shop.example/robots.txt"]       # le catalogue n'est pas demandé
    settings.put(db, "reseau.robots", False)
    net.add("direct", JSON_URL, R(200, CAT))
    p = Passage(reseau(db, net), SRC)
    assert not adapters.discover(SRC, p.get).error


def test_flaresolverr_client_uses_vpn_and_sessions(db):
    settings.put_many(db, {"flare.url": "http://fs:8191/v1", "flare.sortie": "vpn", "flare.delai": 30})
    net = Net()
    net.add("flare", "https://pihut.example/x", R(200, "<html><body><pre>{\"a\": 1}</pre></body></html>"))
    rs = reseau(db, net)
    r = rs.get("flare", "pihut", "https://pihut.example/x")
    assert r.status_code == 200 and r.json() == {"a": 1}
    payload = [c for c in net.calls if c[0] == "flare"][-1][2]
    assert payload["proxy"] == {"url": VPN} and payload["maxTimeout"] == 30000
    assert payload["session"] == "pipistrelle-pihut" and payload["session_ttl_minutes"] == 30
    net.down.add("flare")
    with pytest.raises(network.Injoignable):
        rs.get("flare", "pihut", "https://pihut.example/x")


def test_flaresolverr_sessions_are_capped_and_idle_ones_closed(db, monkeypatch):
    """11/12/2026 : une session (un Chrome) par revendeur a rempli le disque du serveur (12,5 Go)."""
    settings.put_many(db, {"flare.url": "http://fs:8191/v1", "flare.sessions": "reutiliser"})
    net = Net()
    for i in range(5):
        net.add("flare", f"https://s{i}.example/", R(200, "ok"))
    rs = reseau(db, net)
    horloge = [1000.0]
    monkeypatch.setattr(network.time, "time", lambda: horloge[0])
    for i in range(5):
        horloge[0] += 10
        rs.get("flare", f"s{i}", f"https://s{i}.example/")
    fermees = [c[2]["session"] for c in net.calls if c[0] == "flare-session" and c[1] == "sessions.destroy"]
    assert fermees == ["pipistrelle-s0", "pipistrelle-s1"]                     # 3 au plus : les plus anciennes
    assert sorted(rs._flare_sessions) == ["pipistrelle-s2", "pipistrelle-s3", "pipistrelle-s4"]
    # ménage : sessions d'avant un redémarrage (inconnues) et sessions qui dorment depuis 30 min
    net.flare_sessions = ["pipistrelle-ancienne", "autre-outil", "pipistrelle-s4"]
    horloge[0] += 1795
    assert rs.flare_menage() == 1 + 2                                            # l'ancienne, puis s2 et s3
    fermees = [c[2]["session"] for c in net.calls if c[0] == "flare-session" and c[1] == "sessions.destroy"][2:]
    assert fermees == ["pipistrelle-ancienne", "pipistrelle-s2", "pipistrelle-s3"]   # « autre-outil » laissé
    assert list(rs._flare_sessions) == ["pipistrelle-s4"]
    net.flare_sessions = ["autre-outil", "pipistrelle-s4"]                         # FlareSolverr les a bien fermées
    assert rs.flare_menage() == 0
    assert sum(1 for c in net.calls if c[1] == "sessions.list") == 2               # relu à chaque ménage (1.11.0)
    # une fermeture ratée (FlareSolverr occupé) n'oublie pas la session : elle sera refermée au ménage suivant
    horloge[0] += 1900
    net.down.add("flare")
    assert rs.flare_menage() == 0 and list(rs._flare_sessions) == ["pipistrelle-s4"]
    net.down.discard("flare")
    assert rs.flare_menage() == 1 and not rs._flare_sessions
    # une session dont une requête est en cours n'est jamais fermée pour faire de la place
    for i in range(3):
        horloge[0] += 10
        rs.get("flare", f"s{i}", f"https://s{i}.example/")
    rs._flare_usage["pipistrelle-s0"] = 1                                          # s0, la plus ancienne, est occupée
    n = len(net.calls)
    rs.get("flare", "s3", "https://s3.example/")
    assert [c[2]["session"] for c in net.calls[n:] if c[1] == "sessions.destroy"] == ["pipistrelle-s1"]
    rs._flare_usage.clear()
    settings.put(db, "flare.sessions", "nouvelle")                                 # sans session : rien à fermer
    rs.get("flare", "s9", "https://s0.example/")
    assert "session" not in net.calls[-1][2]


def test_whole_scanner_through_vpn_and_cookies_per_vendor(db):
    settings.put(db, "vpn.tout", True)
    net = Net()
    net.add("vpn", "https://shop.example/", R(200, "ok"))
    rs = reseau(db, net)
    rs.get("direct", "s1", "https://shop.example/")
    assert net.calls[-1][0] == "vpn"
    assert rs.session("s1", "direct") is rs.session("s1", "direct")
    assert rs.session("s1", "direct") is not rs.session("s2", "direct")


def test_429_slows_down_host(db):
    net = Net()
    net.add("direct", "https://shop.example/p", R(429, "", {"Retry-After": "1"}))
    rs = reseau(db, net)
    rs.get("direct", "s1", "https://shop.example/p")
    assert rs.rythme.facteur("shop.example") == 2


# ------------------------------------------------------------------- scanner et santé
class Alertes:
    def __init__(self):
        self.stock, self.rev = [], []

    def notify(self, listing, event):
        self.stock.append((listing["description"], event["type"]))

    def revendeur(self, kind, src, detail):
        self.rev.append((kind, src["vendor"], detail))


def test_scanner_records_passes_repairs_score_and_failure_alert(db):
    cfg = load_config(None)
    db.sync_sources([{k: SRC[k] for k in ("vendor", "country", "adapter", "url", "currency")}])
    net = Net()
    net.add("direct", JSON_URL, R(403))
    net.add("vpn", JSON_URL, R(200, CAT))
    alertes = Alertes()
    sc = Scanner(cfg, db, alertes, reseau=reseau(db, net))
    sc.reseau.R = sc.R
    sc.scan_once()
    src = db.sources()[0]
    assert src["acces"] == "vpn" and src["score"] == 85
    pa = db.q("SELECT * FROM passages")
    assert [p["resultat"] for p in pa] == ["repare"] and pa[0]["acces"] == "vpn" and pa[0]["fiches"] == 1
    assert "Direct : accès refusé (403)" in pa[0]["detail"]
    j = db.q("SELECT * FROM journal WHERE type='acces'")
    assert j and "bascule automatique sur VPN, lecture OK" in j[0]["detail"]
    assert alertes.rev[0][0] == "acces_repare"
    n_direct = len([c for c in net.calls if c[0] == "direct"])
    sc.scan_once()                                                   # le VPN est retenu : direct n'est pas réessayé
    assert len([c for c in net.calls if c[0] == "direct"]) == n_direct
    assert [p["resultat"] for p in db.q("SELECT * FROM passages ORDER BY id")] == ["repare", "repare"]
    # panne complète : échec noté, alerte « en échec depuis 1 h » une seule fois
    net.routes.clear()
    net.add("vpn", JSON_URL, R(500))
    sc.scan_once()
    src = db.sources()[0]
    assert src["echec_depuis"] and db.q("SELECT resultat FROM passages ORDER BY id DESC")[0]["resultat"] == "echec"
    assert db.q("SELECT * FROM journal WHERE type='erreur'")
    assert sc.verifier_echecs(now=int(time.time())) == 0
    # un seul passage raté : nouvel essai dans 10 min au plus, et pas encore d'alerte (1.11.0)
    assert src["fail_count"] == 1 and src["next_check"] <= time.time() + 600 + 120
    assert sc.verifier_echecs(now=int(time.time()) + 3700) == 0
    sc.scan_once()                                              # second échec : la panne est confirmée
    assert db.sources()[0]["fail_count"] == 2
    assert sc.verifier_echecs(now=int(time.time()) + 3700) == 1
    assert sc.verifier_echecs(now=int(time.time()) + 7200) == 0
    assert alertes.rev[-1][0] == "echec_1h"


def test_scanner_keeps_forced_models_and_family_filter(db):
    cfg = load_config(None)
    cfg["scan"]["host_delay"] = 0
    db.sync_sources([{k: SRC[k] for k in ("vendor", "country", "adapter", "url", "currency")}])
    sid = db.sources()[0]["id"]
    cat = {"products": [
        {"title": "Raspberry Pi 5", "handle": "pi5", "variants": [{"id": 1, "title": "Default Title", "price": "76",
                                                                   "available": True}]},
        {"title": "Arduino Uno R4 WiFi", "handle": "uno", "variants": [{"id": 2, "title": "Default Title",
                                                                        "price": "20", "available": True}]},
        {"title": "Carte mystère XYZ", "handle": "xyz", "variants": [{"id": 3, "title": "Default Title",
                                                                      "price": "9", "available": False}]}]}
    sc = Scanner(cfg, db, Alertes(), http=lambda u: R(200, json.dumps(cat)) if "products.json" in u else R(404))
    sc.scan_once()
    assert sorted(l["product"] for l in db.listings()) == ["PI5", "UNOR4"]
    db.x("UPDATE sources SET familles='[\"rpi\"]' WHERE id=?", (sid,))
    db.x("INSERT INTO listings(id,vendor,country,product,url,adapter,source_id,modele_force,suivi) "
         "VALUES('m','Shop','UK','PI4','https://shop.example/products/xyz','shopify_collection',?,'PI4',1)", (sid,))
    db.x("DELETE FROM listings WHERE product='UNOR4'")
    sc.scan_once()
    got = {l["product"]: l["in_stock"] for l in db.listings()}
    assert got == {"PI5": 1, "PI4": 0}                                 # famille Arduino non suivie, PI4 imposé
    db.x("INSERT INTO exclusions(mot) VALUES('raspberry')")             # le catalogue écarte désormais le Pi 5
    db.toucher_catalogue()
    sc.scan_once()
    assert {l["product"]: l["suivi"] for l in db.listings()} == {"PI5": 0, "PI4": 1}


def test_score_and_state():
    assert score(["direct"] * 24) == 100 and score(["repare"] * 24) == 85 and score([]) is None
    assert score(["echec"] * 12 + ["direct"] * 12) == 50
    assert etat_revendeur({"actif": 0}, ["direct"]) == "off"
    assert etat_revendeur({"actif": 1}, ["direct"] * 24) == "ok"
    assert etat_revendeur({"actif": 1}, ["direct"] * 20 + ["partiel"] * 4) == "wa"
    assert etat_revendeur({"actif": 1, "fail_count": 3}, ["echec"] * 24) == "ko"
    assert etat_revendeur({"actif": 1, "fail_count": 1}, ["direct"] * 23 + ["echec"]) == "ko"   # dernière lecture ratée


def test_exit_ip_proxy_test_and_service_states(db):
    db.x("INSERT INTO proxys(nom,type,adresse) VALUES('NL','HTTP','nl.example:3128')")
    net = Net()
    net.add("proxy:nl.example:3128", "https://ipinfo.io/json",
            R(200, json.dumps({"ip": "203.0.113.9", "country_iso": "NL", "asn_org": "Hébergeur"})))
    rs = reseau(db, net)
    res = rs.tester_proxy(db.one("SELECT * FROM proxys"))
    p = db.one("SELECT * FROM proxys")
    assert res["ok"] and p["etat"] == "ok" and p["ip_sortie"] == "203.0.113.9" and p["latence_ms"] is not None
    net.down.add("proxy")
    rs.tester_proxy(p)
    assert db.one("SELECT etat FROM proxys")["etat"] == "ko" and rs.proxys_joignables() == []
    settings.put(db, "vpn.proxy", "http://127.0.0.1:9")            # port fermé
    assert rs.etat_vpn()["joignable"] is False and "vpn" in rs.etat_vpn()["message"]
    flare = Reseau(db, transport=lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError()), env={})
    assert flare.etat_flare()["joignable"] is False


def test_reponse_json_unwraps_browser_pre():
    assert Reponse(200, "<html><body><pre>[1, 2]</pre></body></html>").json() == [1, 2]


def test_everything_through_vpn_skips_vpn_rung_and_forces_flaresolverr(db):
    settings.put_many(db, {"vpn.tout": True, "flare.sortie": "directe", "flare.url": "http://fs:8191/v1"})
    net = Net()
    net.add("vpn", JSON_URL, R(403))                    # « direct » sort par le VPN, et il est refusé
    net.add("flare", JSON_URL, R(200, CAT))
    p = Passage(reseau(db, net), SRC)
    p.robots_actif = False
    assert "vpn" not in p.ordre and p.get(JSON_URL).status_code == 200 and p.actuel == "flare"
    assert [c[0] for c in net.calls] == ["vpn", "flare"]                          # aucune requête avec l'IP de l'hôte
    assert net.calls[-1][2]["proxy"] == {"url": VPN}                               # FlareSolverr forcé par le VPN


# ------------------------------------------------------------------ contrôle complet du 11/12/2026 (1.11.0)
def _serveur(handler):
    """Petit serveur HTTP local (127.0.0.1) pour essayer le vrai transport, sans Internet."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            handler(self)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_real_transport_caps_size_time_and_redirects(monkeypatch):
    """Audits sécurité (M4) et stabilité (H2) : un corps énorme ou envoyé au compte-gouttes ne tient plus un fil."""
    def handler(h):
        if h.path == "/gros":
            h.send_response(200); h.send_header("Content-Type", "text/html"); h.end_headers()
            for _ in range(40):
                h.wfile.write(b"x" * 65536)
        elif h.path == "/lent":
            h.send_response(200); h.send_header("Content-Type", "text/html"); h.end_headers()
            try:
                for _ in range(200):
                    h.wfile.write(b"x" * 10); h.wfile.flush(); time.sleep(0.02)
            except OSError:
                pass
        elif h.path == "/interne":
            h.send_response(302); h.send_header("Location", "http://169.254.169.254/latest/meta-data/"); h.end_headers()
        elif h.path == "/boucle":
            h.send_response(302); h.send_header("Location", "https://boutique.example/boucle"); h.end_headers()
        else:
            h.send_response(200); h.send_header("Content-Type", "text/html; charset=utf-8"); h.end_headers()
            h.wfile.write("<h1>Boîtier</h1>".encode())
    srv, base = _serveur(handler)
    try:
        s = requests.Session()
        r = network._requests_transport("GET", base + "/ok", session=s, timeout=2)
        assert r.status_code == 200 and r.text == "<h1>Boîtier</h1>" and r.history == []
        monkeypatch.setattr(network, "MAX_OCTETS", 200_000)
        with pytest.raises(network.TropVolumineux):
            network._requests_transport("GET", base + "/gros", session=s, timeout=2)
        monkeypatch.setattr(network, "ECHEANCE_MIN", 0.3)
        t0 = time.monotonic()
        with pytest.raises(network.TropLent):
            network._requests_transport("GET", base + "/lent", session=s, timeout=0.05)
        assert time.monotonic() - t0 < 2
        with pytest.raises(requests.exceptions.ConnectionError, match="redirection refusée"):
            network._requests_transport("GET", base + "/interne", session=s, timeout=2)
    finally:
        srv.shutdown()
    assert issubclass(network.TropVolumineux, requests.exceptions.ConnectionError)      # l'échelle le lit comme un échec
    assert issubclass(network.TropLent, requests.exceptions.Timeout)


def test_internal_addresses_are_never_fetched_as_shops(db):
    """Audit sécurité (M6) : une adresse saisie, importée ou reçue en redirection n'atteint pas le réseau local."""
    for u in ("http://169.254.169.254/latest", "http://127.0.0.1:8191/v1", "http://localhost/x", "http://gluetun:8000/",
              "http://192.168.1.87:8080/", "http://10.0.0.1/", "https://nas.lan/", "file:///etc/passwd", "ftp://x.example/",
              "http://[::1]/", "http://0.0.0.0/"):
        assert network.adresse_interne(u), u
    for u in ("https://www.kubii.com/fr/", "http://shop.example/p?a=1", "https://93.184.216.34/"):
        assert network.adresse_interne(u) is None, u
    net = Net()
    rs = reseau(db, net)
    with pytest.raises(network.Injoignable, match="Adresse refusée"):
        rs.get("direct", "x", "http://192.168.1.1/admin")
    assert net.calls == []                                           # aucune requête n'est partie


def test_gluetun_key_only_goes_to_the_expected_control_server(db):
    net = Net()
    rs = Reseau(db, transport=net, rythme=Rythme(sleep=lambda s: None),
                env={"PIPISTRELLE_GLUETUN_API_KEY": "cle-secrete", "PIPISTRELLE_VPN_CONTROLE": "http://gluetun:8000"})
    vus = []
    rs.transport = lambda method, url, **kw: vus.append((url, kw.get("headers"))) or R(200, "{}")
    rs._controle("GET", "/v1/publicip/ip")
    settings.put(db, "vpn.controle", "http://attaquant.example:8000")
    rs._controle("GET", "/v1/publicip/ip")
    assert vus[0] == ("http://gluetun:8000/v1/publicip/ip", {"X-API-Key": "cle-secrete"})
    assert vus[1] == ("http://attaquant.example:8000/v1/publicip/ip", {})


def test_robots_hostile_pattern_and_server_error(db):
    """Audits (M3, M9) : un motif à jokers ne gèle plus rien ; une erreur 5xx ne bannit plus le site un jour."""
    t0 = time.monotonic()
    rb = Robots("User-agent: *\nDisallow: /" + "*" * 60 + "!\nDisallow: /prive/*.php$\n")
    for _ in range(200):
        assert rb.allowed("https://x.example/" + "a" * 200)
    assert time.monotonic() - t0 < 1
    assert not rb.allowed("https://x.example/prive/a/b.php") and rb.allowed("https://x.example/prive/a/b.php?x=1")
    assert len(Robots("User-agent: *\n" + "Disallow: /x\n" * 5000).groups[0][1]) == 2000        # fichier démesuré : borné
    net = Net()
    rs = reseau(db, net)
    url = "https://shop.example/pi"
    net.add("direct", "https://shop.example/robots.txt", R(200, "User-agent: *\nDisallow: /prive\n"))
    rb, _ = rs.robots(url, lambda u: rs.get("direct", "x", u))
    assert not rb.allowed("https://shop.example/prive")
    origine = next(iter(rs._robots))
    rs._robots[origine] = (*rs._robots[origine][:2], time.time() - 90000, 86400)        # un jour a passé
    net.add("direct", "https://shop.example/robots.txt", R(502, "Bad Gateway"))
    rb, pourquoi = rs.robots(url, lambda u: rs.get("direct", "x", u))
    assert rb.allowed(url) and not rb.allowed("https://shop.example/prive") and "règles précédentes gardées" in pourquoi
    assert rs._robots[origine][3] == 900                               # relu dans 15 min, pas dans un jour
