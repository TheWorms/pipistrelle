"""Contrôle complet du 11/12/2026 (1.11.0) : corrections des audits de sécurité et de stabilité."""
import os
import threading
import time

import pytest

from aide import R, Net, reseau, sans_pause
from pipistrelle import __main__ as principal
from pipistrelle import auth, importer, settings
from pipistrelle.adapters import Result
from pipistrelle.alerts import Alertes
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.scanner import Scanner
from pipistrelle.web import create_app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MDP = "un-mot-de-passe-long"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for v in ("PIPISTRELLE_PUBLIC_URL", "PIPISTRELLE_PROXY_FIX", "PIPISTRELLE_TRUSTED_PROXY"):
        monkeypatch.delenv(v, raising=False)
    db = DB(str(tmp_path / "c.db"))
    sans_pause(db)
    importer.first_launch_import(db, f"{ROOT}/config.toml")
    auth.ensure_admin(db, "admin", MDP)
    net = Net()
    rs = reseau(db, net)
    cfg = load_config(None)
    cfg["scan"]["host_delay"] = 0
    sc = Scanner(cfg, db, Alertes(db, envoyer=lambda *a: None), reseau=rs)
    rs.R = sc.R
    app = create_app(cfg, db, scanner=sc, reseau=rs, data_dir=str(tmp_path / "data"))
    return db, net, app, sc


class Client:
    def __init__(self, app):
        self.c = app.test_client()
        self.csrf = self.c.get("/api/session").get_json()["csrf"]

    def login(self, mdp=MDP):
        r = self.c.post("/api/connexion", json={"utilisateur": "admin", "mot_de_passe": mdp},
                        headers={"X-CSRF-Token": self.csrf})
        if r.status_code == 200:
            self.csrf = r.get_json()["csrf"]
        return r

    def send(self, method, url, data=None, **kw):
        return self.c.open(url, method=method, json=data, headers={"X-CSRF-Token": self.csrf}, **kw)

    def get(self, url):
        return self.c.get(url)


# ------------------------------------------------------------------ scanner
def test_a_source_in_flight_is_never_submitted_twice(env):
    """Stabilité H1 : le bail de 10 min ne suffisait pas ; une source en file ou en cours n'est pas relancée."""
    db, net, app, sc = env
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    assert [d["id"] for d in sc._reserver("sources", [kubii])] == [kubii["id"]]
    assert sc._reserver("sources", [kubii]) == []                    # bail expiré ou non : elle est déjà en vol
    vus = []
    sc._safe(lambda s: vus.append(s["vendor"]), kubii, "sources")
    assert vus == ["Kubii"] and sc._reserver("sources", [kubii])     # la lecture finie, elle peut repartir
    sc._safe(lambda s: None, kubii, "sources")
    # supprimée, désactivée ou scanner en pause pendant qu'elle attendait dans la file : pas de lecture
    sc._reserver("sources", [kubii])
    db.x("UPDATE sources SET actif=0 WHERE id=?", (kubii["id"],))
    sc._safe(lambda s: vus.append("désactivée lue"), kubii, "sources")
    db.x("DELETE FROM sources WHERE id=?", (kubii["id"],))
    sc._reserver("sources", [kubii])
    sc._safe(lambda s: vus.append("supprimée lue"), kubii, "sources")
    assert vus == ["Kubii"] and not sc._en_vol


