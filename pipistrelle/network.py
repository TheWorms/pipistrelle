"""Accès réseau du scanner et échelle de réparation.

Quatre accès (« échelons ») : direct, proxy (rotation parmi les proxys joignables), VPN (proxy HTTP du
conteneur Gluetun) et FlareSolverr (navigateur sans écran). Quand un site refuse (403, 429, défi
Cloudflare, page vide), le passage essaie l'échelon suivant et retient le premier qui fonctionne.

Identité navigateur cohérente, cookies par revendeur, pause aléatoire entre deux requêtes d'un même
site, ralentissement après un 429 et respect de robots.txt sont réglables dans l'écran Réseau.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import random
import re
import socket
import threading
import time
from typing import Callable, Optional
from urllib.parse import quote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from . import settings
from .robots import AGENT, Robots, from_response, robots_url
from .settings import NOMS_ECHELONS

log = logging.getLogger("pipistrelle.reseau")

# Profils de navigateur : l'agent et les en-têtes qui vont avec (à actualiser de temps en temps).
PROFILS = [
    {"nom": "Chrome Linux", "famille": "chrome", "plateforme": '"Linux"',
     "ua": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"},
    {"nom": "Chrome Windows", "famille": "chrome", "plateforme": '"Windows"',
     "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/143.0.0.0 Safari/537.36"},
    {"nom": "Firefox Windows", "famille": "firefox",
     "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0"},
    {"nom": "Firefox Linux", "famille": "firefox",
     "ua": "Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Gecko/20100101 Firefox/146.0"},
    {"nom": "Safari macOS", "famille": "safari",
     "ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
           "Version/26.1 Safari/605.1.15"},
]


def profil_de(ua: str) -> dict:
    """Profil (famille, plateforme) déduit d'un User-Agent, pour envoyer des en-têtes qui lui ressemblent."""
    ua = " ".join(str(ua or "").split())[:400]
    plateforme = ('"Windows"' if "Windows" in ua else '"macOS"' if "Mac OS X" in ua else '"Android"' if "Android" in ua
                  else '"Linux"')
    if "Firefox/" in ua:
        famille = "firefox"
    elif "Edg/" in ua:
        famille = "edge"
    elif "Chrome/" in ua or "Chromium/" in ua:
        famille = "chrome"
    elif "Safari/" in ua and "Version/" in ua:
        famille = "safari"
    else:
        famille = "autre"
    return {"nom": "Personnalisé", "famille": famille, "plateforme": plateforme, "ua": ua}


