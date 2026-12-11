"""Assistant d'ajout d'un revendeur : diagnostic réel en tâche de fond, lecture des champs, fiches, enregistrement.

Le diagnostic tourne dans un fil séparé ; l'interface suit son avancement en interrogeant régulièrement l'API.
Les réponses obtenues pendant le diagnostic sont gardées en mémoire : la lecture des champs et les
sélecteurs proposés se calculent sur ces pages, sans nouvelle requête vers le site.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from typing import Optional
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from . import adapters, selecteurs, settings
from .classify import Catalogue
from .config import CURRENCY
from .db import parse_price, source_id
from .network import Injoignable, Passage, protection, refus, adresse_interne
from .settings import ECHELONS, NOMS_ECHELONS

log = logging.getLogger("pipistrelle.assistant")

CHECKS = [("acces", "Adresse joignable"), ("robots", "robots.txt"), ("protection", "Protection anti-robot"),
          ("plateforme", "Plateforme"), ("cartes", "Cartes trouvées"), ("prix", "Prix et devise"),
          ("stock", "Stock"), ("stabilite", "Stabilité"), ("cout", "Coût d'un passage")]
METHODES = {"shopify_collection": "Catalogue Shopify", "woocommerce": "API WooCommerce", "html": "Pages HTML",
            "selecteurs": "Sélecteurs CSS (sur mesure)", "liste": "Rayon (vignettes)", "adafruit": "API Adafruit",
            "auto": "Automatique"}
CHAMPS = [("nom", "Nom", True), ("prix", "Prix", True), ("devise", "Devise", True), ("stock", "Stock", True),
          ("reference", "Référence", False), ("variantes", "Variantes", False)]
PENALITE_ACCES = {"direct": 0, "proxy": 5, "vpn": 8, "flare": 15}
ATTENTE_RENDU = 4      # secondes laissées à une boutique rendue en JavaScript pour construire sa page (FlareSolverr)
TLD_PAYS = {"fr": "FR", "de": "DE", "it": "IT", "nl": "NL", "be": "BE", "at": "AT", "es": "ES", "pt": "PT",
            "uk": "UK", "ch": "CH", "se": "SE", "dk": "DK", "pl": "PL", "ca": "CA", "au": "AU", "us": "US"}


def _money_fr(v: Optional[str]) -> str:
    p = parse_price(v)
    if not p:
        return v or ""
    sym = {"EUR": "€", "GBP": "£", "USD": "$"}.get(p[1], p[1])
    return f"{p[0]:.2f}".replace(".", ",") + (f" {sym}" if sym else "")


class Tache:
    """Un passage de l'assistant (un diagnostic, puis ses corrections jusqu'à l'enregistrement)."""

    def __init__(self, url: str, echelons: list, source: Optional[dict]):
        self.id = secrets.token_urlsafe(9)
        self.url = url.strip()
        self.echelons = [e for e in ECHELONS if e in (echelons or ECHELONS)] or ["direct"]
        self.source = source
        self.cree = time.time()
        self.statut = "en_cours"
        self.erreur: Optional[str] = None
        self.checks = [{"cle": k, "titre": t, "etat": "attente", "detail": "", "ms": 0, "rep": []} for k, t in CHECKS]
        self.ladder: dict = {}
        self.verdict: dict = {}
        self.pages: dict = {}           # adresse -> texte HTML (réponses gardées)
        self.ordre: list = []           # adresses demandées, dans l'ordre
        self.items: list = []           # [(fiche, Result)]
        self.adapter = "auto"
        self.params: dict = {}
        self.plateforme = "inconnue"
        self.selecteurs: dict = {}
        self.echantillons: list = []    # indices d'items
        self.pages_suivies: list = []   # [{"url", "type", "detail"}]
        self.acces = self.echelons[0]
        self.rendu = False              # rayon lu une fois rendu par le navigateur de FlareSolverr
        self.requetes = 0
        self.lock = threading.RLock()

    def check(self, cle: str) -> dict:
        return next(c for c in self.checks if c["cle"] == cle)

    def maj(self, cle: str, etat: str, detail: str = "", ms: int = 0, rep: Optional[list] = None) -> None:
        with self.lock:
            c = self.check(cle)
            c.update(etat=etat, detail=detail, ms=ms)
            if rep is not None:
                c["rep"] = rep