def test_the_task_reads_the_row_as_it_is_now_and_unexpected_errors_leave_a_trace(env):
    """Stabilité H1 et M5 : la tâche part de la ligne en base, pas d'une copie ancienne ; une erreur inattendue est
    notée, avec une attente, au lieu d'une boucle muette de 10 min."""
    db, net, app, sc = env
    pim = next(s for s in db.sources() if s["vendor"] == "Pimoroni")
    db.x("UPDATE sources SET fail_count=3 WHERE id=?", (pim["id"],))
    vus = []
    sc._reserver("sources", [pim])
    sc._safe(lambda s: vus.append(s["fail_count"]), pim, "sources")
    assert vus == [3]                                                 # la copie prise à la mise en file disait 0

    def casse(s):
        raise RuntimeError("canal d'alerte cassé")
    sc._reserver("sources", [pim])
    avant = int(time.time())
    sc._safe(casse, pim, "sources")
    row = db.one("SELECT * FROM sources WHERE id=?", (pim["id"],))
    assert row["fail_count"] == 4 and "Erreur interne : RuntimeError" in row["last_error"]
    assert row["next_check"] > avant + 600 and not sc._en_vol
    assert db.q("SELECT 1 FROM journal WHERE type='erreur' AND detail LIKE 'Erreur interne%'")


def test_first_failure_retries_soon_then_backs_off(env):
    """Stabilité M4 : après un seul passage raté, nouvel essai dans 10 min au plus, même à intervalle de 24 h."""
    db, net, app, sc = env
    settings.put(db, "scan.intervalle", 86400)
    settings.put(db, "scan.attente_max", 172800)
    now = time.time()
    assert now + 600 <= sc._next_check(1) <= now + 600 + 120
    assert now + 172800 <= sc._next_check(2) <= now + 172800 + 120     # puis deux intervalles, dans la limite réglée
    assert now + 172800 <= sc._next_check(5) <= now + 172800 + 120
    assert now + 86400 <= sc._next_check(0) <= now + 86400 + 120


def test_health_says_when_the_scanner_loop_is_silent(env):
    """Stabilité M2 : « sain » veut dire aussi que la boucle du scanner tourne."""
    db, net, app, sc = env
    c = app.test_client()
    assert c.get("/health").status_code == 200                        # scanner pas démarré (essais, commandes)
    sc.etat.update(demarre=int(time.time()) - 900, battement=time.time() - 5)
    assert c.get("/health").get_json()["ok"] is True
    sc.etat["battement"] = time.time() - 400
    r = c.get("/health")
    assert r.status_code == 503 and r.get_json()["scanner"].startswith("muet depuis 4")


def test_watchdog_exits_when_the_scanner_thread_is_dead():
    """Stabilité M2 : si le fil du scanner meurt, le processus sort pour que Docker le relance."""
    stop, sorties = threading.Event(), []
    mort = threading.Thread(target=lambda: None)
    mort.start(); mort.join()
    principal.chien_de_garde(stop, mort, periode=0.01, sortie=sorties.append)
    assert sorties == [1]
    vivant = threading.Thread(target=stop.wait, args=(5,), daemon=True)
    vivant.start()
    g = threading.Thread(target=principal.chien_de_garde, args=(stop, vivant, 0.01, sorties.append), daemon=True)
    g.start(); time.sleep(0.1); stop.set(); g.join(2)
    assert sorties == [1]                                             # fil vivant : pas de sortie


# ------------------------------------------------------------------ interface
def test_request_body_is_capped(env):
    """Sécurité H1 : aucune limite de taille n'existait (1 Gio accepté par waitress)."""
    db, net, app, sc = env
    c = Client(app)
    r = c.c.post("/api/connexion", data=b'{"utilisateur":"' + b"x" * (3 * 1024 * 1024) + b'"}',
                 headers={"X-CSRF-Token": c.csrf, "Content-Type": "application/json"})
    assert r.status_code == 413
    opts = principal.options_waitress()
    assert opts["max_request_body_size"] < 3 * 1024 * 1024
    from waitress.adjustments import Adjustments
    Adjustments(**opts)                                                # options acceptées par waitress


