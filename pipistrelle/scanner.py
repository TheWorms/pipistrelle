from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from . import adapters, settings
from .classify import Catalogue
from .db import DB, parse_price
from .rates import formater
from .network import Passage, Reseau, score
from .notify import Notifier
from .settings import NOMS_ECHELONS

log = logging.getLogger("pipistrelle.scan")

MAX_BACKOFF = 3600


def make_http(cfg: dict) -> Callable:
    """GET direct, une session par thread (cookies conservés, en-têtes de navigateur)."""
    local = threading.local()
    sc = cfg["scan"]

    def get(url: str):
        s = getattr(local, "s", None)
        if s is None:
            s = local.s = requests.Session()
            s.headers.update({
                "User-Agent": sc["user_agent"],
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
            })
        return s.get(url, timeout=sc["timeout"])

    return get


class FlareResp:
    """Réponse minimale compatible avec les adaptateurs (status_code, text, json())."""

    def __init__(self, status: int, text: str):
        self.status_code, self.text, self.headers = status, text, {}

    def json(self):
        try:
            return json.loads(self.text)
        except ValueError:  # Chromium enrobe le JSON dans <html><body><pre>…</pre>
            return json.loads(BeautifulSoup(self.text, "lxml").get_text())


def make_flaresolverr(cfg: dict) -> Callable:
    """GET via FlareSolverr (navigateur headless) pour les sites derrière un défi Cloudflare."""
    sc = cfg["scan"]

    def get(url: str):
        endpoint = sc.get("flaresolverr_url") or ""
        if not endpoint:
            return FlareResp(503, "flaresolverr_url non configuré dans [scan]")
        r = requests.post(endpoint, json={"cmd": "request.get", "url": url,
                                          "maxTimeout": int(sc["timeout"]) * 3000},
                          timeout=int(sc["timeout"]) * 4)
        data = r.json()
        if data.get("status") != "ok":
            return FlareResp(503, str(data.get("message", "")))
        sol = data.get("solution") or {}
        return FlareResp(int(sol.get("status") or 200), sol.get("response") or "")

    return get