def entetes(profil: dict, langue: str) -> dict:
    """En-têtes envoyés par ce navigateur pour une page (cohérents entre eux)."""
    h = {"User-Agent": profil["ua"], "Accept-Language": langue, "Upgrade-Insecure-Requests": "1"}
    if profil.get("famille") in ("chrome", "edge"):
        m = re.search(r"(?:Chrome|Chromium)/(\d+)", profil["ua"])
        v = m.group(1) if m else "143"
        marque = '"Microsoft Edge"' if profil["famille"] == "edge" else '"Google Chrome"'
        h.update({
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,"
                      "*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "sec-ch-ua": f'{marque};v="{v}", "Chromium";v="{v}", "Not A(Brand";v="24"',
            "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": profil.get("plateforme", '"Linux"'),
            "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Sec-Fetch-User": "?1",
        })
    elif profil.get("famille") == "firefox":
        h.update({"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                  "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none",
                  "Sec-Fetch-User": "?1"})
    else:
        h["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    return h


class Reponse:
    """Réponse commune aux quatre accès (status_code, text, headers, json())."""

    def __init__(self, status: int, text: str = "", headers: Optional[dict] = None, url: str = ""):
        self.status_code, self.text, self.url = int(status), text or "", url
        self.redirections = 0     # redirections suivies : autant de requêtes de plus vers le site
        self.headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}

    def json(self):
        try:
            return json.loads(self.text)
        except ValueError:  # Chromium (FlareSolverr) enrobe le JSON dans <html><body><pre>…
            return json.loads(BeautifulSoup(self.text, "lxml").get_text())


class Injoignable(Exception):
    """L'accès lui-même ne répond pas (proxy, Gluetun ou FlareSolverr arrêté, réseau coupé)."""


# ------------------------------------------------------------------------------- refus
_CF = ("just a moment", "cf-chl", "challenge-platform", "cf_chl_opt", "attention required! | cloudflare")
_BOT_WORDS = ("captcha", "access denied", "accès refusé", "acces refuse", "are you a robot", "êtes-vous un robot",
              "request unsuccessful", "pardon our interruption", "bot protection")


def refus(r) -> Optional[str]:
    """Raison du refus si la réponse est un refus du site (et non une vraie page), sinon None."""
    code = int(getattr(r, "status_code", 0) or 0)
    hdr = {str(k).lower(): str(v).lower() for k, v in (getattr(r, "headers", None) or {}).items()}
    text = getattr(r, "text", "") or ""
    head = text[:8000].lower()
    if hdr.get("cf-mitigated") == "challenge" or (code in (403, 429, 503) and any(w in head for w in _CF)):
        return "défi Cloudflare"
    if "captcha-delivery.com" in head or "geo.captcha-delivery" in head:
        return "captcha DataDome"
    if "px-captcha" in head or "_pxhd" in hdr.get("set-cookie", ""):
        return "défi PerimeterX"
    if code == 429:
        return "trop de requêtes (429)"
    if code == 403:
        return "accès refusé (403)"
    if code == 503:
        return "service indisponible (503)"
    if code == 200 and not text.strip():
        return "page vide"
    if code == 200 and len(text) < 3000 and any(w in head for w in _BOT_WORDS):
        return "page anti-robot"
    return None


def protection(r) -> Optional[str]:
    """Protection anti-robot repérée dans une réponse (même acceptée), pour le diagnostic."""
    hdr = {str(k).lower(): str(v).lower() for k, v in (getattr(r, "headers", None) or {}).items()}
    head = (getattr(r, "text", "") or "")[:20000].lower()
    reason = refus(r)
    if reason and reason not in ("accès refusé (403)", "trop de requêtes (429)", "service indisponible (503)",
                                 "page vide"):
        return reason
    if hdr.get("server") == "cloudflare" or "cf-ray" in hdr:
        return "Cloudflare (sans défi)"
    if "datadome" in hdr.get("set-cookie", "") or "datadome" in hdr.get("server", ""):
        return "DataDome (sans défi)"
    if "akamai" in hdr.get("server", "") or "_abck" in hdr.get("set-cookie", ""):
        return "Akamai (sans défi)"
    if "sucuri" in hdr.get("server", "") or "x-sucuri-id" in hdr:
        return "Sucuri (sans défi)"
    if "incap_ses" in hdr.get("set-cookie", "") or "x-iinfo" in hdr:
        return "Imperva (sans défi)"
    if "recaptcha" in head or "hcaptcha" in head or "turnstile" in head:
        return "captcha sur la page"
    return None


# ------------------------------------------------------------------------------ rythme
class Rythme:
    """Espacement des requêtes par site : pause aléatoire, ralentissement après un 429."""

    def __init__(self, sleep: Callable = time.sleep, clock: Callable = time.monotonic):
        self.sleep, self.clock = sleep, clock
        self._next: dict = {}
        self._factor: dict = {}
        self._lock = threading.Lock()

    def attendre(self, host: str, pause_min: float, pause_max: float) -> float:
        with self._lock:
            now = self.clock()
            at = max(now, self._next.get(host, 0.0))
            delay = random.uniform(pause_min, max(pause_min, pause_max)) * self._factor.get(host, 1.0)
            self._next[host] = at + delay
        if at > now:
            self.sleep(at - now)
        return max(0.0, at - now)

    def ralentir(self, host: str, retry_after: Optional[str] = None) -> None:
        with self._lock:
            self._factor[host] = min(self._factor.get(host, 1.0) * 2, 8.0)
            try:
                wait = min(float(retry_after), 600.0) if retry_after else 0.0
            except ValueError:
                wait = 0.0
            if wait:
                self._next[host] = max(self._next.get(host, 0.0), self.clock() + wait)

    def detendre(self, host: str) -> None:
        with self._lock:
            if self._factor.get(host, 1.0) > 1.0:
                self._factor[host] = max(1.0, self._factor[host] * 0.8)

    def facteur(self, host: str) -> float:
        return self._factor.get(host, 1.0)


MAX_OCTETS = 8 * 1024 * 1024        # corps d'une réponse, une fois décompressé
MAX_REDIRECTIONS = 5
ECHEANCE_MIN = 45.0                 # secondes : durée totale laissée à une réponse, au moins


class TropVolumineux(requests.exceptions.ConnectionError):
    """Réponse abandonnée : plus de MAX_OCTETS (fichier énorme, bombe de compression)."""


class TropLent(requests.exceptions.Timeout):
    """Réponse abandonnée : le site envoie au compte-gouttes, au-delà de l'échéance totale."""


def adresse_interne(url: str) -> Optional[str]:
    """Raison de refuser cette adresse comme adresse de boutique, ou None. Une boutique n'est jamais sur la machine
    elle-même, sur le réseau local ou sur le réseau des conteneurs (« gluetun », « flaresolverr ») : une adresse
    saisie, importée ou reçue dans une redirection ne doit pas servir à les atteindre."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        return "seules les adresses http et https sont lues"
    hote = (u.hostname or "").lower().rstrip(".")
    if not hote:
        return "adresse sans nom de site"
    try:
        ip = ipaddress.ip_address(hote)
    except ValueError:
        if "." not in hote or hote == "localhost" or hote.endswith((".localhost", ".local", ".internal", ".lan",
                                                                     ".home", ".intranet")):
            return f"« {hote} » est un nom du réseau local"
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_private or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
        return f"{hote} est une adresse du réseau local"
    return None


def _requests_transport(method: str, url: str, *, session: requests.Session, proxies=None, headers=None,
                        json_body=None, timeout=20):
    """Une requête par requests, bornée : MAX_REDIRECTIONS redirections (jamais vers une adresse interne), corps
    de MAX_OCTETS au plus, et une échéance totale en plus du délai entre deux octets."""
    echeance = time.monotonic() + max(ECHEANCE_MIN, 4 * float(timeout))
    courant, methode, corps, histoire = url, method, json_body, []
    while True:
        r = session.request(methode, courant, proxies=proxies, headers=headers, json=corps, timeout=timeout,
                            allow_redirects=False, stream=True)
        cible = r.headers.get("location") if r.is_redirect else None
        if not cible:
            break
        r.close()
        if len(histoire) >= MAX_REDIRECTIONS:
            raise requests.exceptions.TooManyRedirects(f"plus de {MAX_REDIRECTIONS} redirections")
        suivant = urljoin(courant, cible)
        raison = adresse_interne(suivant)
        if raison:
            raise requests.exceptions.ConnectionError(f"redirection refusée : {raison}")
        histoire.append(r)
        if r.status_code in (301, 302, 303) and methode != "HEAD":
            methode, corps = "GET", None
        courant = suivant
    morceaux, total = [], 0
    lire1 = getattr(r.raw, "read1", None)       # urllib3 ≥ 2 : rend ce qui est arrivé, sans attendre un bloc plein

    def blocs():
        if lire1 is None:
            yield from r.iter_content(8192)
            return
        while True:
            bloc = lire1(65536, decode_content=True)
            if not bloc:
                return
            yield bloc
    try:
        for bloc in blocs():
            total += len(bloc)
            if total > MAX_OCTETS:
                raise TropVolumineux(f"réponse de plus de {MAX_OCTETS // (1024 * 1024)} Mio")
            if time.monotonic() > echeance:
                raise TropLent("réponse trop lente")
            morceaux.append(bloc)
    finally:
        r.close()
    r._content = b"".join(morceaux)          # r.text, r.json() et l'encodage se comportent comme d'habitude
    r._content_consumed = True
    r.history = histoire
    return r


def proxy_url(p: dict) -> str:
    scheme = {"SOCKS5": "socks5h", "HTTP": "http", "HTTPS": "https"}.get(str(p["type"]).upper(), "http")
    auth = ""
    if p.get("utilisateur"):
        auth = quote(p["utilisateur"], safe="") + (":" + quote(p.get("mot_de_passe") or "", safe="")) + "@"
    addr = str(p["adresse"]).split("://")[-1]
    return f"{scheme}://{auth}{addr}"


# ------------------------------------------------------------------------------ réseau
class Reseau:
    """Fabrique les accès et garde l'état partagé (sessions et cookies, rythme, robots.txt, proxys)."""

    def __init__(self, db, R: Optional[Callable] = None, transport: Optional[Callable] = None,
                 rythme: Optional[Rythme] = None, env: Optional[dict] = None):
        import os

        self.db = db
        self.R = R or (lambda key: settings.get(db, key))
        self.transport = transport or _requests_transport
        self.rythme = rythme or Rythme()
        self.env = env if env is not None else dict(os.environ)
        self._sessions: dict = {}
        self._profils: dict = {}
        self._robots: dict = {}
        self._proxy_pos: dict = {}
        self._flare_sessions: dict = {}        # session FlareSolverr -> dernier usage (un navigateur Chrome chacune)
        self._flare_menage_fait = False
        self._flare_usage: dict = {}           # session FlareSolverr -> requêtes en cours (jamais fermée pendant)
        self._flare_file = threading.BoundedSemaphore(self.FLARE_SESSIONS_MAX)   # navigateurs à la fois, au plus
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- identité
    def profil(self, cle: str) -> dict:
        mode = self.R("reseau.ua")
        if mode == "perso" and self.R("reseau.ua_perso"):
            return profil_de(self.R("reseau.ua_perso"))
        if mode == "fixe":
            return PROFILS[0]
        with self._lock:
            if cle not in self._profils:
                self._profils[cle] = random.choice(PROFILS)
            return self._profils[cle]

    def session(self, cle: str, echelon: str) -> requests.Session:
        with self._lock:
            key = (cle, echelon)
            s = self._sessions.get(key)
            if s is None:
                s = self._sessions[key] = requests.Session()
            if not self.R("reseau.cookies"):
                s.cookies.clear()
            return s

    def oublier(self, cle: str) -> None:
        """Nouvelle identité et nouveaux cookies pour ce revendeur."""
        with self._lock:
            for k in [k for k in self._sessions if k[0] == cle]:
                self._sessions.pop(k).close()
            self._profils.pop(cle, None)

    # ------------------------------------------------------------------ proxys
    def proxys_joignables(self) -> list:
        return self.db.q("SELECT * FROM proxys WHERE actif=1 AND etat!='ko' ORDER BY id")

    def proxys_pour(self, cle: str) -> list:
        """Ordre d'essai des proxys pour ce revendeur selon la rotation choisie."""
        px = self.proxys_joignables()
        if not px:
            return []
        mode = self.R("reseau.rotation")
        if mode == "fixe":
            return [px[sum(map(ord, cle)) % len(px)]]
        start = self._proxy_pos.get(cle, 0) % len(px)
        return px[start:] + px[:start]

    def proxy_retenu(self, cle: str, proxy_id: int) -> None:
        px = self.proxys_joignables()
        ids = [p["id"] for p in px]
        if proxy_id in ids:
            self._proxy_pos[cle] = ids.index(proxy_id)

    def proxy_suivant(self, cle: str) -> None:
        """Rotation « à chaque passage »."""
        self._proxy_pos[cle] = self._proxy_pos.get(cle, 0) + 1

    # --------------------------------------------------------------- requêtes
    def _pause(self, url: str) -> None:
        host = urlsplit(url).netloc
        lo, hi = float(self.R("reseau.pause_min")), float(self.R("reseau.pause_max"))
        rb = self._robots.get(_origin(url))
        if rb and rb[0] is not None and self.R("reseau.robots"):
            cd = rb[0].crawl_delay()
            if cd:
                lo, hi = max(lo, min(cd, 30.0)), max(hi, min(cd, 30.0))
        self.rythme.attendre(host, lo, hi)

    def _http(self, cle: str, echelon: str, url: str, proxies=None) -> Reponse:
        """GET par requests. Une absence de réponse (accès arrêté, site muet, IP bloquée sans réponse) lève
        Injoignable : l'échelle passe alors à l'accès suivant, comme pour un refus."""
        headers = entetes(self.profil(cle), self.R("reseau.langue"))
        nom = NOMS_ECHELONS.get(echelon.split("-")[0], echelon)
        raison = adresse_interne(url)
        if raison:
            raise Injoignable(f"Adresse refusée : {raison}")
        try:
            r = self.transport("GET", url, session=self.session(cle, echelon), proxies=proxies, headers=headers,
                               timeout=float(self.R("scan.delai")))
        except requests.exceptions.ProxyError as e:
            raise Injoignable(f"{nom} injoignable ({type(e).__name__})") from None
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            raise Injoignable(f"{nom} : pas de réponse ({type(e).__name__})") from None
        rep = Reponse(r.status_code, r.text, dict(r.headers), getattr(r, "url", url))
        rep.redirections = len(getattr(r, "history", None) or [])
        return rep

    def _flare(self, cle: str, url: str, attente: int = 0) -> Reponse:
        """`attente` (secondes) : laisse la page finir de se construire (boutique rendue en JavaScript)."""
        endpoint = self.R("flare.url")
        if not endpoint:
            raise Injoignable("FlareSolverr non configuré")
        delai = int(self.R("flare.delai"))
        payload: dict = {"cmd": "request.get", "url": url, "maxTimeout": delai * 1000}
        if attente > 0:
            payload["waitInSeconds"] = min(int(attente), 30)
        sortie = "vpn" if self.R("vpn.tout") else self.R("flare.sortie")   # tout par le VPN : FlareSolverr aussi
        if sortie == "vpn":
            payload["proxy"] = {"url": self.R("vpn.proxy")}
        elif sortie == "proxy":
            px = self.proxys_pour(cle)
            if px:
                p = px[0]
                scheme = {"SOCKS5": "socks5"}.get(p["type"].upper(), "http")
                payload["proxy"] = {"url": f"{scheme}://{p['adresse'].split('://')[-1]}"}
                if p.get("utilisateur"):
                    payload["proxy"].update(username=p["utilisateur"], password=p.get("mot_de_passe") or "")
        sid = None
        if self.R("flare.sessions") == "reutiliser":
            sid = "pipistrelle-" + "".join(c for c in cle if c.isalnum())[:40]
            self._flare_place(endpoint, sid)
            payload["session"] = sid
            payload["session_ttl_minutes"] = 30
            with self._lock:
                self._flare_sessions[sid] = time.time()
                self._flare_usage[sid] = self._flare_usage.get(sid, 0) + 1
        try:
            with self._flare_file:
                r = self.transport("POST", endpoint, session=self.session("flaresolverr", "flare"), json_body=payload,
                                   timeout=delai + 15)
            data = r.json()
        except requests.exceptions.RequestException as e:
            raise Injoignable(f"FlareSolverr injoignable ({type(e).__name__})") from None
        except ValueError:
            raise Injoignable("FlareSolverr : réponse illisible") from None
        finally:
            if sid:
                with self._lock:
                    n = self._flare_usage.get(sid, 1) - 1
                    if n > 0:
                        self._flare_usage[sid] = n
                    else:
                        self._flare_usage.pop(sid, None)
        if data.get("status") != "ok":
            msg = str(data.get("message", ""))[:200]
            if payload.get("session") and "session" in msg.lower():       # session expirée : on repart à neuf
                payload.pop("session"), payload.pop("session_ttl_minutes")
                return self._flare_once(endpoint, payload, delai)
            return Reponse(503, f"FlareSolverr : {msg}", {}, url)
        sol = data.get("solution") or {}
        return Reponse(int(sol.get("status") or 200), sol.get("response") or "", sol.get("headers") or {},
                       sol.get("url") or url)

    # Chaque session FlareSolverr garde un navigateur Chrome ouvert, avec son profil et son cache sur le disque du
    # conteneur ; FlareSolverr ne la ferme que si on la redemande après son délai. Le 11/12/2026, une session par
    # revendeur a rempli le disque du serveur (12,5 Go). Pipistrelle en garde donc peu, et ferme celles qui dorment.
    FLARE_SESSIONS_MAX = 3
    FLARE_SESSION_REPOS = 1800          # secondes sans usage avant fermeture

    def _flare_commande(self, endpoint: str, payload: dict, timeout: float = 20) -> dict:
        try:
            r = self.transport("POST", endpoint, session=self.session("flaresolverr", "flare"), json_body=payload,
                               timeout=timeout)
            return r.json() or {}
        except (requests.exceptions.RequestException, ValueError):
            return {}

    def _flare_fermer(self, endpoint: str, sid: str) -> bool:
        """Ferme une session. Elle n'est oubliée que si FlareSolverr l'a bien fermée (ou ne la connaît plus) : avant
        la 1.11.0, une fermeture ratée (FlareSolverr occupé) l'oubliait quand même, et son navigateur restait ouvert."""
        data = self._flare_commande(endpoint, {"cmd": "sessions.destroy", "session": sid})
        fermee = data.get("status") == "ok" or "not exist" in str(data.get("message", "")).lower() \
            or "not found" in str(data.get("message", "")).lower()
        if fermee:
            with self._lock:
                self._flare_sessions.pop(sid, None)
        return fermee

    def _flare_place(self, endpoint: str, sid: str) -> None:
        """Avant d'ouvrir une session de plus : au plus FLARE_SESSIONS_MAX ; la moins récente est fermée, jamais une
        session dont une requête est en cours."""
        with self._lock:
            if sid in self._flare_sessions or len(self._flare_sessions) < self.FLARE_SESSIONS_MAX:
                return
            libres = sorted((s for s in self._flare_sessions if not self._flare_usage.get(s)),
                            key=self._flare_sessions.get)
            de_trop = libres[:max(0, len(self._flare_sessions) - self.FLARE_SESSIONS_MAX + 1)]
        for v in de_trop:
            self._flare_fermer(endpoint, v)

    def flare_menage(self) -> int:
        """Ferme les sessions FlareSolverr qui dorment ; au premier passage, aussi celles d'avant un redémarrage de
        Pipistrelle (qu'il ne connaît plus). Renvoie le nombre de sessions fermées."""
        endpoint = self.R("flare.url")
        if not endpoint:
            return 0
        fermees = 0
        # à chaque ménage (et plus seulement au premier) : les sessions « pipistrelle-… » que FlareSolverr garde et
        # que Pipistrelle ne connaît pas ou plus (redémarrage, fermeture ratée) sont fermées
        data = self._flare_commande(endpoint, {"cmd": "sessions.list"})
        if data.get("status") == "ok":
            self._flare_menage_fait = True
            with self._lock:
                connues = set(self._flare_sessions)
            for sid in data.get("sessions") or []:
                if str(sid).startswith("pipistrelle-") and sid not in connues:
                    fermees += 1 if self._flare_fermer(endpoint, sid) else 0
        limite = time.time() - self.FLARE_SESSION_REPOS
        with self._lock:
            dormantes = [sid for sid, t in self._flare_sessions.items() if t < limite and not self._flare_usage.get(sid)]
        for sid in dormantes:
            fermees += 1 if self._flare_fermer(endpoint, sid) else 0
        return fermees

    def _flare_once(self, endpoint, payload, delai) -> Reponse:
        try:
            with self._flare_file:
                r = self.transport("POST", endpoint, session=self.session("flaresolverr", "flare"), json_body=payload,
                                   timeout=delai + 15)
            data = r.json()
        except requests.exceptions.RequestException as e:
            raise Injoignable(f"FlareSolverr injoignable ({type(e).__name__})") from None
        except ValueError:
            raise Injoignable("FlareSolverr : réponse illisible") from None
        sol = data.get("solution") or {}
        if data.get("status") != "ok":
            return Reponse(503, f"FlareSolverr : {data.get('message', '')}", {}, payload["url"])
        return Reponse(int(sol.get("status") or 200), sol.get("response") or "", sol.get("headers") or {},
                       payload["url"])

    def get(self, echelon: str, cle: str, url: str, proxy: Optional[dict] = None, attente: int = 0) -> Reponse:
        """Une requête par un échelon donné. Lève Injoignable si l'accès lui-même ne répond pas."""
        self._pause(url)
        vpn = self.R("vpn.proxy")
        if echelon == "flare":
            r = self._flare(cle, url, attente)
        elif echelon == "vpn":
            if not vpn:
                raise Injoignable("VPN non configuré")
            r = self._http(cle, "vpn", url, {"http": vpn, "https": vpn})
        elif echelon == "proxy":
            if proxy is None:
                raise Injoignable("Aucun proxy joignable")
            u = proxy_url(proxy)
            r = self._http(cle, f"proxy-{proxy['id']}", url, {"http": u, "https": u})
        else:
            proxies = {"http": vpn, "https": vpn} if self.R("vpn.tout") and vpn else None
            r = self._http(cle, "direct", url, proxies)
        host = urlsplit(url).netloc
        if r.status_code == 429 and self.R("reseau.ralentir_429"):
            self.rythme.ralentir(host, r.headers.get("retry-after"))
        elif r.status_code == 200:
            self.rythme.detendre(host)
        return r

    # --------------------------------------------------------------- robots.txt
    def robots(self, url: str, fetch: Callable) -> tuple:
        """(Robots, explication) pour le site de cette adresse ; relu au plus une fois par jour."""
        origin = _origin(url)
        with self._lock:
            hit = self._robots.get(origin)
            if hit and time.time() - hit[2] < (hit[3] if len(hit) > 3 else 86400):
                return hit[0], hit[1]
        duree = 86400
        try:
            r = fetch(robots_url(url))
            rb, why = from_response(r.status_code, r.text)
            if refus(r):
                rb, why = Robots(allow_all=True), f"refusé ({refus(r)}) : tout est autorisé par défaut"
            elif r.status_code >= 500:
                duree = 900                 # erreur passagère du serveur : relu dans 15 min, pas dans un jour
                if hit and not hit[0].disallow_all:
                    rb, why = hit[0], hit[1] + f" (robots.txt en erreur HTTP {r.status_code} : règles précédentes gardées)"
        except (Injoignable, requests.RequestException) as e:
            rb, why = Robots(allow_all=True), f"injoignable ({e}) : tout est autorisé par défaut"
        with self._lock:
            self._robots[origin] = (rb, why, time.time(), duree)
        return rb, why

    # ------------------------------------------------------------- vérifications
    def ip_sortie(self, echelon: str, proxy: Optional[dict] = None) -> dict:
        """IP vue par les sites pour cet accès (service d'écho d'IP)."""
        url = self.R("reseau.ip_url")
        t0 = time.monotonic()
        try:
            r = self.get(echelon, "verification-ip", url, proxy=proxy)
        except Injoignable as e:
            return {"echelon": echelon, "ok": False, "erreur": str(e)}
        except requests.RequestException as e:
            return {"echelon": echelon, "ok": False, "erreur": f"réseau : {type(e).__name__}"}
        ms = int((time.monotonic() - t0) * 1000)
        if r.status_code != 200:
            return {"echelon": echelon, "ok": False, "erreur": f"HTTP {r.status_code}", "ms": ms}
        try:
            d = r.json()
        except ValueError:
            d = {"ip": r.text.strip()[:60]}
        return {"echelon": echelon, "ok": True, "ip": d.get("ip") or d.get("public_ip") or "",
                "pays": d.get("country_iso") or d.get("country") or "", "fai": d.get("asn_org") or d.get("org") or "",
                "ms": ms}

    def tester_proxy(self, p: dict) -> dict:
        res = self.ip_sortie("proxy", proxy=p)
        now = int(time.time())
        if res["ok"]:
            self.db.x("UPDATE proxys SET etat='ok', latence_ms=?, teste=?, ip_sortie=?, erreur=NULL WHERE id=?",
                      (res["ms"], now, res["ip"], p["id"]))
        else:
            self.db.x("UPDATE proxys SET etat='ko', latence_ms=NULL, teste=?, erreur=? WHERE id=?",
                      (now, res["erreur"], p["id"]))
        return res

    def _controle(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        base = self.R("vpn.controle").rstrip("/")
        headers = {}
        key = self.env.get("PIPISTRELLE_GLUETUN_API_KEY", "").strip()
        prevu = urlsplit(self.env.get("PIPISTRELLE_VPN_CONTROLE") or "http://gluetun:8000").hostname
        if key and urlsplit(base).hostname == prevu:      # jamais vers une adresse changée dans les réglages
            headers["X-API-Key"] = key
        r = self.transport(method, base + path, session=self.session("gluetun", "controle"), headers=headers,
                           json_body=body, timeout=8)
        if r.status_code in (401, 403):
            raise PermissionError("Gluetun refuse la clé du serveur de contrôle (PIPISTRELLE_GLUETUN_API_KEY)")
        return r.json() if (r.text or "").strip() else {}

    def etat_vpn(self) -> dict:
        """État de Gluetun : proxy joignable ?, IP publique et pays par le serveur de contrôle."""
        out = {"proxy": self.R("vpn.proxy"), "joignable": _port_ouvert(self.R("vpn.proxy")),
               "fournisseur": self.env.get("PIPISTRELLE_VPN_FOURNISSEUR", ""),
               "pays": self.env.get("PIPISTRELLE_VPN_PAYS", "")}
        if not out["joignable"]:
            out["message"] = "Gluetun injoignable : le profil « vpn » n'est pas lancé, ou le tunnel est coupé"
            return out
        try:
            ip = self._controle("GET", "/v1/publicip/ip")
            st = self._controle("GET", "/v1/vpn/status")
            out.update(ip=ip.get("public_ip", ""), pays_sortie=ip.get("country", ""), ville=ip.get("city", ""),
                       statut=st.get("status", ""))
        except PermissionError as e:
            out["message"] = str(e)
        except (requests.RequestException, ValueError):
            out["message"] = "Proxy du VPN joignable ; serveur de contrôle de Gluetun injoignable (port 8000)"
        return out

    def changer_serveur_vpn(self) -> dict:
        self._controle("PUT", "/v1/vpn/status", {"status": "stopped"})
        self._controle("PUT", "/v1/vpn/status", {"status": "running"})
        return {"ok": True}

    def etat_flare(self) -> dict:
        url = self.R("flare.url")
        if not url:
            return {"joignable": False, "message": "FlareSolverr non configuré"}
        base = url.rsplit("/v1", 1)[0] or url
        t0 = time.monotonic()
        try:
            r = self.transport("GET", base, session=self.session("flaresolverr", "etat"), timeout=6)
            d = r.json()
        except (requests.RequestException, ValueError):
            return {"joignable": False, "message": "FlareSolverr injoignable : le profil « cloudflare » n'est "
                                                   "pas lancé, ou l'adresse est fausse"}
        return {"joignable": True, "version": d.get("version", ""), "message": d.get("msg", ""),
                "ms": int((time.monotonic() - t0) * 1000)}


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


def _port_ouvert(url: str, timeout: float = 1.5) -> bool:
    u = urlsplit(url if "://" in url else "http://" + url)
    if not u.hostname:
        return False
    try:
        with socket.create_connection((u.hostname, u.port or 80), timeout=timeout):
            return True
    except OSError:
        return False


# ------------------------------------------------------------------------------ passage
class Passage:
    """Un passage chez un revendeur : chaque requête suit l'échelle d'accès, l'échelon qui marche est retenu.

    `get(url)` a la forme attendue par les adaptateurs ; à la fin, `resultat()` classe le passage
    (direct, repare, partiel, echec) et `reparations` décrit les changements d'accès.
    """

    def __init__(self, reseau: Optional[Reseau], source: dict, fetch_fixe: Optional[Callable] = None,
                 echelons: Optional[list] = None, now: Optional[float] = None):
        self.reseau = reseau
        self.source = source
        self.cle = str(source.get("id") or source.get("url"))
        self.fetch_fixe = fetch_fixe
        self.tentatives: list = []
        self.requetes = 0
        self.echecs = 0
        self.interdits = 0
        self.repare = False
        self.retour_direct = False
        self.refus_vpn = 0
        self.coupe = False
        self.premiere = True
        self._px_retenu: Optional[int] = None
        R = reseau.R if reseau else (lambda k: settings.defaults().get(k))
        echelle = list(R("reseau.echelle") or settings.ECHELONS)
        allowed = echelons if echelons is not None else _json_list(source.get("echelons"))
        ordre = [e for e in echelle if not allowed or e in allowed]
        if R("vpn.tout") and fetch_fixe is None:   # « direct » sort déjà par le VPN : l'échelon VPN ferait pareil
            ordre = [e for e in ordre if e != "vpn"]
        mode = source.get("acces_mode") or "auto"
        if fetch_fixe is not None:
            ordre = ["direct"]
        elif mode != "auto" and mode in settings.ECHELONS:
            ordre = [mode]
        self.ordre = ordre or ["direct"]
        acces = source.get("acces") or self.ordre[0]
        self.depart = acces if acces in self.ordre else self.ordre[0]
        self.actuel = self.depart
        self.reparer = fetch_fixe is None and mode == "auto" and bool(source.get("reparer", 1))
        now = now or time.time()
        self.essai_direct = (fetch_fixe is None and self.reparer and bool(source.get("retour_direct", 1))
                             and self.depart != self.ordre[0]
                             and now - (source.get("essai_direct") or 0) >= float(R("reseau.retour_direct_apres")))
        self.coupe_circuit = bool(R("vpn.coupe_circuit"))
        self.robots_actif = fetch_fixe is None and bool(R("reseau.robots"))
        if reseau and R("reseau.rotation") == "passage":
            reseau.proxy_suivant(self.cle)

    # ------------------------------------------------------------ une requête
    def _essai(self, echelon: str, url: str):
        """Renvoie (réponse ou None, raison du refus ou de l'échec, proxy utilisé)."""
        if self.fetch_fixe is not None:
            self.requetes += 1
            r = self.fetch_fixe(url)
            return r, refus(r), None
        proxies = self.reseau.proxys_pour(self.cle) if echelon == "proxy" else [None]
        if echelon == "proxy" and not proxies:
            self._note(echelon, url, False, "aucun proxy joignable", 0)
            return None, "aucun proxy joignable", None
        last = (None, "injoignable", None)
        for px in proxies:
            t0 = time.monotonic()
            try:
                self.requetes += 1
                r = self.reseau.get(echelon, self.cle, url, proxy=px,
                                    attente=int(self.source.get("rendu_attente") or 0) if echelon == "flare" else 0)
            except Injoignable as e:
                self._note(echelon, url, False, str(e), int((time.monotonic() - t0) * 1000), px)
                last = (None, str(e), px)
                continue
            ms = int((time.monotonic() - t0) * 1000)
            self.requetes += getattr(r, "redirections", 0)
            why = refus(r)
            self._note(echelon, url, why is None, why or f"HTTP {r.status_code}", ms, px)
            if why is None:
                return r, None, px
            last = (r, why, px)
            if self.reseau.R("reseau.rotation") == "fixe":
                break
        return last

    def _note(self, echelon, url, ok, detail, ms, px=None):
        self.tentatives.append({"echelon": echelon, "url": url, "ok": ok, "detail": detail, "ms": ms,
                                "proxy": px["nom"] if px else None})

    def _sequence(self) -> list:
        i = self.ordre.index(self.actuel)
        seq = self.ordre[i:] if self.reparer else [self.actuel]
        if self.premiere and self.essai_direct:
            seq = [self.ordre[0]] + [e for e in seq if e != self.ordre[0]]
        return seq

    def fetch_brut(self, url: str):
        """Requête sans contrôle robots.txt (pour lire robots.txt lui-même)."""
        first = self.premiere
        last_resp, last_why = None, "injoignable"
        for echelon in self._sequence():
            r, why, px = self._essai(echelon, url)
            if r is not None and why is None:
                if first and self.essai_direct and echelon == self.ordre[0] and self.depart != echelon:
                    self.retour_direct = True
                elif echelon != self.actuel:
                    self.repare = True
                self.actuel = echelon
                if px is not None:
                    self.reseau.proxy_retenu(self.cle, px["id"])
                self.premiere = False
                return r
            if r is not None:
                last_resp, last_why = r, why
            else:
                last_why = why
            if echelon == "vpn" and r is not None and why:
                self.refus_vpn += 1
            if (echelon == "vpn" and r is None and self.coupe_circuit and self.depart == "vpn"
                    and not (first and self.essai_direct)):
                self.coupe = True
                break
        self.premiere = False
        if last_resp is not None:
            return last_resp
        raise requests.ConnectionError(last_why)

    def get(self, url: str):
        if self.robots_actif and self.reseau is not None:
            rb, _why = self.reseau.robots(url, self.fetch_brut)
            if not rb.allowed(url, AGENT):
                self.interdits += 1
                self.echecs += 1
                return Reponse(451, "interdit par robots.txt", {}, url)
        try:
            r = self.fetch_brut(url)
        except requests.ConnectionError:
            self.echecs += 1
            raise
        if r.status_code != 200 or refus(r):
            self.echecs += 1
        return r

    # ------------------------------------------------------------- bilan
    def reparations(self) -> list:
        """Chaîne lisible des essais sur la première adresse qui a demandé un changement d'accès : [(texte, ok)]."""
        par_url: dict = {}
        for t in self.tentatives:
            par_url.setdefault(t["url"], []).append(t)
        for essais in par_url.values():
            if any(not t["ok"] for t in essais) and len({t["echelon"] for t in essais}) > 1:
                out = []
                for t in essais:
                    nom = NOMS_ECHELONS[t["echelon"]] + (f" {t['proxy']}" if t["proxy"] else "")
                    out.append((f"{nom} : {'OK' if t['ok'] else t['detail']}", t["ok"]))
                return out
        return []

    def resume_reparation(self) -> str:
        return " → ".join(txt for txt, _ok in self.reparations())

    def resultat(self, erreur: bool) -> str:
        if erreur:
            return "echec"
        if self.echecs:
            return "partiel"
        if self.actuel != self.ordre[0] or self.repare:
            return "repare"
        return "direct"


def _json_list(v) -> list:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
        return out if isinstance(out, list) else []
    except ValueError:
        return []


# ------------------------------------------------------------------------------ santé
POIDS = {"direct": 100, "repare": 85, "partiel": 60, "echec": 0}


def score(resultats: list) -> Optional[int]:
    """Score de santé sur 100 d'après les 24 derniers passages."""
    r = [x for x in resultats[-24:] if x in POIDS]
    return round(sum(POIDS[x] for x in r) / len(r)) if r else None


def etat_revendeur(src: dict, derniers: list) -> str:
    """ok (opérationnel), wa (à surveiller), ko (en échec) ou off (désactivé)."""
    if not src.get("actif", 1):
        return "off"
    if not derniers:
        return "wa" if src.get("last_error") else "ok"
    sc = score(derniers) or 0
    last = derniers[-1]
    if last == "echec":          # la dernière lecture a échoué : en échec, quel que soit le score
        return "ko"
    if last in ("echec", "partiel") or sc < 80:
        return "wa"
    return "ok"