def test_logout_and_password_change_close_every_session(env):
    """Sécurité M2 : un cookie volé restait valable 14 jours, même après déconnexion ou changement de mot de passe."""
    db, net, app, sc = env
    a, b = Client(app), Client(app)
    assert a.login().status_code == 200 and b.login().status_code == 200
    assert a.get("/api/admin/reglages").status_code == 200 and b.get("/api/admin/reglages").status_code == 200
    a.send("POST", "/api/deconnexion")
    assert b.get("/api/admin/reglages").status_code == 401             # l'autre session est fermée aussi
    b = Client(app)
    b.login()
    a = Client(app)
    a.login()
    r = a.send("POST", "/api/admin/compte", {"actuel": MDP, "mot_de_passe": "un-autre-mot-de-passe"})
    assert r.status_code == 200
    assert a.get("/api/admin/reglages").status_code == 200             # celui qui change reste connecté
    assert b.get("/api/admin/reglages").status_code == 401             # les autres non


def test_login_limiter_counts_before_checking_and_forgets_old_addresses(env):
    """Sécurité L2 : cinq essais par adresse et par quart d'heure, comptés avant la vérification."""
    db, net, app, sc = env
    c = Client(app)
    codes = [c.login("faux-mot-de-passe").status_code for _ in range(7)]
    assert codes == [401] * 5 + [429] * 2
    assert c.login().status_code == 429                               # même le bon mot de passe attend
    r = c.c.post("/api/connexion", json={"utilisateur": "admin", "mot_de_passe": "x"},
                 headers={"X-CSRF-Token": "jeton-é-non-ascii"})
    assert r.status_code == 403                                       # et plus une erreur 500 (L6)


def test_protected_view_also_covers_the_old_feed_and_old_routes_show_followed_only(env):
    """Sécurité L1 : l'ancien flux /feed/ restait lisible en vue protégée ; /api/listings et /api/sources montraient
    les fiches non suivies et les revendeurs désactivés."""
    db, net, app, sc = env
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    l = {"vendor": "Kubii", "country": "FR", "product": "PI5", "sku": "", "description": "Raspberry Pi 5",
         "url": "https://kubii.example/pi5", "adapter": "x"}
    db.upsert_discovered(kubii["id"], l, Result(in_stock=True, price="80.00 EUR"), int(time.time()), first_scan=True)
    c = Client(app)
    assert len(c.get("/api/listings").get_json()) == 1 and c.get("/feed/").status_code == 200
    db.x("UPDATE listings SET suivi=0")
    assert c.get("/api/listings").get_json() == []
    db.x("UPDATE listings SET suivi=1")
    db.x("UPDATE sources SET actif=0 WHERE id=?", (kubii["id"],))
    assert c.get("/api/listings").get_json() == []
    assert "Kubii" not in [s["vendor"] for s in c.get("/api/sources").get_json()]
    settings.put(db, "acces.vue_publique", "protegee")
    assert c.get("/feed/").status_code == 401 and c.get("/feed.xml").status_code == 401
    assert c.get("/flux/tout.xml").status_code == 200                 # choix documenté : les lecteurs RSS ne se connectent pas
    assert c.get("/api/admin/journal?limite=-1").status_code == 401


def test_trusted_proxy_option(monkeypatch):
    """Sécurité M1 : avec PIPISTRELLE_TRUSTED_PROXY, seuls les en-têtes X-Forwarded-* de Caddy sont crus."""
    from waitress.adjustments import Adjustments
    monkeypatch.setenv("PIPISTRELLE_PROXY_FIX", "1")
    monkeypatch.delenv("PIPISTRELLE_TRUSTED_PROXY", raising=False)
    assert principal.options_waitress()["clear_untrusted_proxy_headers"] is False        # comme avant, avec un avertissement
    monkeypatch.setenv("PIPISTRELLE_TRUSTED_PROXY", "192.168.1.50")
    opts = principal.options_waitress()
    assert opts["trusted_proxy"] == "192.168.1.50" and opts["clear_untrusted_proxy_headers"] is True
    adj = Adjustments(**opts)
    assert adj.trusted_proxy == "192.168.1.50" and "x-forwarded-for" in adj.trusted_proxy_headers


