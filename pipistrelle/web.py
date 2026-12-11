"""Interface web et API JSON.

- Routes publiques en lecture seule : page, fiches, familles, devise, flux (et les routes de la première
  version : /feed/, /api/listings, /api/sources). La vue publique peut être protégée (réglage).
- Routes d'administration sous /api/admin/ : session obligatoire, jeton CSRF sur toute requête qui modifie.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from functools import wraps
from typing import Optional

from flask import Flask, Response, abort, jsonify, render_template, request, session
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix

from . import __version__, alerts, auth, importer, publique, rates, settings
from .alerts import CHANNEL_TYPES, EVENEMENTS, Alertes
from .classify import Catalogue
from .config import CURRENCY
from .db import DB, NEVER
from .network import Reseau, adresse_interne, etat_revendeur
from .publique import escape      # échappement XML sans caractères de contrôle
from .services import ACTIONS, FOURNISSEURS, SERVICES, TYPES_VPN, Pilote
from .settings import ECHELONS, NOMS_ECHELONS
from .wizard import METHODES, Assistant

log = logging.getLogger("pipistrelle.web")

FILTERS = ("vendor", "country", "product")
PAYS = {"FR": "France", "UK": "Royaume-Uni", "DE": "Allemagne", "IT": "Italie", "NL": "Pays-Bas", "CN": "Chine",
        "AT": "Autriche", "BE": "Belgique", "ES": "Espagne", "PT": "Portugal", "CH": "Suisse", "US": "États-Unis",
        "SE": "Suède", "DK": "Danemark", "PL": "Pologne", "CA": "Canada", "AU": "Australie", "IE": "Irlande",
        "LU": "Luxembourg", "NO": "Norvège", "FI": "Finlande", "CZ": "Tchéquie", "SK": "Slovaquie", "HU": "Hongrie",
        "RO": "Roumanie", "GR": "Grèce", "TR": "Turquie", "IN": "Inde", "JP": "Japon", "KR": "Corée du Sud",
        "TW": "Taïwan", "HK": "Hong Kong", "MY": "Malaisie", "SG": "Singapour", "ZA": "Afrique du Sud",
        "BG": "Bulgarie", "HR": "Croatie", "SI": "Slovénie", "LT": "Lituanie", "LV": "Lettonie", "EE": "Estonie",
        "RS": "Serbie", "IS": "Islande", "MT": "Malte", "CY": "Chypre", "MX": "Mexique"}
RESULTATS = {"direct": "o", "repare": "f", "partiel": "w", "echec": "k"}


class SessionHttps(SecureCookieSessionInterface):
    """Cookie de session « Secure » dès que la requête arrive en HTTPS (directement ou par Caddy)."""

    def get_cookie_secure(self, app) -> bool:
        return bool(app.config["SESSION_COOKIE_SECURE"]) or request.is_secure


class Taches:
    """Petites tâches de fond de l'administration (lecture d'un revendeur, test de tous)."""

    def __init__(self):
        self.t: dict = {}
        self.lock = threading.Lock()

    def lancer(self, fn, *args, avec_tache: bool = False) -> str:
        tid = secrets.token_urlsafe(8)
        with self.lock:
            for vieux in [k for k, v in self.t.items() if time.time() - v["cree"] > 6 * 3600 and v["statut"] != "en_cours"]:
                del self.t[vieux]               # les tâches finies depuis plus de 6 h ne s'accumulent pas
            self.t[tid] = {"id": tid, "statut": "en_cours", "resultat": None, "cree": time.time()}

        def run():
            try:
                self.t[tid]["resultat"] = fn(*args, self.t[tid]) if avec_tache else fn(*args)
                self.t[tid]["statut"] = "fini"
            except Exception as e:
                log.exception("tâche")
                self.t[tid].update(statut="erreur", resultat=f"{type(e).__name__} : {e}")
        threading.Thread(target=run, daemon=True).start()
        return tid


def duree_txt(secondes: int) -> str:
    """600 → « 10 min », 3600 → « 1 h », 5400 → « 1 h 30 », 172800 → « 48 h »."""
    m = int(secondes) // 60
    return f"{m} min" if m < 60 else f"{m // 60} h" + (f" {m % 60:02d}" if m % 60 else "")


MAX_REQUETE = 2 * 1024 * 1024       # octets : corps d'une requête (avant la 1.11.0 : aucune limite, 1 Gio par waitress)


def create_app(cfg: dict, db: DB, scanner=None, reseau: Optional[Reseau] = None, alertes: Optional[Alertes] = None,
               assistant: Optional[Assistant] = None, data_dir: Optional[str] = None,
               pilote: Optional[Pilote] = None) -> Flask:
    app = Flask(__name__)
    proxies = int(os.environ.get("PIPISTRELLE_PROXY_FIX", "0") or 0)
    if proxies > 0:   # derrière un reverse proxy (Caddy) : X-Forwarded-For, -Proto et -Host sont pris en compte
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)
    app.session_interface = SessionHttps()
    data_dir = data_dir or os.path.dirname(os.path.abspath(db.path))
    app.secret_key = auth.secret_key(data_dir)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUETE      # une requête n'a jamais besoin de plus (import compris)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_NAME="pipistrelle",
                      SESSION_COOKIE_SECURE=os.environ.get("PIPISTRELLE_COOKIE_SECURE", "") in ("1", "oui", "true"),
                      PERMANENT_SESSION_LIFETIME=timedelta(days=14), JSON_SORT_KEYS=False)
    app.json.ensure_ascii = False
    reseau = reseau or (scanner.reseau if scanner is not None and scanner.reseau is not None else Reseau(db))
    alertes = alertes or Alertes(db)
    assistant = assistant or Assistant(db, reseau, scanner)
    pilote = pilote or Pilote()
    taches = Taches()
    echecs_connexion: dict = {}
    verrou_connexion = threading.Lock()
    services_cache: dict = {"ts": 0, "val": None}
    url_publique = os.environ.get("PIPISTRELLE_PUBLIC_URL", "").strip()
    sortie_ip: dict = {"direct": None, "vpn": None, "ts": 0}
    sortie = sortie_ip

    def releve_sortie(resultats: Optional[list] = None) -> None:
        """IP de sortie (direct et VPN) gardée en mémoire pour la barre du haut ; relevée toutes les 30 min."""
        if resultats is None:
            resultats = [reseau.ip_sortie("direct")]
            if reseau.etat_vpn().get("joignable"):
                resultats.append(reseau.ip_sortie("vpn"))
        if not any(r.get("ok") and r.get("echelon") == "vpn" for r in resultats):
            sortie["vpn"] = None        # le VPN n'a pas répondu à ce relevé : la pastille ne le dit plus actif
        for r in resultats:
            if r.get("ok"):
                sortie[r["echelon"]] = {"ip": r["ip"], "pays": (r.get("pays") or "").upper()[:2], "ts": int(time.time())}
        sortie["ts"] = time.time()

    def sortie_periodique() -> None:
        if time.time() - sortie["ts"] >= 1800:
            releve_sortie()

    purge = {"ts": 0.0}

    def purge_periodique() -> None:
        """Journal et passages : lignes plus vieilles que le réglage, retirées quatre fois par jour."""
        if time.time() - purge["ts"] >= 21600:
            purge["ts"] = time.time()
            res = db.purger_journaux(int(settings.get(db, "journal.conservation") or 0))
            if res["journal"] or res["passages"]:
                log.info("journal purgé : %s lignes, %s passages", res["journal"], res["passages"])

    flare = {"menage": 0.0, "taille": 0.0}
    FLARE_TAILLE_MAX_MO = 2048

    def flare_periodique() -> None:
        """FlareSolverr : sessions qui dorment fermées toutes les 10 min ; avec le pilotage, conteneur recréé toutes
        les heures au plus s'il a dépassé 2 Go (fichiers de Chrome : 12,5 Go le 11/12/2026, disque du CT plein)."""
        now = time.time()
        if not settings.get(db, "flare.url"):
            return
        if now - flare["menage"] >= 600:
            flare["menage"] = now
            n = reseau.flare_menage()
            if n:
                log.info("FlareSolverr : %s session(s) fermée(s)", n)
        if now - flare["taille"] >= 3600 and pilote.actif()[0]:
            flare["taille"] = now
            mo = pilote.taille_mo("flare")
            if mo is not None and mo > FLARE_TAILLE_MAX_MO:
                try:
                    pilote.recreer("flare")
                    reseau._flare_sessions.clear()
                    db.journal("acces", f"FlareSolverr recréé : {mo / 1024:.1f} Go de fichiers temporaires rendus "
                                        "au disque", "Services")
                except Exception as e:      # ne jamais arrêter le scanner pour ça
                    log.warning("FlareSolverr non recréé : %s", e)

    if scanner is not None and hasattr(scanner, "taches"):
        scanner.taches.append(sortie_periodique)
        scanner.taches.append(purge_periodique)
        scanner.taches.append(flare_periodique)
    app.extensions["flare_periodique"] = flare_periodique
    app.extensions["pipistrelle"] = {"reseau": reseau, "alertes": alertes, "assistant": assistant, "taches": taches,
                                     "sortie": sortie, "releve_sortie": releve_sortie}

    # ------------------------------------------------------------------ sécurité
    @app.after_request
    def entetes(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                                "base-uri 'none'; form-action 'self'")
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=2592000")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.before_request
    def csrf():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        if (request.content_length or 0) > MAX_REQUETE:
            return jsonify(erreur="Requête trop volumineuse"), 413
        sent = request.headers.get("X-CSRF-Token", "")
        good = session.get("csrf", "")
        if not good or not hmac.compare_digest(sent.encode("utf-8", "replace"), good.encode("utf-8")):
            return jsonify(erreur="Jeton CSRF manquant ou invalide : recharge la page"), 403
        return None

    def connecte() -> bool:
        return (bool(session.get("admin")) and session.get("admin") == auth.admin_user(db)
                and session.get("ep") == auth.epoque(db))

    def admin(fn):
        @wraps(fn)
        def wrapped(*a, **kw):
            if not connecte():
                return jsonify(erreur="Connexion requise"), 401
            try:
                return fn(*a, **kw)
            except ValueError as e:
                return jsonify(erreur=str(e)), 400
            except KeyError as e:
                return jsonify(erreur=str(e).strip("'\"")), 404
            except PermissionError as e:
                return jsonify(erreur=str(e)), 403
        return wrapped

    def public(fn):
        @wraps(fn)
        def wrapped(*a, **kw):
            if settings.get(db, "acces.vue_publique") == "protegee" and not connecte():
                return jsonify(erreur="Vue protégée : connexion requise"), 401
            return fn(*a, **kw)
        return wrapped

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def base_url() -> str:
        return url_publique or request.host_url

    # ------------------------------------------------------------------ page
    @app.get("/")
    def index():
        theme = {"clair": "light", "sombre": "dark"}.get(settings.get(db, "affichage.theme"), "")
        return render_template("index.html", version=__version__, theme=theme)

    @app.get("/health")
    def health():
        # « sain » veut dire aussi : la boucle du scanner tourne (elle bat toutes les 5 s, même en pause)
        muet = None
        if scanner is not None and scanner.etat.get("demarre"):
            muet = int(time.time() - (scanner.etat.get("battement") or scanner.etat["demarre"]))
        if muet is not None and muet > 180:
            return jsonify(ok=False, version=__version__, scanner=f"muet depuis {muet} s"), 503
        return jsonify(ok=True, version=__version__, listings=db.count(), sources=len(db.sources()))

    # ------------------------------------------------------------------ session
    @app.get("/api/session")
    def api_session():
        if not session.get("csrf"):
            session["csrf"] = secrets.token_urlsafe(32)
        return jsonify(connecte=connecte(), utilisateur=session.get("admin") if connecte() else None,
                       csrf=session["csrf"], compte=auth.admin_user(db) is not None,
                       vue_publique=settings.get(db, "acces.vue_publique"), version=__version__)

    @app.post("/api/connexion")
    def api_connexion():
        try:
            ip = str(ipaddress.ip_address(request.remote_addr or ""))
        except ValueError:
            ip = "?"                          # jamais un texte libre dans le journal
        now = time.time()
        with verrou_connexion:                # l'essai est compté avant d'être vérifié : pas de rafale en parallèle
            for k in [k for k, v in echecs_connexion.items() if not v or now - v[-1] >= 900]:
                del echecs_connexion[k]
            recent = [t for t in echecs_connexion.get(ip, []) if now - t < 900]
            if len(recent) >= 5:
                return jsonify(erreur="Trop d'essais : réessaie dans quelques minutes"), 429
            echecs_connexion[ip] = recent + [now]
        d = body()
        if not auth.check_login(db, str(d.get("utilisateur", "")), str(d.get("mot_de_passe", ""))):
            db.journal("acces", f"Connexion refusée depuis {ip}", "Administration")
            return jsonify(erreur="Identifiant ou mot de passe incorrect"), 401
        with verrou_connexion:
            echecs_connexion.pop(ip, None)
        session.clear()
        session.permanent = True
        session["admin"] = auth.admin_user(db)
        session["ep"] = auth.epoque(db)
        session["csrf"] = secrets.token_urlsafe(32)
        return jsonify(ok=True, csrf=session["csrf"], utilisateur=session["admin"])

    @app.post("/api/deconnexion")
    def api_deconnexion():
        if connecte():
            auth.epoque(db, nouvelle=True)    # ferme toutes les sessions de l'administrateur, pas seulement celle-ci
        session.clear()
        session["csrf"] = secrets.token_urlsafe(32)
        return jsonify(ok=True, csrf=session["csrf"])

    # ------------------------------------------------------------------ public
    def services() -> dict:
        if time.time() - services_cache["ts"] > 30 or services_cache["val"] is None:
            try:
                services_cache["val"] = {"vpn": reseau.etat_vpn(), "flare": reseau.etat_flare()}
            except Exception as e:
                services_cache["val"] = {"vpn": {"joignable": False, "message": str(e)},
                                         "flare": {"joignable": False, "message": str(e)}}
            services_cache["ts"] = time.time()
        return services_cache["val"]

    @app.get("/api/etat")
    @public
    def api_etat():
        actif = scanner.actif() if scanner is not None else bool(settings.get(db, "scan.actif"))
        nxt = db.one("SELECT MIN(next_check) AS n FROM sources WHERE actif=1 AND next_check<?", (NEVER,))["n"]
        dernier = db.one("SELECT MAX(last_checked) AS m FROM sources")["m"]
        via = db.q("SELECT acces, COUNT(*) AS n FROM sources WHERE actif=1 GROUP BY acces")
        sortie_txt = "VPN" if settings.get(db, "vpn.tout") else "directe"
        # bouclier de la pastille : vert si le VPN a répondu au dernier relevé, rouge s'il n'a pas répondu, neutre avant
        vpn_actif = None if not settings.get(db, "vpn.tout") or not sortie_ip["ts"] else sortie_ip["vpn"] is not None
        ip = None
        if connecte():   # l'IP de sortie n'est montrée qu'à l'administrateur
            canal = "vpn" if settings.get(db, "vpn.tout") and sortie_ip["vpn"] else "direct"
            if sortie_ip[canal]:
                ip = {**sortie_ip[canal], "via": canal, "vpn": sortie_ip["vpn"]}
        return jsonify(scanner=actif, prochain=nxt, dernier=dernier, maintenant=int(time.time()), sortie=sortie_txt,
                       vpn_actif=vpn_actif, sortie_ip=ip, pleine_largeur=bool(settings.get(db, "affichage.pleine_largeur")),
                       vpn_pays=os.environ.get("PIPISTRELLE_VPN_PAYS", ""),
                       acces={r["acces"]: r["n"] for r in via}, intervalle=intervalle_general(),
                       revendeurs=sum(r["n"] for r in via))

    @app.get("/api/fiches")
    @public
    def api_fiches():
        info = rates.info(db)
        fiches = publique.fiches(db, info["taux"])
        actifs = db.q("SELECT id, vendor, country, acces FROM sources WHERE actif=1 ORDER BY vendor")
        return jsonify(fiches=fiches, revendeurs=[{"id": s["id"], "nom": s["vendor"], "pays": s["country"],
                                                   "acces": s["acces"]} for s in actifs],
                       familles=familles_publiques(), devise=info, pays=PAYS, maintenant=int(time.time()),
                       affichage={k.split(".", 1)[1]: settings.get(db, k) for k in settings.defaults()
                                  if k.startswith("affichage.mur")})

    def familles_publiques() -> list:
        fams = db.q("SELECT cle, nom, couleur, active FROM familles ORDER BY rang, nom")
        mods = db.q("SELECT code, nom, famille, actif FROM modeles ORDER BY rang, code")
        return [{**f, "active": bool(f["active"]),
                 "modeles": [{"code": m["code"], "nom": m["nom"], "actif": bool(m["actif"])}
                             for m in mods if m["famille"] == f["cle"]]} for f in fams]

    @app.get("/api/familles")
    @public
    def api_familles():
        return jsonify([f for f in familles_publiques() if f["active"]])

    @app.get("/api/devise")
    @public
    def api_devise():
        return jsonify(rates.info(db))

    @app.get("/api/flux")
    @public
    def api_flux():
        liste = publique.fiches(db)
        return jsonify([{"nom": f["nom"], "cle": f["cle"], "url": f"{base_url().rstrip('/')}/flux/{f['cle']}.xml",
                         "en_stock": publique.compte_flux(db, f, liste), **publique.flux_filtres(f)}
                        for f in db.q("SELECT * FROM flux ORDER BY id")])

    @app.get("/flux/<cle>.xml")      # choix documenté : lisible sans connexion, un lecteur RSS ne se connecte pas
    def flux_xml(cle):
        f = db.one("SELECT * FROM flux WHERE cle=?", (cle,))
        if f is None:
            abort(404)
        return Response(publique.rss(db, f, base_url()), mimetype="application/rss+xml")

    # --------------------------------------------------- routes de la première version
    def filters() -> dict:
        return {k: request.args.get(k, "") for k in FILTERS}

    @app.get("/api/listings")
    @public
    def api_listings():
        actives = {s["id"] for s in db.sources() if s.get("actif", 1)}
        return jsonify([l for l in db.listings(filters()) if l.get("suivi", 1)
                        and (l.get("source_id") is None or l["source_id"] in actives)])

    @app.get("/api/sources")
    @public
    def api_sources():
        keys = ("vendor", "country", "adapter", "url", "last_checked", "last_ok", "found", "last_error")
        return jsonify([{k: s.get(k) for k in keys} for s in db.sources() if s.get("actif", 1)])

    @app.get("/feed/")
    @app.get("/feed.xml")
    @public
    def feed():
        f = filters()
        items = []
        for e in db.events(f, limit=60):
            title = f"Stock Alert ({e['country']}): {e['description']} is In Stock at {e['vendor']}"
            desc = title + (f". {e['eqty']} units in stock." if e["eqty"] else "")
            if e["eprice"]:
                desc += f" Price: {e['eprice']}."
            pub = format_datetime(datetime.fromtimestamp(e["ts"], tz=timezone.utc), usegmt=True)
            items.append(
                "<item>"
                f"<title>{escape(title)}</title><link>{escape(e['url'])}</link>"
                f"<description>{escape(desc)}</description><pubDate>{pub}</pubDate>"
                f"<guid isPermaLink=\"false\">pipistrelle-{e['eid']}</guid>"
                f"<category>{escape(e['product'])}</category></item>"
            )
        now = format_datetime(datetime.now(timezone.utc), usegmt=True)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            "<title>Pipistrelle - alertes de stock</title>"
            f"<link>{escape(request.host_url)}</link>"
            "<description>Alertes de stock Raspberry Pi</description>"
            f"<lastBuildDate>{now}</lastBuildDate>{''.join(items)}</channel></rss>"
        )
        return Response(xml, mimetype="application/rss+xml")

    # ================================================================ administration
    # ----------------------------------------------------------------- revendeurs
    def intervalle_general() -> int:
        """Réglage général des passages, lu comme le scanner le lit (base, sinon config.toml, sinon défaut)."""
        return int(scanner.R("scan.intervalle") if scanner is not None else settings.get(db, "scan.intervalle"))

    def vue_revendeur(s: dict, detail: bool = True) -> dict:
        s = DB.full_row(s)
        res = [r["resultat"] for r in db.q("SELECT resultat FROM passages WHERE source_id=? ORDER BY id DESC "
                                           "LIMIT 24", (s["id"],))][::-1]
        fiches = db.one("SELECT COUNT(*) AS n, SUM(in_stock=1) AS e FROM listings WHERE source_id=? AND suivi=1",
                        (s["id"],))
        out = {"id": s["id"], "nom": s["vendor"], "pays": s["country"], "url": s["url"], "adapter": s["adapter"],
               "methode": METHODES.get(s["adapter"], s["adapter"]), "acces": s["acces"] or "direct",
               "acces_mode": s.get("acces_mode") or "auto", "actif": bool(s.get("actif", 1)),
               "devise": s.get("currency") or CURRENCY.get(s["country"], "EUR"),
               "intervalle": int((s.get("intervalle") or intervalle_general()) // 60),
               "intervalle_applique": max(intervalle_general(), int(s.get("intervalle") or 0)) // 60,
               "historique": "".join(RESULTATS.get(r, "") for r in res), "score": s.get("score"),
               "etat": etat_revendeur(s, res), "fiches": fiches["n"] or 0, "en_stock": fiches["e"] or 0,
               "erreur": s.get("last_error"), "dernier": s.get("last_checked"), "dernier_ok": s.get("last_ok"),
               "familles": json.loads(s.get("familles") or "[]"), "echelons": json.loads(s.get("echelons") or "[]"),
               "reparer": bool(s.get("reparer", 1)), "retour_direct": bool(s.get("retour_direct", 1)),
               "alertes": s.get("alertes") or "regles",
               "passages": {k: res.count(k) for k in ("direct", "repare", "partiel", "echec")}}
        if detail:
            out["journal"] = db.q("SELECT ts, type, detail FROM journal WHERE source_id=? ORDER BY id DESC LIMIT 4",
                                  (s["id"],))
            out["familles_vues"] = sorted({r["famille"] for r in db.q(
                "SELECT DISTINCT m.famille FROM listings l JOIN modeles m ON m.code=l.product WHERE l.source_id=?",
                (s["id"],))})
        return out

    @app.get("/api/admin/revendeurs")
    @admin
    def adm_revendeurs():
        rows = [vue_revendeur(s) for s in db.q("SELECT * FROM sources ORDER BY vendor COLLATE NOCASE")]
        dernier = db.one("SELECT MAX(last_checked) AS m FROM sources WHERE actif=1")["m"]
        return jsonify(revendeurs=rows, dernier=dernier, maintenant=int(time.time()), pays=PAYS,
                       vpn_tout=bool(settings.get(db, "vpn.tout")),
                       echelons=[{"cle": e, "nom": NOMS_ECHELONS[e]} for e in ECHELONS], methodes=METHODES,
                       familles=db.q("SELECT cle, nom, couleur FROM familles ORDER BY rang"))

    @app.get("/api/admin/revendeurs/<sid>")
    @admin
    def adm_revendeur(sid):
        s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        if s is None:
            raise KeyError("Revendeur introuvable")
        return jsonify(vue_revendeur(s))

    @app.patch("/api/admin/revendeurs/<sid>")
    @admin
    def adm_revendeur_maj(sid):
        s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        if s is None:
            raise KeyError("Revendeur introuvable")
        d = body()
        sets, params = {}, json.loads(s["params"] or "{}")
        if "actif" in d:
            sets["actif"] = 1 if d["actif"] else 0
            db.journal("acces", "Revendeur activé" if d["actif"] else "Revendeur désactivé", s["vendor"], sid)
        if "nom" in d:
            nom = str(d["nom"]).strip()
            if not nom:
                raise ValueError("Nom vide")
            sets["vendor"] = nom
        if "url" in d:
            if not str(d["url"]).startswith(("http://", "https://")):
                raise ValueError("Adresse attendue : https://…")
            if adresse_interne(str(d["url"]).strip()):
                raise ValueError("Adresse refusée : " + adresse_interne(str(d["url"]).strip()))
            sets["url"] = str(d["url"]).strip()
        if "adapter" in d:
            if d["adapter"] not in METHODES:
                raise ValueError("Méthode inconnue")
            sets["adapter"] = d["adapter"]
        if "intervalle" in d:
            iv = int(d["intervalle"])
            if iv < 2:
                raise ValueError("Intervalle trop court : 2 min au minimum")
            sets["intervalle"] = iv * 60
        if "pays" in d:
            sets["country"] = str(d["pays"]).upper()[:3]
        if "devise" in d:
            params["currency"] = str(d["devise"]).upper()[:3]
        if "familles" in d:
            known = {f["cle"] for f in db.q("SELECT cle FROM familles")}
            sets["familles"] = json.dumps([f for f in d["familles"] if f in known])
        if "acces" in d:
            if d["acces"] not in (*ECHELONS, "auto"):
                raise ValueError("Accès inconnu")
            if d["acces"] != "auto":
                sets["acces"] = d["acces"]
        if "reparer" in d:
            sets["reparer"] = 1 if d["reparer"] else 0
        if "retour_direct" in d:
            sets["retour_direct"] = 1 if d["retour_direct"] else 0
        if "alertes" in d:
            sets["alertes"] = "jamais" if d["alertes"] == "jamais" else "regles"
        sets["params"] = json.dumps(params, ensure_ascii=False)
        sets["modifie"] = int(time.time())
        db.x("UPDATE sources SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), sid))
        if "intervalle" in sets:
            db.reprogrammer_sources(intervalle_general(), int(time.time()), sid)
        if "vendor" in sets or "country" in sets:
            new = db.one("SELECT vendor, country FROM sources WHERE id=?", (sid,))
            db.x("UPDATE listings SET vendor=?, country=? WHERE source_id=?", (new["vendor"], new["country"], sid))
        return jsonify(vue_revendeur(db.one("SELECT * FROM sources WHERE id=?", (sid,))))

    @app.delete("/api/admin/revendeurs/<sid>")
    @admin
    def adm_revendeur_suppr(sid):
        s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        if s is None:
            raise KeyError("Revendeur introuvable")
        with db.lock, db.conn:
            db.conn.execute("DELETE FROM events WHERE listing_id IN (SELECT id FROM listings WHERE source_id=?)", (sid,))
            db.conn.execute("DELETE FROM listings WHERE source_id=?", (sid,))
            db.conn.execute("DELETE FROM passages WHERE source_id=?", (sid,))
            db.conn.execute("DELETE FROM sources WHERE id=?", (sid,))
        db.journal("acces", "Revendeur supprimé", s["vendor"])
        return jsonify(ok=True)

    def lire_revendeur(sid: str) -> dict:
        if scanner is None:
            raise ValueError("Scanner indisponible")
        s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        n = scanner.check_source(DB.full_row(s))
        s2 = db.one("SELECT * FROM sources WHERE id=?", (sid,))
        last = db.one("SELECT resultat, acces FROM passages WHERE source_id=? ORDER BY id DESC LIMIT 1", (sid,))
        db.journal("acces", f"Lecture manuelle via {NOMS_ECHELONS.get(last['acces'], last['acces'])} : {n} fiches"
                   + (f" ({s2['last_error']})" if s2["last_error"] else ""), s["vendor"], sid)
        return {"fiches": n, "resultat": last["resultat"]}

    @app.post("/api/admin/revendeurs/<sid>/lire")
    @admin
    def adm_lire(sid):
        if db.one("SELECT 1 AS x FROM sources WHERE id=?", (sid,)) is None:
            raise KeyError("Revendeur introuvable")
        return jsonify(tache=taches.lancer(lire_revendeur, sid))

    def tester_tous(tache: Optional[dict] = None) -> dict:
        """Lit chaque revendeur actif, l'un après l'autre ; la progression est suivie par l'interface."""
        out = {"direct": 0, "repare": 0, "partiel": 0, "echec": 0}
        actifs = db.q("SELECT id FROM sources WHERE actif=1 ORDER BY vendor COLLATE NOCASE")
        prog = {"total": len(actifs), "en_cours": None, "faits": {}}
        if tache is not None:
            tache["progression"] = prog
        for s in actifs:
            prog["en_cours"] = s["id"]
            try:
                r = lire_revendeur(s["id"])
            except Exception as e:      # un revendeur en panne n'arrête pas le test des autres
                log.exception("test de %s", s["id"])
                r = {"fiches": 0, "resultat": "echec", "erreur": f"{type(e).__name__} : {e}"}
            prog["faits"][s["id"]] = r
            out[r["resultat"]] = out.get(r["resultat"], 0) + 1
        prog["en_cours"] = None
        db.journal("acces", f"Test complet : {out['direct']} directs, {out['repare']} réparés, {out['partiel']} "
                            f"partiels, {out['echec']} échecs", "Tous")
        return out

    @app.post("/api/admin/revendeurs/tester")
    @admin
    def adm_tester_tous():
        return jsonify(tache=taches.lancer(tester_tous, avec_tache=True))

    @app.get("/api/admin/taches/<tid>")
    @admin
    def adm_tache(tid):
        t = taches.t.get(tid)
        if t is None:
            raise KeyError("Tâche inconnue")
        return jsonify(t)

    # ----------------------------------------------------------------- assistant
    @app.post("/api/admin/assistant")
    @admin
    def adm_assistant():
        d = body()
        return jsonify(id=assistant.lancer(str(d.get("url", "")), d.get("echelons"), d.get("source_id")))

    @app.get("/api/admin/assistant/<tid>")
    @admin
    def adm_assistant_etat(tid):
        return jsonify(assistant.etat(tid))

    @app.post("/api/admin/assistant/<tid>/lecture")
    @admin
    def adm_assistant_lecture(tid):
        return jsonify(assistant.appliquer(tid, body().get("selecteurs") or {}))

    @app.post("/api/admin/assistant/<tid>/page")
    @admin
    def adm_assistant_page(tid):
        return jsonify(assistant.ajouter_page(tid, str(body().get("url", ""))))

    @app.post("/api/admin/assistant/<tid>/enregistrer")
    @admin
    def adm_assistant_enregistrer(tid):
        return jsonify(source_id=assistant.enregistrer(tid, body()))

    # ----------------------------------------------------------------- cartes
    @app.get("/api/admin/cartes")
    @admin
    def adm_cartes():
        stats = {r["product"]: r for r in db.q(
            "SELECT l.product, COUNT(*) AS n, SUM(l.in_stock=1) AS e FROM listings l LEFT JOIN sources s "
            "ON s.id=l.source_id WHERE l.suivi=1 AND (s.id IS NULL OR s.actif=1) GROUP BY l.product")}
        vendeurs = db.q("SELECT DISTINCT m.famille, l.vendor, s.country FROM listings l JOIN modeles m ON m.code=l.product "
                        "LEFT JOIN sources s ON s.id=l.source_id WHERE l.suivi=1 AND (s.id IS NULL OR s.actif=1)")
        mots = {r["code"]: json.loads(r["mots_cles"]) for r in db.q("SELECT code, mots_cles FROM modeles")}
        fams = familles_publiques()
        for f in fams:
            for m in f["modeles"]:
                st = stats.get(m["code"]) or {}
                m.update(fiches=st.get("n") or 0, en_stock=st.get("e") or 0, mots_cles=mots.get(m["code"], []))
            f["fiches"] = sum(m["fiches"] for m in f["modeles"])
            f["en_stock"] = sum(m["en_stock"] for m in f["modeles"])
            pays = {}       # revendeur → pays, pour le coin boutique du bloc
            for v in vendeurs:
                if v["famille"] == f["cle"]:
                    pays[v["vendor"]] = pays.get(v["vendor"]) or v["country"] or ""
            f["revendeurs"] = sorted(pays)
            f["boutiques"] = [{"nom": n, "pays": pays[n]} for n in f["revendeurs"]]
        return jsonify(familles=fams, exclusions=[r["mot"] for r in db.q("SELECT mot FROM exclusions ORDER BY rowid")])

    @app.post("/api/admin/familles")
    @admin
    def adm_famille_ajout():
        d = body()
        nom = str(d.get("nom", "")).strip()
        if not nom:
            raise ValueError("Nom de famille vide")
        cle = importer.slug(nom).replace("-", "")[:10] or "famille"
        while db.one("SELECT 1 AS x FROM familles WHERE cle=?", (cle,)):
            cle += "x"
        rang = (db.one("SELECT MAX(rang) AS r FROM familles")["r"] or 0) + 1
        db.x("INSERT INTO familles(cle,nom,couleur,active,rang) VALUES(?,?,?,1,?)",
             (cle, nom, _couleur(d.get("couleur")), rang))
        db.toucher_catalogue()
        db.journal("acces", f"Famille ajoutée : {nom}", "Catalogue")
        return jsonify(cle=cle)

    @app.patch("/api/admin/familles/<cle>")
    @admin
    def adm_famille_maj(cle):
        f = db.one("SELECT * FROM familles WHERE cle=?", (cle,))
        if f is None:
            raise KeyError("Famille introuvable")
        d = body()
        if "nom" in d and str(d["nom"]).strip():
            db.x("UPDATE familles SET nom=? WHERE cle=?", (str(d["nom"]).strip(), cle))
        if "couleur" in d:
            db.x("UPDATE familles SET couleur=? WHERE cle=?", (_couleur(d["couleur"]), cle))
        if "active" in d:
            db.x("UPDATE familles SET active=? WHERE cle=?", (1 if d["active"] else 0, cle))
            db.journal("acces", f"Famille {f['nom']} {'affichée' if d['active'] else 'masquée'}", "Catalogue")
        db.toucher_catalogue()
        return jsonify(ok=True)

    @app.delete("/api/admin/familles/<cle>")
    @admin
    def adm_famille_suppr(cle):
        if db.one("SELECT 1 AS x FROM modeles WHERE famille=?", (cle,)):
            raise ValueError("Retire d'abord les modèles de cette famille")
        db.x("DELETE FROM familles WHERE cle=?", (cle,))
        db.toucher_catalogue()
        return jsonify(ok=True)

    @app.post("/api/admin/modeles")
    @admin
    def adm_modele_ajout():
        d = body()
        nom = str(d.get("nom", "")).strip()
        code = "".join(c for c in str(d.get("code") or nom).upper() if c.isalnum())[:16]
        fam = str(d.get("famille", ""))
        if not nom or not code:
            raise ValueError("Nom ou code vide")
        if db.one("SELECT 1 AS x FROM modeles WHERE code=?", (code,)):
            raise ValueError(f"Le code {code} existe déjà")
        if not db.one("SELECT 1 AS x FROM familles WHERE cle=?", (fam,)):
            raise ValueError("Famille inconnue")
        rang = (db.one("SELECT MAX(rang) AS r FROM modeles")["r"] or 0) + 1
        db.x("INSERT INTO modeles(code,nom,famille,mots_cles,actif,rang) VALUES(?,?,?,?,1,?)",
             (code, nom, fam, json.dumps(_mots(d.get("mots_cles")), ensure_ascii=False), rang))
        db.toucher_catalogue()
        db.journal("acces", f"Modèle ajouté : {nom}", "Catalogue")
        return jsonify(code=code)

    @app.patch("/api/admin/modeles/<code>")
    @admin
    def adm_modele_maj(code):
        if db.one("SELECT 1 AS x FROM modeles WHERE code=?", (code,)) is None:
            raise KeyError("Modèle introuvable")
        d = body()
        if "nom" in d and str(d["nom"]).strip():
            db.x("UPDATE modeles SET nom=? WHERE code=?", (str(d["nom"]).strip(), code))
        if "mots_cles" in d:
            db.x("UPDATE modeles SET mots_cles=? WHERE code=?", (json.dumps(_mots(d["mots_cles"]), ensure_ascii=False),
                                                                 code))
        if "actif" in d:
            db.x("UPDATE modeles SET actif=? WHERE code=?", (1 if d["actif"] else 0, code))
        db.toucher_catalogue()
        return jsonify(ok=True)

    @app.delete("/api/admin/modeles/<code>")
    @admin
    def adm_modele_suppr(code):
        if db.one("SELECT 1 AS x FROM listings WHERE product=?", (code,)):
            raise ValueError("Des fiches utilisent ce modèle")
        db.x("DELETE FROM modeles WHERE code=?", (code,))
        db.toucher_catalogue()
        return jsonify(ok=True)

    # ----------------------------------------------------------- produits à ne pas récupérer (mots d'exclusion)
    def mots_exclus() -> list:
        return [r["mot"] for r in db.q("SELECT mot FROM exclusions ORDER BY rowid")]

    def mots_conseilles() -> list:
        import tomllib

        chemin = os.path.join(importer.DONNEES, "exclusions-conseillees.toml")
        with open(chemin, "rb") as f:
            mots = tomllib.load(f).get("catalogue", {}).get("exclusions", [])
        deja = set(mots_exclus())
        return [m for m in dict.fromkeys(str(x).strip().lower() for x in mots) if m and m not in deja]

    def mots_demandes(d: dict) -> list:
        if d.get("conseilles"):
            return mots_conseilles()
        brut = d.get("mots") if isinstance(d.get("mots"), list) else str(d.get("mot", "")).split(",")
        return [m for m in dict.fromkeys(str(x).strip().lower() for x in brut) if m]

    def apercu_exclusion(mots: list) -> dict:
        """Fiches suivies que ces mots masqueraient, avec le catalogue actuel (mots-clés compris)."""
        modeles = [(r["code"], json.loads(r["mots_cles"])) for r in db.q(
            "SELECT m.code, m.mots_cles FROM modeles m JOIN familles f ON f.cle=m.famille "
            "WHERE m.actif=1 AND f.active=1 ORDER BY f.rang, m.rang")]
        apres = Catalogue(modeles, mots_exclus() + mots)
        rows = db.q("SELECT l.description, s.vendor FROM listings l LEFT JOIN sources s ON s.id=l.source_id "
                    "WHERE l.suivi=1 AND l.modele_force IS NULL AND (s.id IS NULL OR s.actif=1) ORDER BY l.description")
        touchees = [r for r in rows if apres.classer(r["description"] or "").exclu]
        return {"mots": mots, "n": len(touchees),
                "exemples": [[r["description"], r["vendor"] or ""] for r in touchees[:8]]}

    @app.get("/api/admin/exclusions")
    @admin
    def adm_exclusions():
        return jsonify(mots=mots_exclus(), conseilles=mots_conseilles())

    @app.post("/api/admin/exclusions/apercu")
    @admin
    def adm_exclusions_apercu():
        return jsonify(apercu_exclusion(mots_demandes(body())))

    @app.post("/api/admin/exclusions")
    @admin
    def adm_exclusion_ajout():
        mots = mots_demandes(body())
        if not mots:
            raise ValueError("Mot vide")
        for mot in mots:
            db.x("INSERT OR IGNORE INTO exclusions(mot) VALUES(?)", (mot,))
        res = db.toucher_catalogue()
        db.journal("acces", f"Exclusion ajoutée : {', '.join(mots) if len(mots) <= 6 else str(len(mots)) + ' mots'} "
                            f"({res['masquees']} fiche(s) masquée(s))", "Catalogue")
        return jsonify(ok=True, mots=mots, **res)

    @app.delete("/api/admin/exclusions/<path:mot>")
    @admin
    def adm_exclusion_suppr(mot):
        db.x("DELETE FROM exclusions WHERE mot=?", (mot,))
        res = db.toucher_catalogue()
        db.journal("acces", f"Exclusion retirée : {mot} ({res['rendues']} fiche(s) revenue(s))", "Catalogue")
        return jsonify(ok=True, **res)

    @app.post("/api/admin/detection")
    @admin
    def adm_detection():
        v = Catalogue.depuis_base(db).classer(str(body().get("titre", "")))
        m = db.one("SELECT m.nom, f.nom AS famille, f.couleur FROM modeles m JOIN familles f ON f.cle=m.famille "
                   "WHERE m.code=?", (v.code,)) if v.code else None
        return jsonify(etat=v.etat, code=v.code, exclu=v.exclu, mot=v.mot, accueil=v.accueil, **(m or {}))

    # ----------------------------------------------------------------- réseau
    reseau_keys = [k for k in settings.defaults() if k.split(".")[0] in ("reseau", "vpn", "flare")]

    @app.get("/api/admin/reseau")
    @admin
    def adm_reseau():
        s = settings.all_settings(db)
        px = [{k: p[k] for k in ("id", "nom", "type", "adresse", "utilisateur", "pays", "actif", "latence_ms", "etat",
                                 "teste", "ip_sortie", "erreur")} | {"mot_de_passe": bool(p["mot_de_passe"])}
              for p in db.q("SELECT * FROM proxys ORDER BY id")]
        hors_direct = db.one("SELECT COUNT(*) AS n FROM sources WHERE actif=1 AND acces!='direct'")["n"]
        return jsonify(reglages={k: s[k] for k in reseau_keys}, proxys=px, hors_direct=hors_direct,
                       vpn_fournisseur=os.environ.get("PIPISTRELLE_VPN_FOURNISSEUR", ""),
                       vpn_pays=os.environ.get("PIPISTRELLE_VPN_PAYS", ""),
                       vpn_cle=bool(os.environ.get("PIPISTRELLE_GLUETUN_API_KEY")), noms=NOMS_ECHELONS)

    @app.get("/api/admin/reseau/services")
    @admin
    def adm_services():
        if request.args.get("frais"):
            services_cache["ts"] = 0
        return jsonify(services())

    @app.patch("/api/admin/reseau")
    @admin
    def adm_reseau_maj():
        settings.put_many(db, {k: v for k, v in body().items() if k in reseau_keys})
        services_cache["ts"] = 0
        return jsonify(ok=True)

    @app.post("/api/admin/proxys")
    @admin
    def adm_proxy_ajout():
        d = body()
        t = str(d.get("type", "HTTP")).upper()
        adresse = str(d.get("adresse", "")).strip().split("://")[-1]
        if t not in ("HTTP", "HTTPS", "SOCKS5") or ":" not in adresse:
            raise ValueError("Adresse attendue : hôte:port, type HTTP, HTTPS ou SOCKS5")
        pid = db.x("INSERT INTO proxys(nom,type,adresse,utilisateur,mot_de_passe,pays) VALUES(?,?,?,?,?,?)",
                   (str(d.get("nom") or adresse)[:60], t, adresse, str(d.get("utilisateur", "")),
                    str(d.get("mot_de_passe", "")), str(d.get("pays", "")).upper()[:3]))
        res = reseau.tester_proxy(db.one("SELECT * FROM proxys WHERE id=?", (pid,)))
        etat = f"joignable, {res.get('ms')} ms" if res["ok"] else res["erreur"]
        db.journal("acces", f"Proxy ajouté : {etat}", str(d.get("nom") or adresse))
        return jsonify(id=pid, test=res)

    @app.post("/api/admin/proxys/<int:pid>/tester")
    @admin
    def adm_proxy_test(pid):
        p = db.one("SELECT * FROM proxys WHERE id=?", (pid,))
        if p is None:
            raise KeyError("Proxy introuvable")
        res = reseau.tester_proxy(p)
        etat = f"{res.get('ms')} ms, sortie {res.get('pays') or '?'}" if res["ok"] else res["erreur"]
        db.journal("acces", f"Proxy testé : {etat}", p["nom"])
        return jsonify(res)

    @app.patch("/api/admin/proxys/<int:pid>")
    @admin
    def adm_proxy_maj(pid):
        d = body()
        if "actif" in d:
            db.x("UPDATE proxys SET actif=? WHERE id=?", (1 if d["actif"] else 0, pid))
        return jsonify(ok=True)

    @app.delete("/api/admin/proxys/<int:pid>")
    @admin
    def adm_proxy_suppr(pid):
        db.x("DELETE FROM proxys WHERE id=?", (pid,))
        return jsonify(ok=True)

    @app.post("/api/admin/reseau/ip")
    @admin
    def adm_ip():
        out = [reseau.ip_sortie("direct")]
        if services()["vpn"].get("joignable"):
            out.append(reseau.ip_sortie("vpn"))
        txt = " ; ".join(f"{NOMS_ECHELONS[r['echelon']]} : " + (f"{r['ip']} ({r.get('pays') or '?'})" if r["ok"]
                                                                  else r["erreur"]) for r in out)
        db.journal("acces", f"IP de sortie : {txt}", "Scanner")
        releve_sortie(out)
        return jsonify(out)

    @app.post("/api/admin/reseau/navigateur")
    @admin
    def adm_navigateur():
        """Copie l'identité du navigateur de l'administrateur (User-Agent et langues envoyés avec cette requête)."""
        ua = " ".join(request.headers.get("User-Agent", "").split())[:400]
        langue = " ".join(request.headers.get("Accept-Language", "").split())[:200]
        if not ua:
            raise ValueError("Le navigateur n'a pas envoyé de User-Agent")
        vals = {"reseau.ua": "perso", "reseau.ua_perso": ua}
        if langue:
            vals["reseau.langue"] = langue
        settings.put_many(db, vals)
        from .network import profil_de

        p = profil_de(ua)
        db.journal("acces", f"Identité copiée du navigateur ({p['famille']}, {p['plateforme'].strip(chr(34))})",
                   "Réseau")
        return jsonify(ua=ua, langue=langue, famille=p["famille"], plateforme=p["plateforme"].strip('"'))

    # ----------------------------------------------------------------- services optionnels
    @app.get("/api/admin/services")
    @admin
    def adm_services_etat():
        if request.args.get("frais"):
            services_cache["ts"] = 0
        st = pilote.etat()
        joignable = services()
        return jsonify(pilotage=st["pilotage"], raison=st["raison"], conteneurs=st["conteneurs"], env=st["env"],
                       services={k: {"nom": v["nom"], "profil": v["profil"], "service": v["service"],
                                     "joignable": bool(joignable[k].get("joignable")),
                                     "message": joignable[k].get("message", "")} for k, v in SERVICES.items()},
                       fournisseurs=FOURNISSEURS, types=TYPES_VPN,
                       vpn_fournisseur=os.environ.get("PIPISTRELLE_VPN_FOURNISSEUR", ""),
                       vpn_pays=os.environ.get("PIPISTRELLE_VPN_PAYS", ""), projet=pilote.projet)

    def action_service(action: str, cle: str, options: dict) -> dict:
        res = pilote.installer(cle, options) if action == "installer" else getattr(pilote, action)(cle)
        if res.get("cle_controle"):      # nouvelle clé du serveur de contrôle de Gluetun : connue tout de suite
            reseau.env["PIPISTRELLE_GLUETUN_API_KEY"] = res.pop("cle_controle")
        if cle == "vpn" and action == "installer":
            reseau.env["PIPISTRELLE_VPN_FOURNISSEUR"] = options.get("fournisseur") or reseau.env.get(
                "PIPISTRELLE_VPN_FOURNISSEUR", "")
            if options.get("pays"):
                reseau.env["PIPISTRELLE_VPN_PAYS"] = options["pays"]
        services_cache["ts"] = 0
        faits = {"installer": "installé et démarré", "demarrer": "démarré", "arreter": "arrêté",
                 "desinstaller": "désinstallé"}
        db.journal("acces", f"{SERVICES[cle]['nom']} {faits[action]} depuis l'interface", "Services")
        return res

    @app.post("/api/admin/services/<cle>/<action>")
    @admin
    def adm_service_action(cle, action):
        if cle not in SERVICES or action not in ACTIONS:
            raise KeyError("Service ou action inconnus")
        ok, raison = pilote.actif()
        if not ok:
            raise PermissionError(raison)
        d = body()
        options = {k: str(d.get(k) or "").strip() for k in ("fournisseur", "type", "pays", "cle_privee", "adresses",
                                                              "cle_publique", "cle_partagee", "endpoint")}
        if cle == "vpn" and action == "installer":
            if options["fournisseur"] and options["fournisseur"] not in FOURNISSEURS:
                raise ValueError("Fournisseur de VPN inconnu")
            if options["type"] and options["type"] not in TYPES_VPN:
                raise ValueError("Type de VPN inconnu")
        return jsonify(tache=taches.lancer(action_service, action, cle, options))

    @app.post("/api/admin/vpn/changer")
    @admin
    def adm_vpn_changer():
        try:
            reseau.changer_serveur_vpn()
        except PermissionError:
            raise
        except Exception as e:
            raise ValueError(f"Gluetun injoignable : {type(e).__name__}") from None
        services_cache["ts"] = 0
        db.journal("acces", "Changement de serveur demandé à Gluetun", "VPN")
        return jsonify(ok=True)

    # ----------------------------------------------------------------- alertes
    @app.get("/api/admin/alertes")
    @admin
    def adm_alertes():
        canaux = []
        for c in db.q("SELECT * FROM canaux ORDER BY id"):
            spec = CHANNEL_TYPES[c["type"]]
            canaux.append({"id": c["id"], "type": c["type"], "nom": spec["nom"], "couleur": spec["couleur"],
                           "sigle": spec["sigle"], "groupe": spec["groupe"], "actif": bool(c["actif"]),
                           "champs_def": [{"cle": k, "libelle": lb, "exemple": e, "secret": k in spec["secrets"]}
                                          for k, lb, e in spec["champs"]],
                           "champs": alerts.public_fields(c["type"], json.loads(c["champs"])),
                           "dernier_envoi": c["dernier_envoi"], "dernier_test": c["dernier_test"],
                           "erreur": c["derniere_erreur"]})
        regles = []
        for r in db.q("SELECT * FROM regles ORDER BY id"):
            for k in ("modeles", "pays", "evenements", "silence_sauf"):
                r[k] = json.loads(r[k] or "[]")
            regles.append(r)
        liste = publique.fiches(db)
        flux = [{"id": f["id"], "nom": f["nom"], "cle": f["cle"], **publique.flux_filtres(f),
                 "url": f"{base_url().rstrip('/')}/flux/{f['cle']}.xml",
                 "en_stock": publique.compte_flux(db, f, liste)} for f in db.q("SELECT * FROM flux ORDER BY id")]
        return jsonify(canaux=canaux, regles=regles, flux=flux, evenements=EVENEMENTS, apercu=alertes.apercu(),
                       devise=settings.get(db, "affichage.devise"), maintenant=int(time.time()),
                       pays=sorted({s["country"] for s in db.q("SELECT country FROM sources")} | {"FR"}))

    @app.patch("/api/admin/canaux/<int:cid>")
    @admin
    def adm_canal_maj(cid):
        c = db.one("SELECT * FROM canaux WHERE id=?", (cid,))
        if c is None:
            raise KeyError("Canal introuvable")
        d = body()
        if "champs" in d:
            merged = alerts.merge_fields(c["type"], json.loads(c["champs"]), d["champs"])
            db.x("UPDATE canaux SET champs=? WHERE id=?", (json.dumps(merged, ensure_ascii=False), cid))
        if "actif" in d:
            if d["actif"]:
                champs = json.loads(db.one("SELECT champs FROM canaux WHERE id=?", (cid,))["champs"])
                alerts.apprise_url(c["type"], champs)        # lève ValueError si un champ manque
            db.x("UPDATE canaux SET actif=? WHERE id=?", (1 if d["actif"] else 0, cid))
        return jsonify(ok=True)

    @app.post("/api/admin/canaux/<int:cid>/test")
    @admin
    def adm_canal_test(cid):
        return jsonify(alertes.tester(cid))

    @app.post("/api/admin/canaux/test")
    @admin
    def adm_canaux_test():
        out = {c["type"]: alertes.tester(c["id"]) for c in db.q("SELECT id, type FROM canaux WHERE actif=1")}
        db.journal("alerte", f"Test envoyé sur {len(out)} canal(aux) actif(s)", "Tous")
        return jsonify(out)

    @app.patch("/api/admin/regles/<int:rid>")
    @admin
    def adm_regle_maj(rid):
        if db.one("SELECT 1 AS x FROM regles WHERE id=?", (rid,)) is None:
            raise KeyError("Règle introuvable")
        d = body()
        sets = {}
        for k in ("modeles", "pays", "silence_sauf"):
            if k in d:
                sets[k] = json.dumps([str(x).upper() for x in d[k] or []])
        if "evenements" in d:
            sets["evenements"] = json.dumps([e for e in d["evenements"] if e in EVENEMENTS])
        if "prix_max" in d:
            v = d["prix_max"]
            sets["prix_max"] = float(str(v).replace(",", ".")) if v not in (None, "") else None
        for k in ("silence_debut", "silence_fin"):
            if k in d:
                v = d[k]
                if v not in (None, "") and not 0 <= int(v) <= 23:
                    raise ValueError("Heure entre 0 et 23")
                sets[k] = int(v) if v not in (None, "") else None
        if "regroupement" in d:
            sets["regroupement"] = max(0, int(d["regroupement"]))
        if "active" in d:
            sets["active"] = 1 if d["active"] else 0
        if sets:
            db.x("UPDATE regles SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), rid))
        return jsonify(ok=True)

    @app.post("/api/admin/flux")
    @admin
    def adm_flux_ajout():
        d = body()
        nom = str(d.get("nom", "")).strip() or "Flux"
        cle = importer.slug(nom)
        if db.one("SELECT 1 AS x FROM flux WHERE cle=?", (cle,)):
            raise ValueError(f"Un flux « {cle} » existe déjà")
        listes = [json.dumps([x for x in (d.get(k) or []) if x]) for k in ("modeles", "pays", "revendeurs", "familles")]
        fid = db.x("INSERT INTO flux(nom,cle,modeles,pays,revendeurs,familles) VALUES(?,?,?,?,?,?)",
                   (nom, cle, *listes))
        db.journal("alerte", f"Flux « {nom} » créé", "Flux RSS")
        return jsonify(id=fid, cle=cle)

    @app.delete("/api/admin/flux/<int:fid>")
    @admin
    def adm_flux_suppr(fid):
        if db.one("SELECT cle FROM flux WHERE id=?", (fid,)) == {"cle": "tout"}:
            raise ValueError("Le flux « Tout » ne se supprime pas")
        db.x("DELETE FROM flux WHERE id=?", (fid,))
        return jsonify(ok=True)

    # ----------------------------------------------------------------- journal
    @app.get("/api/admin/journal")
    @admin
    def adm_journal():
        t = request.args.get("type", "")
        limit = max(1, min(int(request.args.get("limite", 300)), 2000))
        if t:
            rows = db.q("SELECT * FROM journal WHERE type=? ORDER BY id DESC LIMIT ?", (t, limit))
        else:
            rows = db.q("SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,))
        ids = {r["vendor"]: r["id"] for r in db.q("SELECT id, vendor FROM sources")}
        known = set(ids.values())
        for r in rows:
            r["revendeur_id"] = r["source_id"] if r["source_id"] in known else ids.get(r["revendeur"])
        return jsonify(journal=rows, maintenant=int(time.time()),
                       conservation=int(settings.get(db, "journal.conservation") or 0),
                       total=db.one("SELECT COUNT(*) AS n FROM journal")["n"])

    # ----------------------------------------------------------------- réglages
    general_keys = [k for k in settings.defaults() if k.split(".")[0] in ("affichage", "taux", "scan", "acces",
                                                                          "alertes", "journal")]

    @app.get("/api/admin/reglages")
    @admin
    def adm_reglages():
        s = settings.all_settings(db)
        pays_revendeurs = sorted({r["country"] for r in db.q("SELECT DISTINCT country FROM sources WHERE actif=1")},
                                 key=lambda c: (c != "FR", PAYS.get(c, c)))
        return jsonify(reglages={k: s[k] for k in general_keys}, taux=rates.info(db), utilisateur=auth.admin_user(db),
                       pays_revendeurs=[{"code": c, "nom": PAYS.get(c, c)} for c in pays_revendeurs],
                       scanner_env=os.environ.get("PIPISTRELLE_SCANNER", "1"))

    @app.patch("/api/admin/reglages")
    @admin
    def adm_reglages_maj():
        d = {k: v for k, v in body().items() if k in general_keys}
        avant = intervalle_general()
        settings.put_many(db, d)
        reprogrammes = None
        if "scan.intervalle" in d and intervalle_general() != avant:
            reprogrammes = db.reprogrammer_sources(intervalle_general(), int(time.time()))
            db.journal("acces", f"Intervalle des passages : {duree_txt(intervalle_general())} ; prochain passage "
                                f"recalculé pour {reprogrammes} revendeur(s)", "Réglages")
        if "affichage.devise" in d:
            db.journal("alerte", f"Devise d'affichage : {d['affichage.devise']}", "Réglages")
        if d.get("taux.source") == "bce":
            threading.Thread(target=rates.refresh, args=(db,), kwargs={"force": True}, daemon=True).start()
        purge_faite = None
        if "journal.conservation" in d:                    # appliqué tout de suite, puis quatre fois par jour
            jours = int(settings.get(db, "journal.conservation") or 0)
            purge_faite = db.purger_journaux(jours)
            db.journal("acces", f"Journal gardé {jours} jours : {purge_faite['journal']} ligne(s) et "
                                f"{purge_faite['passages']} passage(s) supprimés" if jours else
                       "Journal gardé sans limite", "Réglages")
        return jsonify(ok=True, purge=purge_faite, reprogrammes=reprogrammes)

    @app.post("/api/admin/taux/actualiser")
    @admin
    def adm_taux():
        ok = rates.refresh(db, force=True)
        return jsonify(ok=ok, taux=rates.info(db))

    @app.post("/api/admin/compte")
    @admin
    def adm_compte():
        d = body()
        if not auth.check_login(db, auth.admin_user(db), str(d.get("actuel", ""))):
            raise PermissionError("Mot de passe actuel incorrect")
        user = str(d.get("utilisateur") or auth.admin_user(db)).strip()
        auth.set_admin(db, user, str(d.get("mot_de_passe") or d.get("actuel")))
        session["admin"] = user
        session["ep"] = auth.epoque(db, nouvelle=True)      # les autres sessions ouvertes sont fermées
        db.journal("acces", "Compte d'administration modifié", "Administration")
        return jsonify(ok=True, utilisateur=user)

    @app.get("/api/admin/export")
    @admin
    def adm_export():
        return Response(importer.export_toml(db), mimetype="text/plain; charset=utf-8")

    @app.post("/api/admin/import")
    @admin
    def adm_import():
        out = importer.import_text(db, str(body().get("texte", "")))
        db.journal("acces", "Configuration importée : " + ", ".join(f"{v} {k}" for k, v in out.items() if v),
                   "Réglages")
        return jsonify(out)

    return app


def _couleur(v) -> str:
    v = str(v or "#888888").strip()
    return v if len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:]) else "#888888"


def _mots(v) -> list:
    if isinstance(v, str):
        v = v.split(",")
    return [str(x).strip().lower() for x in (v or []) if str(x).strip()]