class Assistant:
    def __init__(self, db, reseau, scanner=None):
        self.db, self.reseau, self.scanner = db, reseau, scanner
        self.taches: dict = {}
        self.lock = threading.Lock()

    # --------------------------------------------------------------- tâches
    def lancer(self, url: str, echelons: Optional[list] = None, source_id_: Optional[str] = None,
               synchrone: bool = False) -> str:
        u = urlsplit((url or "").strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Adresse attendue : https://boutique.exemple/…")
        if adresse_interne(url.strip()):
            raise ValueError("Adresse refusée : " + adresse_interne(url.strip()))
        src = None
        if source_id_:
            src = self.db.one("SELECT * FROM sources WHERE id=?", (source_id_,))
            if src is None:
                raise ValueError("Revendeur introuvable")
        t = Tache(url, echelons or list(ECHELONS), src)
        with self.lock:
            for k in [k for k, v in self.taches.items() if time.time() - v.cree > 7200]:
                self.taches.pop(k)
            self.taches[t.id] = t
        if synchrone:
            self._diagnostic(t)
        else:
            threading.Thread(target=self._diagnostic, args=(t,), daemon=True, name=f"assistant-{t.id}").start()
        return t.id

    def tache(self, tid: str) -> Tache:
        t = self.taches.get(tid)
        if t is None:
            raise KeyError("Diagnostic introuvable ou expiré : relance-le depuis l'étape 1")
        return t

    # ----------------------------------------------------------- diagnostic
    def _passage(self, t: Tache) -> Passage:
        pseudo = {"id": f"assistant-{urlsplit(t.url).hostname}", "acces": t.echelons[0], "acces_mode": "auto",
                  "reparer": 1, "retour_direct": 0}
        p = Passage(self.reseau, pseudo, echelons=t.echelons)
        return p

    def _http(self, t: Tache, p: Passage):
        def get(url):
            r = p.get(url)
            with t.lock:
                t.requetes = p.requetes
                t.ordre.append(url)
                if r.status_code == 200:
                    t.pages[url] = r.text
                self._ladder(t, p)
            return r
        return get

    def _rendu_possible(self, t: Tache, p: Passage) -> bool:
        return "flare" in t.echelons and p.actuel != "flare" and bool(self.reseau.R("flare.url"))

    def _http_rendu(self, t: Tache, p: Passage):
        """Lecture par FlareSolverr seulement, en laissant la page se construire."""
        pr = Passage(self.reseau, {"id": p.cle, "acces": "flare", "acces_mode": "flare", "reparer": 0,
                                   "retour_direct": 0, "rendu_attente": ATTENTE_RENDU}, echelons=["flare"])
        base = p.requetes

        def get(url):
            r = pr.get(url)
            with t.lock:
                t.requetes = base + pr.requetes
                t.ordre.append(url)
                if r.status_code == 200:
                    t.pages[url] = r.text
            return r
        return get

    @staticmethod
    def _ladder(t: Tache, p: Passage) -> None:
        state = {}
        for tt in p.tentatives:
            state[tt["echelon"]] = "ok" if tt["ok"] else ("ko" if state.get(tt["echelon"]) != "ok" else "ok")
        state[p.actuel] = "ok" if any(x["ok"] and x["echelon"] == p.actuel for x in p.tentatives) else "go"
        t.ladder = state
        t.acces = p.actuel

    def _diagnostic(self, t: Tache) -> None:
        try:
            self._diagnostic_inner(t)
            t.statut = "fini"
        except Exception as e:   # une erreur ne doit jamais bloquer l'interface
            log.exception("diagnostic %s", t.url)
            t.statut, t.erreur = "erreur", f"{type(e).__name__} : {e}"
            for c in t.checks:
                if c["etat"] in ("attente", "go"):
                    c.update(etat="ko", detail="Interrompu")

    def _diagnostic_inner(self, t: Tache) -> None:
        cat = Catalogue.depuis_base(self.db)
        p = self._passage(t)
        get = self._http(t, p)
        # 1-2. robots.txt puis la page
        t.maj("acces", "go")
        t0 = time.monotonic()
        rb, why = self.reseau.robots(t.url, p.fetch_brut)
        t.requetes = p.requetes
        self._ladder(t, p)
        if not rb.allowed(t.url):
            t.maj("acces", "ko", "Page non lue : interdite par robots.txt")
            t.maj("robots", "ko", f"robots.txt {why} : cette adresse est interdite aux robots")
            return self._fin(t, cat, echec="interdit par robots.txt")
        try:
            r = get(t.url)
        except Exception as e:
            r = None
            err = str(e) or type(e).__name__
        ms = int((time.monotonic() - t0) * 1000)
        rep = [[txt, "ok" if ok else "ko"] for txt, ok in p.reparations()]
        if r is None or r.status_code != 200:
            detail = f"HTTP {r.status_code} : {refus(r) or 'réponse inattendue'}" if r is not None else err
            t.maj("acces", "ko", detail, ms, rep)
            t.maj("robots", "ok", f"robots.txt {why}")
            return self._fin(t, cat, echec=detail)
        redirige = r.url and r.url.rstrip("/") != t.url.rstrip("/")
        t.maj("acces", "fx" if p.repare else "ok",
              ("Réparé : " + p.resume_reparation()) if p.repare else
              f"Réponse {r.status_code}" + (f", redirigée vers {r.url}" if redirige else ""), ms, rep)
        t.maj("robots", "ok", f"robots.txt {why} ; page autorisée")
        # 3. protection
        prot = protection(r)
        raisons = {x["detail"] for x in p.tentatives if not x["ok"]}
        defi = next((x for x in raisons if "défi" in x or "captcha" in x), None)
        if defi:
            t.maj("protection", "fx", f"{defi[0].upper()}{defi[1:]} : passé par {NOMS_ECHELONS[p.actuel]}", 0, rep)
        elif prot and "sans défi" not in prot:
            t.maj("protection", "wa", prot)
        else:
            t.maj("protection", "ok", "Aucun défi ni captcha" + (f" ({prot})" if prot else ""))
        # 4. plateforme
        t.maj("plateforme", "go")
        self._plateforme(t, r)
        # 5. cartes
        t.maj("cartes", "go")
        t0 = time.monotonic()
        src = {"vendor": "?", "country": self._pays(t), "adapter": t.adapter, "url": t.params.get("url", t.url),
               "currency": self._devise(t), **{k: v for k, v in t.params.items() if k != "url"}}
        d = adapters.discover(src, get, cat=cat, tout=True)
        if d.resolved:
            t.adapter = d.resolved["adapter"]
            t.params.update({k: v for k, v in d.resolved.items() if k != "adapter"})
        if t.adapter == "html" and not [it for it in d.items if it[0]["product"] not in ("x", "?")]:
            # pas de fiche lisible : le rayon montre peut-être déjà nom, prix et stock sur ses vignettes
            # (une seule requête par passage, la page est déjà en mémoire)
            dl = adapters.discover({**src, "adapter": "liste"}, self._cache_get(t, get), cat=cat, tout=True)
            if [it for it in dl.items if it[0]["product"] not in ("x", "?")]:
                t.adapter, d = "liste", dl
        if t.adapter in ("html", "liste") and not [it for it in d.items if it[0]["product"] not in ("x", "?")] \
                and not self._pages_produit(t) and self._rendu_possible(t, p):
            # la page arrive sans rien de lisible : boutique rendue en JavaScript ? FlareSolverr exécute la page ;
            # on relit le rayon rendu, et le scanner fera de même à chaque passage (accès fixé sur FlareSolverr)
            get_rendu = self._http_rendu(t, p)
            dr = adapters.discover({**src, "adapter": "liste"}, get_rendu, cat=cat, tout=True)
            if [it for it in dr.items if it[0]["product"] not in ("x", "?")]:
                t.adapter, d, get, t.rendu, t.acces = "liste", dr, get_rendu, True, "flare"
                t.params["rendu_attente"] = ATTENTE_RENDU
        if t.adapter == "html" and not [it for it in d.items if it[0]["product"] not in ("x", "?")] \
                and self._pages_produit(t):
            # site sans données structurées : lecture par sélecteurs à valider à l'étape suivante
            t.adapter = "selecteurs"
            d = adapters.discover({**src, "adapter": "selecteurs", "selecteurs": {}}, self._cache_get(t, get),
                                  cat=cat, tout=True)
        t.items = d.items
        n_ok = [it for it in d.items if it[0]["product"] not in ("x", "?")]
        if d.error and not n_ok and t.adapter != "selecteurs":
            t.maj("cartes", "ko", d.error, int((time.monotonic() - t0) * 1000))
            return self._fin(t, cat, echec=d.error)
        self._choisir_echantillons(t)
        nmod = len({it[0]["product"] for it in n_ok})
        nx = sum(1 for it in d.items if it[0]["product"] == "x")
        nq = sum(1 for it in d.items if it[0]["product"] == "?")
        if t.adapter == "selecteurs" and not n_ok:
            t.maj("cartes", "wa", f"{len(self._pages_produit(t))} pages produit trouvées : champs à valider à "
                                  "l'étape Lecture", int((time.monotonic() - t0) * 1000))
        else:
            t.maj("cartes", "ok" if n_ok else "wa",
                  ("Page rendue par le navigateur (FlareSolverr) : " if t.rendu else "")
                  + f"{len(n_ok)} fiches sur {nmod} modèles, "
                  + (f"{nx} kits et accessoires écartés" if nx > 1 else f"{nx} kit ou accessoire écarté")
                  + (f", {nq} à classer" if nq else ""), int((time.monotonic() - t0) * 1000))
        # 6-7. prix, stock
        lus = [it for it in d.items if it[0]["product"] != "x"]
        avec_prix = [it for it in lus if it[1].price]
        dev = self._devise(t)
        if lus:
            t.maj("prix", "ok" if len(avec_prix) == len(lus) else "wa",
                  f"Prix en {dev}" + ("" if len(avec_prix) == len(lus) else
                                      f" : absent sur {len(lus) - len(avec_prix)} fiche(s)"))
            connus = [it for it in lus if it[1].in_stock is not None]
            t.maj("stock", "ok" if len(connus) == len(lus) else "wa",
                  "Disponibilité lue sur chaque fiche" if len(connus) == len(lus)
                  else f"Disponibilité inconnue sur {len(lus) - len(connus)} fiche(s)")
        else:
            t.maj("prix", "wa", "À lire par sélecteur (étape Lecture)")
            t.maj("stock", "wa", "À lire par sélecteur (étape Lecture)")
        # 8. stabilité : la page de liste relue deux fois
        t.maj("stabilite", "go")
        self._stabilite(t, get, cat)
        # 9. coût
        n = len({u for u in t.ordre if not u.endswith("/robots.txt")})
        if t.adapter == "liste":            # seules les pages de rayon sont relues à chaque passage
            n = len(t.params.get("urls") or [1]) * int(t.params.get("pages", 1))
        iv = 5 if n <= 2 else 10 if n <= 12 else 15 if n <= 30 else 30
        t.params["_intervalle_conseille"] = iv
        t.maj("cout", "ok" if n <= 12 else "wa", f"{n} requête(s) par passage : intervalle de {iv} min conseillé")
        self._fin(t, cat)

    def _cache_get(self, t: Tache, get):
        def cached(url):
            if url in t.pages:
                from .network import Reponse
                return Reponse(200, t.pages[url], {}, url)
            return get(url)
        return cached

    @staticmethod
    def _pays(t: Tache) -> str:
        if t.source:
            return t.source["country"]
        tld = (urlsplit(t.url).hostname or "").rsplit(".", 1)[-1]
        if tld in TLD_PAYS:
            return TLD_PAYS[tld]
        return {"GBP": "UK", "USD": "US", "CHF": "CH", "SEK": "SE", "DKK": "DK", "PLN": "PL", "CAD": "CA",
                "AUD": "AU"}.get(t.params.get("currency", ""), "FR")

    def _devise(self, t: Tache) -> str:
        found = [parse_price(it[1].price) for it in t.items if it[1].price]
        codes = [f[1] for f in found if f and f[1]]
        if codes:
            return max(set(codes), key=codes.count)
        if t.params.get("currency"):
            return t.params["currency"]
        return CURRENCY.get(self._pays(t), "EUR")

    def _plateforme(self, t: Tache, r) -> None:
        html = (r.text or "")[:400000].lower()
        h = r.headers or {}
        host = urlsplit(t.url).hostname or ""
        path = urlsplit(t.url).path
        u = urlsplit(t.url)
        origin = f"{u.scheme}://{u.netloc}"
        if "adafruit.com" in host:
            t.plateforme, t.adapter = "Adafruit", "adafruit"
            t.maj("plateforme", "ok", "Adafruit : API publique des produits")
        elif "cdn.shopify.com" in html or "x-shopid" in h or "shopify" in h.get("powered-by", "").lower():
            t.plateforme, t.adapter = "Shopify", "shopify_collection"
            if "/collections/" in path:
                t.params["url"] = origin + path.split("/products")[0].rstrip("/")
                t.maj("plateforme", "ok", "Shopify : la collection entière en 1 requête")
            else:
                t.params.update(url=origin, max_pages=12)
                t.maj("plateforme", "ok", "Shopify : tout le catalogue (jusqu'à 12 requêtes) ; une adresse de "
                                          "collection (…/collections/…) coûte moins")
        elif "woocommerce" in html or "/wp-json/wc/" in html:
            t.plateforme, t.adapter = "WooCommerce", "woocommerce"
            t.params["url"] = origin
            t.maj("plateforme", "ok", "WooCommerce : API publique « Store »")
        elif "prestashop" in html:
            t.plateforme, t.adapter = "PrestaShop", "html"
            t.maj("plateforme", "ok", "PrestaShop : lecture fiche par fiche")
        else:
            soup = BeautifulSoup(r.text or "", "lxml")
            if adapters._ld_products(soup) or "schema.org/product" in html:
                t.plateforme, t.adapter = "JSON-LD", "html"
                t.maj("plateforme", "ok", "Site sur mesure, données schema.org présentes")
            else:
                t.plateforme, t.adapter = "inconnue", "html"
                t.maj("plateforme", "wa", "Inconnue : lecture des pages produit, sélecteurs proposés si besoin")
        if t.adapter == "html":
            t.params.setdefault("url", t.url)
            t.params.setdefault("pages", 1)
        m = re.search(r'shopify\.currency\s*=\s*\{"active":"([A-Z]{3})"|og:price:currency"\s+content="([A-Z]{3})"|'
                      r'"pricecurrency"\s*:\s*"([A-Z]{3})"|itemprop="pricecurrency"\s+content="([A-Z]{3})"',
                      r.text or "", re.I)
        if m:
            t.params["currency"] = next(g for g in m.groups() if g).upper()

    def _pages_produit(self, t: Tache) -> list:
        """Pages produit gardées en mémoire (sauf pages de liste, pagination, robots.txt et API)."""
        listes = [u for u in [t.url, t.params.get("url"), *t.params.get("urls", [])] if u]
        out = []
        for u in dict.fromkeys(t.ordre):
            if u not in t.pages or u.endswith("/robots.txt") or "products.json" in u or "/wp-json/" in u:
                continue
            if any(u == x or u.startswith(x + ("&" if "?" in x else "?") + "page=") for x in listes):
                continue
            out.append(u)
        return out

    def _choisir_echantillons(self, t: Tache) -> None:
        idx = [i for i, it in enumerate(t.items) if it[0]["product"] not in ("x",)]
        if t.adapter in ("html", "selecteurs"):
            idx = [i for i in idx if t.items[i][0]["url"] in t.pages]
            if not idx:   # pages lues mais illisibles : on prend les pages produit gardées
                t.echantillons = []
                return
        chosen, models = [], set()
        for i in sorted(idx, key=lambda i: (t.items[i][0]["product"] in ("?",), not t.items[i][1].in_stock)):
            m = t.items[i][0]["product"]
            if m not in models or len(idx) <= 3:
                chosen.append(i)
                models.add(m)
            if len(chosen) == 3:
                break
        for i in idx:
            if len(chosen) == 3:
                break
            if i not in chosen:
                chosen.append(i)
        t.echantillons = chosen

    def _stabilite(self, t: Tache, get, cat) -> None:
        first = next((u for u in t.ordre if not u.endswith("/robots.txt") and u != t.url), None)
        if t.adapter in ("html", "selecteurs") or first is None:
            first = t.params.get("url", t.url)
        sigs = [self._signature(t.pages.get(first, ""), cat)]
        for _ in range(2):
            try:
                r = get(first)
                sigs.append(self._signature(r.text if r.status_code == 200 else "", cat))
            except Exception:
                sigs.append(None)
        if all(s == sigs[0] and s for s in sigs):
            t.maj("stabilite", "ok", "3 lectures identiques")
        else:
            t.maj("stabilite", "wa", "Lectures différentes : " + " / ".join(str(s or "échec") for s in sigs))

    @staticmethod
    def _signature(text: str, cat) -> Optional[str]:
        if not text:
            return None
        try:
            data = json.loads(text)
            items = data.get("products") if isinstance(data, dict) else data
            return f"{len(items)} produits" if isinstance(items, list) else None
        except ValueError:
            soup = BeautifulSoup(text, "lxml")
            n = sum(1 for a in soup.find_all("a", href=True) if cat.classer(a.get_text(" ", strip=True)).code)
            return f"{n} liens de cartes"

    def _fin(self, t: Tache, cat, echec: Optional[str] = None) -> None:
        for c in t.checks:
            if c["etat"] in ("attente", "go"):
                c.update(etat="ko" if echec else "ok", detail=c["detail"] or ("Non vérifié" if echec else ""))
        fx = sum(1 for c in t.checks if c["etat"] == "fx")
        wa = sum(1 for c in t.checks if c["etat"] == "wa")
        ko = sum(1 for c in t.checks if c["etat"] == "ko")
        sc = 100 - 5 * fx - 6 * wa - 30 * ko - PENALITE_ACCES.get(t.acces, 0)
        if t.plateforme == "inconnue":
            sc -= 10
        lecture = self.lecture(t)
        manquants = [c for c in lecture["champs"] if c["requis"] and not c["ok"]]
        sc -= 8 * len(manquants)
        sc = max(0, min(100, sc)) if not echec else min(sc, 20)
        titre = ("Illisible" if echec else "Lisible après réparation" if fx else
                 "Lisible avec réserves" if wa or manquants else "Lisible")
        t.verdict = {"score": sc, "titre": titre, "echec": echec, "acces": t.acces, "plateforme": t.plateforme,
                     "methode": METHODES.get(t.adapter, t.adapter), "adapter": t.adapter, "pays": self._pays(t),
                     "devise": self._devise(t), "champs_a_valider": len(manquants),
                     "controles": {"directs": len(t.checks) - fx - wa - ko, "repares": fx, "reserves": wa,
                                   "echecs": ko},
                     "intervalle": t.params.get("_intervalle_conseille", 10)}
        t.pages_suivies = [{"url": t.params.get("url", t.url), "type": "depart", "detail": "page de départ"}] + [
            {"url": u, "type": "categorie", "detail": "page catégorie"} for u in t.params.get("urls", [])[1:]] + [
            {"url": u, "type": "produit", "detail": "page produit"} for u in t.params.get("pages_produits", [])]

    # ------------------------------------------------------------- lecture
    def _sample_pages(self, t: Tache) -> list:
        if t.echantillons and t.adapter in ("html", "selecteurs"):
            return [t.pages[t.items[i][0]["url"]] for i in t.echantillons if t.items[i][0]["url"] in t.pages][:3]
        if t.adapter in ("html", "selecteurs"):
            return [t.pages[u] for u in self._pages_produit(t)][:3]
        return []

    def lecture(self, t: Tache) -> dict:
        """Champs lus sur les 3 pages d'échantillon, avec leur source et une proposition de sélecteur si besoin."""
        champs = []
        html_mode = t.adapter in ("html", "selecteurs")
        pages = self._sample_pages(t)
        samples = []
        if html_mode:
            urls = ([t.items[i][0]["url"] for i in t.echantillons] if t.echantillons else self._pages_produit(t))[:3]
            for u, page in zip(urls, pages):
                res, soup = selecteurs.parse_selecteurs(page, {"url": u, "currency": self._devise(t)}, t.selecteurs) \
                    if t.selecteurs else adapters.parse_product(page, {"url": u, "currency": self._devise(t)})
                groups = adapters._ps_groups(soup)
                variantes = ", ".join(v[1] for g in groups.values() for v in g) if len(groups) == 1 else "—"
                samples.append({"url": u, "res": res, "soup": soup, "variantes": variantes})
            sources = self._sources_html(t, pages)
        else:
            for i in t.echantillons[:3]:
                listing, res = t.items[i]
                base = listing["url"].split("?")[0]
                sibs = [it[0]["description"].split(" - ", 1)[-1] for it in t.items
                        if it[0]["url"].split("?")[0] == base and "?variant=" in it[0]["url"]]
                res = adapters.Result(in_stock=res.in_stock, price=res.price, sku=listing.get("sku") or None,
                                      name=listing["description"].split(" - ")[0], qty=res.qty)
                samples.append({"url": listing["url"], "res": res, "soup": None,
                                "variantes": ", ".join(sibs) if len(sibs) > 1 else "—"})
            sources = {"shopify_collection": {"nom": "products[].title + variante", "prix": "variants[].price",
                                              "devise": f"Boutique : {self._devise(t)}",
                                              "stock": "variants[].available", "reference": "variants[].sku",
                                              "variantes": "variants[] (options)"},
                       "woocommerce": {"nom": "name", "prix": "prices.price", "devise": "prices.currency_code",
                                       "stock": "is_in_stock", "reference": "sku", "variantes": "une fiche par produit"},
                       "adafruit": {"nom": "product_name", "prix": "product_price", "devise": "USD",
                                    "stock": "product_stock", "reference": "product_mpn", "variantes": "—"}
                       }.get(t.adapter, {})
        for cle, label, requis in CHAMPS:
            vals = []
            for s in samples:
                res = s["res"]
                if cle == "nom":
                    v = res.name or (selecteurs.lire(s["soup"], "h1") if s["soup"] is not None else "")
                elif cle == "prix":
                    v = _money_fr(res.price) if res.price else ""
                elif cle == "devise":
                    pp = parse_price(res.price, self._devise(t)) if res.price else None
                    v = pp[1] if pp else ""
                elif cle == "stock":
                    v = "" if res.in_stock is None else ("En stock" if res.in_stock else "Rupture") + (
                        f" ({res.qty} pièces)" if res.qty else "")
                elif cle == "reference":
                    v = res.sku or ""
                else:
                    v = s["variantes"]
                vals.append(v)
            ok = bool(vals) and all(vals)
            entry = {"champ": cle, "libelle": label, "requis": requis, "source": t.selecteurs.get(cle) or
                     sources.get(cle, ""), "valeurs": vals, "ok": ok, "lus": sum(1 for v in vals if v),
                     "sur": len(vals) or 3, "proposition": None, "selecteur": t.selecteurs.get(cle, "")}
            if not ok and html_mode and cle in selecteurs.CHAMPS and len(pages) >= 1:
                prop = selecteurs.proposer(pages, cle)
                if prop and prop["selecteur"] != t.selecteurs.get(cle):
                    entry["proposition"] = prop
            champs.append(entry)
        return {"echantillons": [{"url": s["url"], "titre": (s["res"].name or s["url"].rsplit("/", 1)[-1])[:80]}
                                 for s in samples], "champs": champs,
                "complet": all(c["ok"] for c in champs if c["requis"]) and bool(samples)}

    def _sources_html(self, t: Tache, pages: list) -> dict:
        if not pages:
            return {}
        soup = BeautifulSoup(pages[0], "lxml")
        if adapters._parse_ps(soup, pages[0], {"url": "x"}) and soup.select_one("[data-product]"):
            return {"nom": "h1 / data-product.name", "prix": "data-product.price_amount", "devise": "Boutique",
                    "stock": "data-product.quantity", "reference": "data-product.reference",
                    "variantes": "group[…] (PrestaShop)"}
        if adapters._ld_products(soup):
            return {"nom": "JSON-LD Product.name", "prix": "JSON-LD offers.price", "devise": "offers.priceCurrency",
                    "stock": "offers.availability", "reference": "JSON-LD Product.sku / mpn",
                    "variantes": "une fiche par variante"}
        return {"nom": "h1", "devise": "Boutique"}

    def appliquer(self, tid: str, valeurs: dict) -> dict:
        """Applique des sélecteurs (proposés ou saisis) et relance la lecture sur les pages gardées."""
        t = self.tache(tid)
        with t.lock:
            for champ, sel in (valeurs or {}).items():
                if champ not in selecteurs.CHAMPS:
                    continue
                sel = str(sel or "").strip()
                if sel:
                    t.selecteurs[champ] = sel
                else:
                    t.selecteurs.pop(champ, None)
            if t.selecteurs and t.adapter == "html":
                t.adapter = "selecteurs"
            if t.adapter == "selecteurs":
                t.params["selecteurs"] = dict(t.selecteurs)
                self._relire_items(t)
            for c in self.lecture(t)["champs"]:
                if c["selecteur"] and c["ok"]:
                    self.db.journal("acces", f"Sélecteur {c['libelle']} validé : {c['selecteur']}",
                                    urlsplit(t.url).hostname or "")
        return self.etat(tid)

    def _relire_items(self, t: Tache) -> None:
        """Relit les pages produit gardées avec les sélecteurs (sans nouvelle requête)."""
        cat = Catalogue.depuis_base(self.db)
        keep_x = [it for it in t.items if it[0]["product"] == "x"]
        items = []
        for u in self._pages_produit(t):
            res, soup = selecteurs.parse_selecteurs(t.pages[u], {"url": u, "currency": self._devise(t)}, t.selecteurs)
            name = res.name or adapters._page_title(soup)
            v = cat.classer(name)
            items.append(({"vendor": "?", "country": self._pays(t), "product": v.etat, "sku": adapters._sku(res.sku),
                           "description": name, "adapter": "selecteurs", "url": u}, res))
        t.items = items + keep_x
        old = set(t.echantillons)
        self._choisir_echantillons(t)
        if not t.echantillons and old:
            t.echantillons = []

    def ajouter_page(self, tid: str, url: str) -> dict:
        t = self.tache(tid)
        u = urlsplit((url or "").strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Adresse attendue : https://…")
        if adresse_interne(url.strip()):
            raise ValueError("Adresse refusée : " + adresse_interne(url.strip()))
        if t.adapter not in ("html", "selecteurs"):
            raise ValueError("Avec un catalogue Shopify ou WooCommerce, toutes les fiches sont déjà lues : "
                             "donne plutôt l'adresse de la collection voulue à l'étape 1")
        p = self._passage(t)
        p.actuel = t.acces if t.acces in p.ordre else p.actuel
        get = self._http(t, p)
        r = get(url.strip())
        if r.status_code != 200:
            raise ValueError(f"Page illisible : HTTP {r.status_code}")
        cat = Catalogue.depuis_base(self.db)
        if t.adapter == "selecteurs":
            res, soup = selecteurs.parse_selecteurs(r.text, {"url": url, "currency": self._devise(t)}, t.selecteurs)
        else:
            res, soup = adapters.parse_product(r.text, {"url": url, "currency": self._devise(t)})
        with t.lock:
            if not res.error and len(adapters._ld_products(soup)) <= 3:
                name = res.name or adapters._page_title(soup)
                v = cat.classer(name)
                t.params.setdefault("pages_produits", []).append(url.strip())
                t.items.append(({"vendor": "?", "country": self._pays(t), "product": v.etat,
                                 "sku": adapters._sku(res.sku), "description": name, "adapter": t.adapter,
                                 "url": url.strip()}, res))
                t.pages_suivies.append({"url": url.strip(), "type": "produit", "detail": "1 fiche"})
            else:
                n = sum(1 for a in soup.find_all("a", href=True) if cat.classer(a.get_text(" ", strip=True)).code)
                urls = t.params.setdefault("urls", [t.params.get("url", t.url)])
                urls.append(url.strip())
                t.pages_suivies.append({"url": url.strip(), "type": "categorie",
                                        "detail": f"page catégorie, {n} lien(s) de cartes lus au prochain passage"})
        return self.etat(tid)

    # --------------------------------------------------------------- état
    def etat(self, tid: str) -> dict:
        t = self.tache(tid)
        with t.lock:
            lecture = self.lecture(t) if t.statut == "fini" and not t.verdict.get("echec") else None
            produits = [{"i": i, "titre": it[0]["description"], "modele": it[0]["product"],
                         "stock": it[1].in_stock, "prix": _money_fr(it[1].price) if it[1].price else "",
                         "url": it[0]["url"], "suivre": it[0]["product"] not in ("x", "?")}
                        for i, it in enumerate(t.items)]
            return {"id": t.id, "url": t.url, "statut": t.statut, "erreur": t.erreur, "echelons": t.echelons,
                    "ladder": t.ladder, "checks": t.checks, "verdict": t.verdict, "requetes": t.requetes,
                    "lecture": lecture, "pages": t.pages_suivies, "produits": produits,
                    "source": ({"id": t.source["id"], "nom": t.source["vendor"]} if t.source else None)}

    # --------------------------------------------------------------- enregistrer
    def enregistrer(self, tid: str, data: dict) -> str:
        t = self.tache(tid)
        if t.statut != "fini" or t.verdict.get("echec"):
            raise ValueError("Le diagnostic n'a pas abouti : rien à enregistrer")
        if not self.lecture(t)["complet"]:
            raise ValueError("Des champs ne sont pas lus sur les 3 pages : corrige-les à l'étape Lecture")
        nom = str(data.get("nom") or "").strip() or (urlsplit(t.url).hostname or "Revendeur").removeprefix("www.")
        pays = str(data.get("pays") or self._pays(t)).upper()
        devise = str(data.get("devise") or self._devise(t)).upper()
        iv = int(data.get("intervalle") or t.verdict.get("intervalle") or 10)
        if iv < 2:
            raise ValueError("Intervalle trop court : 2 min au minimum")
        acces = str(data.get("acces") or "auto")
        acces = t.acces if acces == "auto" or acces not in ECHELONS else acces
        if t.rendu:
            acces = "flare"     # sans le navigateur, la page revient vide : jamais de retour à l'accès direct
        alertes = "jamais" if data.get("alertes") == "jamais" else "regles"
        params = {k: v for k, v in t.params.items() if not k.startswith("_") and k != "url"}
        params["currency"] = devise
        if t.adapter == "selecteurs":
            params["selecteurs"] = dict(t.selecteurs)
        url = t.params.get("url", t.url)
        now = int(time.time())
        existing = (t.source or self.db.one("SELECT * FROM sources WHERE lower(vendor)=lower(?) OR url=?", (nom, url)))
        sid = existing["id"] if existing else source_id({"vendor": nom, "url": url})
        vals = (nom, pays, t.adapter, url, json.dumps(params, ensure_ascii=False), iv * 60, acces,
                json.dumps(t.echelons), alertes, t.verdict["score"], now)
        if existing:
            self.db.x("UPDATE sources SET vendor=?,country=?,adapter=?,url=?,params=?,intervalle=?,acces=?,"
                      "echelons=?,alertes=?,score=?,modifie=?,actif=1,last_error=NULL,fail_count=0 WHERE id=?",
                      vals + (sid,))
            self.db.x("UPDATE listings SET vendor=?, country=? WHERE source_id=?", (nom, pays, sid))
        else:
            self.db.x("INSERT INTO sources(vendor,country,adapter,url,params,intervalle,acces,echelons,alertes,score,"
                      "modifie,id,cree) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", vals + (sid, now))
        if t.rendu:
            self.db.x("UPDATE sources SET acces_mode='flare' WHERE id=?", (sid,))
        # fiches choisies
        choix = {int(c["i"]): c for c in (data.get("produits") or []) if "i" in c}
        suivies, modeles = 0, set()
        for i, (listing, res) in enumerate(t.items):
            c = choix.get(i, {})
            detecte = listing["product"]
            modele = str(c.get("modele") or detecte)
            suivre = bool(c.get("suivre", detecte not in ("x", "?")))
            if modele in ("x", "?"):
                continue
            l = {**listing, "vendor": nom, "country": pays, "product": modele}
            if res.error:
                res = adapters.Result()
            _ev, row = self.db.upsert_discovered(sid, l, res, now, first_scan=True)
            self.db.x("UPDATE listings SET suivi=?, modele_force=? WHERE id=?",
                      (1 if suivre else 0, modele if modele != detecte else None, row["id"]))
            if suivre:
                suivies += 1
                modeles.add(modele)
        self.db.record_source(sid, now, now + iv * 60, found=suivies)
        resultat = "repare" if t.acces != t.echelons[0] else "direct"
        self.db.x("INSERT INTO passages(source_id,ts,resultat,acces,fiches,requetes,duree_ms,detail) "
                  "VALUES(?,?,?,?,?,?,?,?)", (sid, now, resultat, t.acces, suivies, t.requetes, 0,
                                              "Diagnostic de l'assistant"))
        self.db.journal("acces", f"Revendeur {'mis à jour' if existing else 'ajouté'} : {suivies} fiches sur "
                                 f"{len(modeles)} modèles, accès {NOMS_ECHELONS[acces]}, score {t.verdict['score']}",
                        nom, sid)
        if self.reseau is not None:
            self.reseau.oublier(f"assistant-{urlsplit(t.url).hostname}")
        return sid