# ------------------------------------------------------------------ pilotage : fichier .env
def test_env_values_cannot_smuggle_other_variables(tmp_path):
    """Sécurité M5 : « x\\ » en clé et « COMPOSE_FILE=… # » en pays écrivaient une autre variable dans le .env."""
    from pipistrelle.services import cle_wireguard, lire_env, regler_env, valeur_env
    for mauvais in ("x\\", "a'b", 'a"b', "a`b", "a$b", "a\nb", "a\rb", "a\x00b"):
        with pytest.raises(ValueError):
            valeur_env(mauvais)
    assert valeur_env("France, Netherlands") == "'France, Netherlands'" and valeur_env("abc+/=") == "abc+/="
    with pytest.raises(ValueError):
        cle_wireguard("x\\")
    assert cle_wireguard("A" * 43 + "=")
    env = tmp_path / ".env"
    env.write_text("# réglages\nWIREGUARD_PRIVATE_KEY='ancienne'\nSERVER_COUNTRIES=France\nAUTRE=1\n")
    os.chmod(env, 0o600)
    regler_env(str(env), {"SERVER_COUNTRIES": "Sweden"})
    assert env.read_text() == "# réglages\nWIREGUARD_PRIVATE_KEY='ancienne'\nSERVER_COUNTRIES=Sweden\nAUTRE=1\n"
    with pytest.raises(ValueError):
        regler_env(str(env), {"SERVER_COUNTRIES": "COMPOSE_FILE=/x.yml #\\"})
    assert lire_env(str(env))["WIREGUARD_PRIVATE_KEY"] == "ancienne"          # rien n'a été écrit, rien n'est perdu
    regler_env(str(env), {"SERVER_COUNTRIES": "F"})                           # contenu plus court : fichier raccourci
    assert env.read_text().endswith("SERVER_COUNTRIES=F\nAUTRE=1\n") and oct(env.stat().st_mode & 0o777) == "0o600"


# ------------------------------------------------------------------ imports, adresses, flux
def test_import_is_checked_before_anything_is_written(env):
    """Sécurité M7 : l'import contournait les contrôles des formulaires."""
    db, net, app, sc = env
    avant = (len(db.sources()), db.one("SELECT COUNT(*) AS n FROM familles")["n"])
    mauvais = {
        "couleur": '[[famille]]\nnom = "X"\ncle = "x"\ncouleur = "red;position:fixed;inset:0"\n',
        "file": '[[source]]\nvendor = "V"\ncountry = "FR"\nadapter = "html"\nurl = "file:///etc/passwd"\n',
        "interne": '[[source]]\nvendor = "V"\ncountry = "FR"\nadapter = "html"\nurl = "http://169.254.169.254/latest"\n',
        "intervalle": '[[source]]\nvendor = "V"\ncountry = "FR"\nadapter = "html"\nurl = "https://v.example/"\nintervalle = "abc"\n',
        "devise": '[[source]]\nvendor = "V"\ncountry = "FR"\nadapter = "html"\nurl = "https://v.example/"\ncurrency = "<img src=x>"\n',
        "methode": '[[source]]\nvendor = "V"\ncountry = "FR"\nadapter = "exec"\nurl = "https://v.example/"\n',
        "regex": '[[listing]]\nvendor = "V"\ncountry = "FR"\nproduct = "PI5"\nadapter = "css"\nurl = "https://v.example/p"\n'
                 'in_regex = "(a+)+("\n',
    }
    for nom, texte in mauvais.items():
        with pytest.raises(ValueError, match="Import refusé"):
            importer.import_text(db, '[[famille]]\nnom = "Bonne famille"\ncle = "bonne"\n' + texte)
        assert (len(db.sources()), db.one("SELECT COUNT(*) AS n FROM familles")["n"]) == avant, nom   # rien d'écrit
    # les réglages qui disent où envoyer requêtes et secrets ne s'importent pas ; les autres sont comptés
    proxy_avant = settings.get(db, "vpn.proxy")
    out = importer.import_text(db, '[reglages.vpn]\nproxy = "http://attaquant.example:8888"\ncontrole = "http://attaquant.example"\n'
                                   '[reglages.reseau]\nip_url = "http://attaquant.example/ip"\n[reglages.scan]\nintervalle = 900\n')
    assert settings.get(db, "vpn.proxy") == proxy_avant and settings.get(db, "reseau.ip_url").startswith("https://ipinfo.io")
    assert settings.get(db, "scan.intervalle") == 900 and out["reglages"] == 1
    c = Client(app)
    c.login()
    r = c.send("POST", "/api/admin/import", {"texte": mauvais["file"]})
    assert r.status_code == 400 and "Import refusé" in r.get_json()["erreur"]