class Scanner:
    """Contrôle les revendeurs (catalogues) et les fiches individuelles, à leur rythme.

    Sans `http` imposé, chaque passage suit l'échelle d'accès (direct, proxy, VPN, FlareSolverr) et est noté
    (direct, réparé, partiel, échec) pour l'historique « 24 derniers passages » et le score de santé.
    """

    def __init__(self, cfg: dict, db: DB, notifier: Optional[Notifier] = None, http: Optional[Callable] = None,
                 reseau: Optional[Reseau] = None):
        self.cfg, self.db = cfg, db
        self.notifier = notifier or Notifier(cfg)
        self.http = http
        self.http_flare = http or make_flaresolverr(cfg)
        self.reseau = reseau if reseau is not None else (None if http else Reseau(db, R=self.R))
        self._host_next: dict = {}
        self._host_lock = threading.Lock()
        self.taches: list = []          # tâches périodiques (taux de change, file d'alertes…)
        self.etat = {"demarre": None, "dernier_passage": None, "en_cours": 0, "battement": None}
        self._en_vol: set = set()               # (table, id) en file ou en cours de lecture
        self._vol_lock = threading.Lock()

    # ------------------------------------------------------------ réglages
    def R(self, key: str):
        """Réglage en base s'il a été enregistré, sinon la valeur de config.toml, sinon la valeur par défaut."""
        if settings.is_set(self.db, key):
            return settings.get(self.db, key)
        sc = self.cfg.get("scan", {})
        legacy = {"scan.intervalle": sc.get("interval"), "scan.alea": sc.get("jitter"), "scan.delai": sc.get("timeout"),
                  "scan.simultanees": sc.get("workers"), "reseau.pause_min": sc.get("host_delay"),
                  "reseau.pause_max": sc.get("host_delay"), "flare.url": sc.get("flaresolverr_url") or None}
        v = legacy.get(key)
        return v if v is not None else settings.get(self.db, key)

    # un seul appel à la fois (espacé) par site pour rester discret (accès imposé par les essais)
    def _throttle(self, url: str) -> None:
        host = urlsplit(url).netloc
        delay = self.cfg["scan"]["host_delay"]
        with self._host_lock:
            now = time.monotonic()
            at = max(now, self._host_next.get(host, 0.0))
            self._host_next[host] = at + delay
        if at > now:
            time.sleep(at - now)

    def _next_check(self, fail_count: int, interval: Optional[int] = None) -> int:
        # intervalle propre du revendeur = « pas plus souvent que » (politesse, choix dans son détail) ;
        # le réglage général s'applique à tous : le plus long des deux l'emporte (avant la 1.8.2, l'intervalle
        # propre remplaçait le réglage général, que les revendeurs importés, tous dotés du leur, ignoraient)
        base_iv = max(int(self.R("scan.intervalle")), int(interval or 0))
        cap = max(int(self.R("scan.attente_max")), base_iv)
        if fail_count == 1:
            # premier échec (boutique momentanément muette, VPN qui redémarre) : nouvel essai dans 10 min au plus,
            # avant l'alerte « en échec depuis 1 h » ; avant la 1.11.0 il fallait attendre deux intervalles
            base = min(base_iv, 600)
        else:
            base = base_iv * (2 ** min(fail_count - 1, 6)) if fail_count else base_iv
        return int(time.time() + min(base, cap) + random.uniform(0, float(self.R("scan.alea"))))

    def passage_pour(self, item: dict) -> Passage:
        if self.http is not None:
            base = self.http_flare if item.get("fetch") == "flaresolverr" else self.http

            def fetch(url):
                self._throttle(url)
                return base(url)

            return Passage(None, item, fetch_fixe=fetch)
        return Passage(self.reseau, item)

    # ------------------------------------------------------- fiche unique
    def check_one(self, listing: dict) -> Optional[dict]:
        item = {"id": "fiche-" + listing["id"], "fetch": listing.get("fetch"),
                "acces_mode": "flare" if listing.get("fetch") == "flaresolverr" else "auto"}
        passage = self.passage_pour(item)
        res = adapters.run(listing, passage.get)
        now = int(time.time())
        fails = (listing.get("fail_count") or 0) + 1 if res.error else 0
        event = self.db.record(listing["id"], res, now, self._next_check(fails))
        tag = f"{listing['vendor']}/{listing['product']}"
        if res.error:
            log.warning("%s: %s", tag, res.error)
        elif event:
            log.info("%s: %s", tag, event["type"])
            self._journal_evenement(listing, event)
            self.notifier.notify(listing, event)
        else:
            log.debug("%s: %s", tag, "stock" if res.in_stock else "rupture")
        return event

    # ---------------------------------------------------------- catalogue
    def _garder(self, src: dict, items: list) -> list:
        """Fiches à enregistrer : modèle reconnu (dans les familles suivies) ou modèle choisi à la main."""
        familles = src.get("familles")
        familles = json.loads(familles) if isinstance(familles, str) else (familles or [])
        fam_of = {r["code"]: r["famille"] for r in self.db.q("SELECT code, famille FROM modeles")}
        forces = {r["url"]: r["modele_force"] for r in self.db.q(
            "SELECT url, modele_force FROM listings WHERE source_id=? AND modele_force IS NOT NULL", (src["id"],))}
        out = []
        for listing, res in items:
            code = forces.get(listing["url"]) or listing["product"]
            if code in ("x", "?"):
                continue
            if familles and fam_of.get(code) not in familles:
                continue
            out.append(({**listing, "product": code}, res))
        return out

    def check_source(self, src: dict) -> int:
        """Lit un catalogue revendeur et met à jour toutes ses fiches. Renvoie le nombre trouvé."""
        t0 = time.monotonic()
        passage = self.passage_pour(src)
        d = adapters.discover(src, passage.get, cat=Catalogue.depuis_base(self.db), tout=True)
        now = int(time.time())
        if d.error:
            fails = (src.get("fail_count") or 0) + 1
            self.db.record_source(src["id"], now, self._next_check(fails, src.get("intervalle")), error=d.error)
            log.warning("source %s: %s", src["vendor"], d.error)
            self._bilan(src, passage, d.error, 0, now, t0)
            return 0
        first = not src.get("last_ok")
        changes = 0
        kept = self._garder(src, d.items)
        ecartes = [l["url"] for l, _r in d.items if l["product"] in ("x", "?")]
        if ecartes:   # le catalogue écarte désormais ces produits (mot d'exclusion ajouté, modèle retiré…)
            q = ",".join("?" * len(ecartes))
            self.db.x(f"UPDATE listings SET suivi=0, ecarte=COALESCE(ecarte,'catalogue') WHERE source_id=? "
                      f"AND modele_force IS NULL AND suivi=1 AND url IN ({q})", (src["id"], *ecartes))
        silent = src.get("alertes") == "jamais"
        vues = []
        for listing, res in kept:
            event, row = self.db.upsert_discovered(src["id"], listing, res, now, first_scan=first)
            vues.append(row["id"])
            if row.get("ecarte"):          # masquée par le catalogue, reconnue de nouveau : elle revient
                self.db.x("UPDATE listings SET suivi=1, ecarte=NULL WHERE id=?", (row["id"],))
            if event and row.get("suivi", 1):
                changes += 1
                self._journal_evenement(row, event, initial=first)
                if not silent:
                    self.notifier.notify(row, event)
        parties = self.db.marquer_absences(src["id"], vues)
        if parties:
            self.db.journal("stock", f"{len(parties)} fiche(s) retirée(s) du rayon, masquée(s) : "
                            + ", ".join((p["description"] or "?")[:40] for p in parties[:5]), src["vendor"], src["id"])
        self.db.record_source(src["id"], now, self._next_check(0, src.get("intervalle")), found=len(kept))
        log.info("source %s: %d fiches, %d changement(s)", src["vendor"], len(kept), changes)
        self._bilan(src, passage, None, len(kept), now, t0)
        return len(kept)

    def _journal_evenement(self, row: dict, event: dict, initial: bool = False) -> None:
        if initial and event.get("initial"):
            return
        sid = row.get("source_id")
        if event["type"] == "in_stock":
            p = parse_price(event.get("price"))
            prix = f" à {formater(p[0], p[1])}" if p else (f" à {event['price']}" if event.get("price") else "")
            self.db.journal("stock", f"{row['description']} en stock{prix}", row["vendor"], sid)
        elif event["type"] == "out_of_stock":
            self.db.journal("stock", f"Rupture : {row['description']}", row["vendor"], sid)
        elif event["type"] == "price_drop":
            self.db.journal("stock", f"Baisse de prix : {row['description']}, {event['old_price']} → {event['price']}",
                            row["vendor"], sid)

    def _bilan(self, src: dict, passage: Passage, erreur: Optional[str], fiches: int, now: int, t0: float) -> None:
        """Note le passage, met à jour l'accès retenu, le score et le journal du revendeur."""
        resultat = passage.resultat(bool(erreur))
        detail = erreur or passage.resume_reparation() or None
        self.db.x("INSERT INTO passages(source_id,ts,resultat,acces,fiches,requetes,duree_ms,detail) "
                  "VALUES(?,?,?,?,?,?,?,?)", (src["id"], now, resultat, passage.actuel, fiches, passage.requetes,
                                              int((time.monotonic() - t0) * 1000), detail))
        derniers = [r["resultat"] for r in self.db.q(
            "SELECT resultat FROM passages WHERE source_id=? ORDER BY id DESC LIMIT 24", (src["id"],))][::-1]
        sets = {"score": score(derniers)}
        if (src.get("acces_mode") or "auto") == "auto" and not erreur:
            sets["acces"] = passage.actuel
        if passage.essai_direct or passage.repare:      # direct vient d'être essayé : prochain essai plus tard
            sets["essai_direct"] = now
        if erreur:
            sets["echec_depuis"] = src.get("echec_depuis") or now
        else:
            sets["echec_depuis"] = None
            sets["alerte_echec"] = None
        self.db.x("UPDATE sources SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), src["id"]))
        nom, sid = src["vendor"], src["id"]
        if passage.repare and not erreur:
            txt = f"{passage.resume_reparation()} : bascule automatique sur {NOMS_ECHELONS[passage.actuel]}, lecture OK"
            self.db.journal("acces", txt, nom, sid)
            self._evenement_revendeur("acces_repare", src, txt)
        if passage.retour_direct and not erreur:
            self.db.journal("acces", f"Revenu en accès {NOMS_ECHELONS[passage.actuel].lower()}", nom, sid)
        if passage.coupe:
            self.db.journal("erreur", "VPN injoignable : coupe-circuit, aucune requête par un autre accès", nom, sid)
        if passage.interdits:
            self.db.journal("acces", f"{passage.interdits} page(s) non lue(s) : interdites par robots.txt", nom, sid)
        if erreur and (not src.get("fail_count") or src.get("last_error") != erreur):
            self.db.journal("erreur", erreur, nom, sid)
        if (passage.refus_vpn >= 3 and self.reseau is not None and self.R("vpn.changer_apres_refus")):
            try:
                self.reseau.changer_serveur_vpn()
                self.db.journal("acces", f"{passage.refus_vpn} refus par le VPN : changement de serveur demandé", nom, sid)
            except Exception as e:  # Gluetun absent ou clé refusée
                self.db.journal("erreur", f"Changement de serveur VPN impossible : {e}", nom, sid)
        self.etat["dernier_passage"] = now

    def _evenement_revendeur(self, kind: str, src: dict, detail: str) -> None:
        hook = getattr(self.notifier, "revendeur", None)
        if hook and src.get("alertes") != "jamais":
            try:
                hook(kind, src, detail)
            except Exception:
                log.exception("alerte %s", kind)

    def verifier_echecs(self, now: Optional[int] = None) -> int:
        """Revendeurs en échec depuis 1 h : une alerte par série d'échecs."""
        now = now or int(time.time())
        n = 0
        for src in self.db.q("SELECT * FROM sources WHERE actif=1 AND echec_depuis IS NOT NULL AND echec_depuis<=? "
                             "AND fail_count>=2 AND (alerte_echec IS NULL OR alerte_echec<echec_depuis)",
                             (now - 3600,)):
            src = DB.full_row(src)
            txt = f"En échec depuis {round((now - src['echec_depuis']) / 3600, 1)} h : {src.get('last_error') or ''}"
            self.db.x("UPDATE sources SET alerte_echec=? WHERE id=?", (now, src["id"]))
            self._evenement_revendeur("echec_1h", src, txt.strip(" :"))
            n += 1
        return n

    def scan_once(self) -> None:
        """Contrôle toutes les sources actives et les fiches une fois (séquentiel)."""
        for s in self.db.sources():
            if s.get("actif", 1):
                self.check_source(s)
        for l in self.db.own_listings():
            self.check_one(l)

    def actif(self) -> bool:
        if os.environ.get("PIPISTRELLE_SCANNER", "1").strip().lower() in ("0", "non", "off", "false"):
            return False
        return bool(self.R("scan.actif"))

    def tick(self) -> None:
        """Tâches périodiques : alertes d'échec, taux de change, file d'alertes regroupées."""
        try:
            self.verifier_echecs()
        except Exception:
            log.exception("vérification des échecs")
        for t in self.taches:
            try:
                t()
            except Exception:
                log.exception("tâche périodique")

    def run_forever(self, stop: threading.Event) -> None:
        pool = ThreadPoolExecutor(max_workers=max(1, int(self.R("scan.simultanees"))))
        self.etat["demarre"] = int(time.time())
        log.info("scanner démarré (%d sources, %d fiches individuelles)%s",
                 len(self.db.sources()), len(self.db.own_listings()), "" if self.actif() else " : EN PAUSE")
        last_tick = 0.0
        while not stop.is_set():
            self.etat["battement"] = time.time()         # /health : la boucle tourne
            try:
                if time.monotonic() - last_tick >= 30:
                    last_tick = time.monotonic()
                    self.tick()
                if self.actif():
                    now = int(time.time())
                    for table, due, fn in (("sources", self.db.due_sources(now), self.check_source),
                                           ("listings", self.db.due(now), self.check_one)):
                        due = self._reserver(table, due)
                        if due:
                            self.db.claim([d["id"] for d in due], now + 600, table)
                            for d in due:
                                pool.submit(self._safe, fn, d, table)
            except Exception:
                log.exception("boucle du scanner")
            stop.wait(5)
        pool.shutdown(wait=False, cancel_futures=True)

    def _reserver(self, table: str, due: list) -> list:
        """Les lignes dues qui ne sont ni en file ni en cours de lecture, marquées « en vol ». Le bail de 10 min ne
        suffisait pas : un revendeur lu en plus de 10 min (FlareSolverr, 40 fiches) était relancé en double, et un
        seul revendeur lent pouvait occuper tous les fils (audit du 11/12/2026)."""
        with self._vol_lock:
            libres = [d for d in due if (table, d["id"]) not in self._en_vol]
            self._en_vol.update((table, d["id"]) for d in libres)
        return libres

    def _frais(self, table: str, item: dict) -> Optional[dict]:
        """La ligne telle qu'elle est en base au moment de la lire (la tâche a pu attendre longtemps dans la file) :
        None si elle a été supprimée, désactivée, ou si le scanner a été mis en pause entre-temps."""
        if not self.actif():
            return None
        row = self.db.one(f"SELECT * FROM {table} WHERE id=?", (item["id"],))
        if row is None or (table == "sources" and not row.get("actif", 1)):
            return None
        return DB.full_row(row)

    def _safe(self, fn: Callable, item: dict, table: Optional[str] = None) -> None:
        self.etat["en_cours"] += 1
        cle = (table, item["id"])
        try:
            if table:
                item = self._frais(table, item)
            if item is not None:
                fn(item)
        except Exception as e:
            log.exception("contrôle de %s", (item or {}).get("vendor"))
            if table == "sources" and item:       # une erreur inattendue laisse une trace et une attente, pas une
                try:                              # boucle muette toutes les 10 min
                    fails = (item.get("fail_count") or 0) + 1
                    msg = f"Erreur interne : {type(e).__name__} : {e}"[:300]
                    self.db.record_source(item["id"], int(time.time()), self._next_check(fails, item.get("intervalle")),
                                          error=msg)
                    self.db.journal("erreur", msg, item.get("vendor") or "", item["id"])
                except Exception:
                    log.exception("trace de l'erreur de %s", item.get("vendor"))
        finally:
            self.etat["en_cours"] -= 1
            if table:
                with self._vol_lock:
                    self._en_vol.discard(cle)