def test_internal_addresses_refused_in_wizard_and_vendor_form(env):
    """Sécurité M6 : ni l'assistant ni le formulaire d'un revendeur n'acceptent une adresse du réseau local."""
    db, net, app, sc = env
    c = Client(app)
    c.login()
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    for u in ("http://192.168.1.87:8080/", "http://gluetun:8000/v1/publicip/ip", "http://169.254.169.254/"):
        r = c.send("PATCH", f"/api/admin/revendeurs/{kubii['id']}", {"url": u})
        assert r.status_code == 400 and "Adresse refusée" in r.get_json()["erreur"], u
        r = c.send("POST", "/api/admin/assistant", {"url": u})
        assert r.status_code == 400, u
    assert db.one("SELECT url FROM sources WHERE id=?", (kubii["id"],))["url"] == kubii["url"]
    assert not [x for x in net.calls if "192.168" in x[1] or "gluetun" in x[1] or "169.254" in x[1]]


def test_shop_supplied_links_and_feed_text_are_sanitised(env):
    """Sécurité L3 : un lien « javascript: » donné par une boutique partait dans les flux et les alertes ; un
    caractère de contrôle dans un titre rendait le flux illisible pour tout le monde."""
    from pipistrelle.adapters import _lien_du_site
    from pipistrelle.publique import escape
    o = "https://boutique.example"
    assert _lien_du_site("https://www.boutique.example/produit/pi5/", o) == "https://www.boutique.example/produit/pi5/"
    for mauvais in ("javascript:alert(1)", "data:text/html,x", "https://ailleurs.example/pi5", "", None):
        assert _lien_du_site(mauvais, o) == o
    assert escape("Pi 5 \x01\x0b<b> & co") == "Pi 5 &lt;b&gt; &amp; co"
    db, net, app, sc = env
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    l = {"vendor": "Kubii", "country": "FR", "product": "PI5", "sku": "", "description": "Raspberry Pi 5 \x01 8 Go",
         "url": "https://kubii.example/pi5", "adapter": "x"}
    now = int(time.time())
    db.upsert_discovered(kubii["id"], l, Result(in_stock=False, price="80.00 EUR"), now - 60, first_scan=True)
    db.upsert_discovered(kubii["id"], l, Result(in_stock=True, price="80.00 EUR"), now, first_scan=False)
    import xml.dom.minidom
    for chemin in ("/flux/tout.xml", "/feed.xml"):
        xml.dom.minidom.parseString(app.test_client().get(chemin).get_data())      # XML bien formé


# ------------------------------------------------------------------ alertes et fiches disparues
def test_failed_alert_is_retried_per_channel_then_given_up(tmp_path):
    """Stabilité H3 : une alerte dont l'envoi échouait (service de notification en panne) était perdue."""
    import json
    db = DB(str(tmp_path / "a.db"))
    horloge = [1_800_000_000]
    essais = []
    panne = {"oui": True}

    def envoyer(type_, champs, titre, corps, lien):
        essais.append((champs["nom"], titre))
        if champs["nom"] == "en-panne" and panne["oui"]:
            raise RuntimeError("service muet")
    al = Alertes(db, envoyer=envoyer, now=lambda: horloge[0])
    types = [r["type"] for r in db.q("SELECT type FROM canaux ORDER BY id")][:2]      # un canal par type
    for type_, nom in zip(types, ("ok", "en-panne")):
        db.x("UPDATE canaux SET champs=?, actif=1 WHERE type=?", (json.dumps({"nom": nom}), type_))
    db.x("UPDATE canaux SET actif=0 WHERE type NOT IN (?,?)", tuple(types))
    al._diffuser("🟢 Pi 5 en stock chez Kubii", "80 €", "https://kubii.example/pi5", "Kubii", None)
    assert [e[0] for e in essais] == ["ok", "en-panne"]
    assert db.one("SELECT COUNT(*) AS n FROM alertes_reprise")["n"] == 1         # seul le canal en panne est à reprendre
    assert al.tick() == 0 and len(essais) == 2                                  # pas avant 2 min
    horloge[0] += 130
    assert al.tick() == 0 and essais[-1][0] == "en-panne"                       # nouvel essai, encore en panne
    assert db.one("SELECT essais FROM alertes_reprise")["essais"] == 2
    horloge[0] += 310
    panne["oui"] = False
    assert al.tick() == 1 and [e[0] for e in essais].count("ok") == 1           # envoyée ; jamais en double sur « ok »
    assert db.one("SELECT COUNT(*) AS n FROM alertes_reprise")["n"] == 0
    assert db.q("SELECT 1 FROM journal WHERE detail LIKE '%à la reprise%'")
    # panne qui dure : abandon noté au journal après six essais
    panne["oui"] = True
    al._diffuser("🟢 Pi 4 en stock", "50 €", None, "Kubii", None)
    for _ in range(8):
        horloge[0] += 3700
        al.tick()
    assert db.one("SELECT COUNT(*) AS n FROM alertes_reprise")["n"] == 0
    assert db.q("SELECT 1 FROM journal WHERE type='erreur' AND detail LIKE '%abandonné sur%'")


def test_listing_gone_from_the_shelf_is_hidden_after_three_passes_and_comes_back(env):
    """Stabilité M8 : un produit retiré du rayon restait « en stock », avec l'heure du dernier passage."""
    db, net, app, sc = env
    kubii = next(s for s in db.sources() if s["vendor"] == "Kubii")
    now = int(time.time())
    ids = {}
    for code in ("PI5", "PI4"):
        l = {"vendor": "Kubii", "country": "FR", "product": code, "sku": "", "description": f"Raspberry {code}",
             "url": f"https://kubii.example/{code}", "adapter": "x"}
        _e, row = db.upsert_discovered(kubii["id"], l, Result(in_stock=True, price="80.00 EUR"), now, first_scan=True)
        ids[code] = row["id"]
    assert db.marquer_absences(kubii["id"], list(ids.values())) == []
    assert db.marquer_absences(kubii["id"], [ids["PI5"]]) == [] and db.marquer_absences(kubii["id"], [ids["PI5"]]) == []
    parties = db.marquer_absences(kubii["id"], [ids["PI5"]])                     # troisième passage sans la Pi 4
    assert [p["id"] for p in parties] == [ids["PI4"]]
    assert db.one("SELECT suivi, ecarte FROM listings WHERE id=?", (ids["PI4"],)) == {"suivi": 0, "ecarte": "disparue"}
    assert db.one("SELECT suivi, absences FROM listings WHERE id=?", (ids["PI5"],)) == {"suivi": 1, "absences": 0}
    c = Client(app)
    assert [f["modele"] for f in c.get("/api/fiches").get_json()["fiches"]] == ["PI5"]      # plus affichée « en stock »
    db.toucher_catalogue()                                                       # le catalogue change : elle ne revient pas
    assert db.one("SELECT suivi FROM listings WHERE id=?", (ids["PI4"],))["suivi"] == 0
    # une absence d'un seul passage (page lue à moitié) ne masque rien
    assert db.marquer_absences(kubii["id"], list(ids.values())) == []
    assert db.one("SELECT absences FROM listings WHERE id=?", (ids["PI4"],))["absences"] == 0
