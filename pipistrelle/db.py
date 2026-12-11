from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from typing import Optional

from .adapters import Result

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    vendor TEXT NOT NULL, country TEXT NOT NULL, product TEXT NOT NULL,
    sku TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL, adapter TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}',
    in_stock INTEGER, qty INTEGER, price TEXT,
    last_checked INTEGER, last_change INTEGER, last_stock INTEGER,
    last_error TEXT, fail_count INTEGER NOT NULL DEFAULT 0,
    next_check INTEGER NOT NULL DEFAULT 0,
    source_id TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id TEXT NOT NULL, ts INTEGER NOT NULL,
    type TEXT NOT NULL, qty INTEGER, price TEXT, initial INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    vendor TEXT NOT NULL, country TEXT NOT NULL, adapter TEXT NOT NULL,
    url TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}',
    last_checked INTEGER, last_ok INTEGER, found INTEGER NOT NULL DEFAULT 0,
    last_error TEXT, fail_count INTEGER NOT NULL DEFAULT 0,
    next_check INTEGER NOT NULL DEFAULT 0
);
"""

BASE_COLS = {"vendor", "country", "product", "sku", "description", "url", "adapter"}
SRC_COLS = {"vendor", "country", "adapter", "url"}
NEVER = 4102444800
DISPARUE = "disparue"          # listings.ecarte : la fiche n'est plus dans le rayon de son revendeur
ABSENCES_MAX = 3               # passages réussis de suite sans la voir avant de la masquer

CODES_DEVISES = {"EUR", "GBP", "USD", "CHF", "SEK", "DKK", "NOK", "PLN", "CZK", "HUF", "RON", "BGN", "CAD", "AUD",
                 "NZD", "JPY", "CNY", "INR", "MXN", "ZAR", "TRY", "BRL", "KRW", "SGD", "HKD", "ILS", "THB", "MYR",
                 "PHP", "IDR", "ISK"}
_SYMBOLS = {"€": "EUR", "£": "GBP", "$": "USD", "us$": "USD", "chf": "CHF", "fr.": "CHF", "kr": "SEK", "zł": "PLN"}


def parse_price(text, default_currency: str = "") -> Optional[tuple]:
    """« 76.00 GBP », « 99,90 € TTC », « 1 299,00 € », « $5.00 » -> (montant, devise) ; None si illisible."""
    if text in (None, ""):
        return None
    t = str(text).replace("\u00a0", " ").replace("\u202f", " ").strip()
    m = re.search(r"(\d{1,3}(?:[ .,']\d{3})+|\d+)(?:[.,](\d{1,2}))?(?!\d)", t)
    if not m:
        return None
    entier = re.sub(r"[ .,']", "", m.group(1))
    try:
        amount = float(f"{entier}.{m.group(2) or 0}")
    except ValueError:
        return None
    cur = ""
    code = next((c for c in re.findall(r"\b([A-Z]{3})\b", t.upper()) if c in CODES_DEVISES), None)
    if code:
        cur = code
    else:
        low = t.lower()
        for sym, c in _SYMBOLS.items():
            if sym in low:
                cur = c
                break
    return amount, (cur or default_currency or "").upper()  # les fiches issues d'une source ne sont jamais contrôlées une par une


def listing_id(l: dict) -> str:
    return hashlib.sha1(f"{l['vendor']}|{l['product']}|{l['url']}".encode()).hexdigest()[:12]


def source_id(s: dict) -> str:
    return hashlib.sha1(f"{s['vendor']}|{s['url']}".encode()).hexdigest()[:12]


class DB:
    """Accès à la base. Une seule connexion partagée, protégée par un verrou : une lecture faite après
    une écriture voit toujours cette écriture (pas d'instantané WAL périmé d'une autre connexion)."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self.conn.execute("PRAGMA journal_size_limit=67108864")     # le fichier -wal est ramené à 64 Mo après une purge
        self.conn.execute("PRAGMA foreign_keys=ON")
        from . import migrations

        with self.lock:
            self.migrations_appliquees = migrations.appliquer(self.conn)
        self.catalogue_version = 0   # incrémenté à chaque changement du catalogue (familles, modèles, exclusions)

    # ------------------------------------------------------------ outils génériques
    def q(self, sql: str, args=()) -> list:
        """Requête de lecture : liste de dict."""
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> Optional[dict]:
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r is not None else None

    def x(self, sql: str, args=()) -> int:
        """Écriture validée aussitôt. Renvoie l'identifiant de la ligne insérée (ou le nombre de lignes)."""
        with self.lock, self.conn:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def journal(self, type_: str, detail: str, revendeur: str = "", source_id: Optional[str] = None,
                ts: Optional[int] = None) -> None:
        """Ajoute une ligne au journal : type stock, acces, erreur ou alerte."""
        self.x("INSERT INTO journal(ts,type,revendeur,source_id,detail) VALUES(?,?,?,?,?)",
               (int(ts or time.time()), type_, revendeur or "", source_id, detail))

    def purger_journaux(self, jours: int) -> dict:
        """Supprime les lignes du journal et les passages de plus de `jours` jours (0 : rien)."""
        if not jours or jours <= 0:
            return {"journal": 0, "passages": 0}
        limite = int(time.time()) - int(jours) * 86400
        return {"journal": self.x("DELETE FROM journal WHERE ts < ?", (limite,)),
                "passages": self.x("DELETE FROM passages WHERE ts < ?", (limite,))}

    def toucher_catalogue(self) -> dict:
        """Le catalogue a changé : nouvelle version, et fiches déjà enregistrées remises en accord (reclasser)."""
        self.catalogue_version += 1
        return self.reclasser()

    def reclasser(self) -> dict:
        """Applique le catalogue actuel aux fiches enregistrées, sans attendre le passage suivant du scanner.

        Un mot d'exclusion masque tout de suite les fiches qu'il touche (suivi=0, ecarte=mot) ; une fiche masquée
        ainsi revient quand plus rien ne l'écarte ; une fiche reconnue sous un autre modèle change de modèle. Les
        fiches au modèle choisi à la main, ou décochées dans l'assistant (ecarte NULL), ne bougent pas.
        """
        from .classify import Catalogue

        cat = Catalogue.depuis_base(self)
        out = {"masquees": 0, "rendues": 0, "reclassees": 0}
        rows = self.q("SELECT id, product, description, suivi, ecarte FROM listings WHERE modele_force IS NULL")
        with self.lock, self.conn:        # une seule transaction
            for r in rows:
                v = cat.classer(r["description"] or "")
                if v.exclu:
                    if r["suivi"]:
                        self.conn.execute("UPDATE listings SET suivi=0, ecarte=? WHERE id=?", (v.exclu, r["id"]))
                        out["masquees"] += 1
                    elif r["ecarte"] and r["ecarte"] not in (v.exclu, DISPARUE):
                        self.conn.execute("UPDATE listings SET ecarte=? WHERE id=?", (v.exclu, r["id"]))
                    continue
                if v.code and r["ecarte"] and r["ecarte"] != DISPARUE and not r["suivi"]:
                    self.conn.execute("UPDATE listings SET suivi=1, ecarte=NULL, product=? WHERE id=?",
                                      (v.code, r["id"]))
                    out["rendues"] += 1
                elif v.code and v.code != r["product"]:
                    self.conn.execute("UPDATE listings SET product=? WHERE id=?", (v.code, r["id"]))
                    out["reclassees"] += 1
        return out

    @staticmethod
    def full_row(d: dict) -> dict:
        d = dict(d)
        d.update(json.loads(d.pop("params", None) or "{}"))
        return d

    @staticmethod
    def full(row: sqlite3.Row) -> dict:
        """Ligne complète avec ses paramètres d'adaptateur à plat."""
        d = dict(row)
        d.update(json.loads(d.pop("params", None) or "{}"))
        return d

    # ------------------------------------------------ configuration -> base
    def sync_listings(self, listings: list) -> None:
        with self.lock, self.conn:
            ids = self._upsert_listings(listings)
            q = ",".join("?" * len(ids))
            self.conn.execute(f"DELETE FROM listings WHERE source_id IS NULL AND id NOT IN ({q})", ids)

    def add_listings(self, listings: list) -> None:
        """Ajoute ou met à jour des fiches individuelles sans retirer les autres (import)."""
        with self.lock, self.conn:
            self._upsert_listings(listings)

    def _upsert_listings(self, listings: list) -> list:
        ids = []
        for l in listings:
            lid = listing_id(l)
            ids.append(lid)
            vals = {k: l[k] for k in BASE_COLS}
            vals["params"] = json.dumps({k: v for k, v in l.items() if k not in BASE_COLS})
            vals["id"] = lid
            if self.conn.execute("SELECT 1 FROM listings WHERE id=?", (lid,)).fetchone():
                self.conn.execute(
                    "UPDATE listings SET vendor=:vendor,country=:country,product=:product,sku=:sku,"
                    "description=:description,url=:url,adapter=:adapter,params=:params,source_id=NULL "
                    "WHERE id=:id", vals)
            else:
                self.conn.execute(
                    "INSERT INTO listings(id,vendor,country,product,sku,description,url,adapter,params) "
                    "VALUES(:id,:vendor,:country,:product,:sku,:description,:url,:adapter,:params)", vals)
        return ids

    def sync_sources(self, sources: list) -> None:
        with self.lock, self.conn:
            ids = []
            for s in sources:
                sid = source_id(s)
                ids.append(sid)
                vals = {k: s[k] for k in SRC_COLS}
                vals["params"] = json.dumps({k: v for k, v in s.items() if k not in SRC_COLS})
                vals["id"] = sid
                if self.conn.execute("SELECT 1 FROM sources WHERE id=?", (sid,)).fetchone():
                    self.conn.execute("UPDATE sources SET vendor=:vendor,country=:country,adapter=:adapter,"
                                      "url=:url,params=:params WHERE id=:id", vals)
                else:
                    self.conn.execute("INSERT INTO sources(id,vendor,country,adapter,url,params) "
                                      "VALUES(:id,:vendor,:country,:adapter,:url,:params)", vals)
            q = ",".join("?" * len(ids))
            self.conn.execute(f"DELETE FROM sources WHERE id NOT IN ({q})", ids)
            self.conn.execute(
                f"DELETE FROM listings WHERE source_id IS NOT NULL AND source_id NOT IN ({q})", ids)

    # ------------------------------------------------------ ordonnancement
    def due(self, now: int, limit: int = 50) -> list:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM listings WHERE source_id IS NULL AND next_check<=? ORDER BY next_check LIMIT ?",
                (now, limit)).fetchall()
        return [self.full(r) for r in rows]

    def due_sources(self, now: int) -> list:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM sources WHERE next_check<=? AND actif=1 ORDER BY next_check",
                                     (now,)).fetchall()
        return [self.full(r) for r in rows]

    def marquer_absences(self, sid: str, vues: list) -> list:
        """Après un passage réussi : les fiches du revendeur vues à ce passage repartent de zéro, les autres comptent
        une absence de plus ; au bout de ABSENCES_MAX passages de suite sans elle, une fiche suivie est masquée
        (« disparue »). Elle revient d'elle-même si le revendeur la remet en rayon. Avant la 1.11.0, un produit
        retiré du rayon restait affiché « en stock », avec l'heure du dernier passage. Renvoie les fiches masquées."""
        with self.lock, self.conn:
            ids = {r["id"] for r in self.conn.execute("SELECT id FROM listings WHERE source_id=?", (sid,)).fetchall()}
            presentes = ids & set(vues)
            self.conn.executemany("UPDATE listings SET absences=0 WHERE id=? AND absences<>0", [(i,) for i in presentes])
            self.conn.executemany("UPDATE listings SET absences=absences+1 WHERE id=?", [(i,) for i in ids - presentes])
            parties = [dict(r) for r in self.conn.execute(
                "SELECT id, description FROM listings WHERE source_id=? AND suivi=1 AND absences>=?",
                (sid, ABSENCES_MAX)).fetchall()]
            self.conn.executemany("UPDATE listings SET suivi=0, ecarte=? WHERE id=?",
                                  [(DISPARUE, r["id"]) for r in parties])
        return parties

    def reprogrammer_sources(self, general: int, now: int, sid: Optional[str] = None) -> int:
        """Un intervalle a changé : prochain passage = dernier passage + intervalle appliqué (au plus tôt maintenant).
        Plus long : appliqué à tous les revendeurs. Plus court : seulement à ceux dont le passage n'est pas prévu
        dans les 10 min (un revendeur réservé par le scanner, next_check = maintenant + 600, n'est pas relancé).
        Les revendeurs en erreur gardent leur attente."""
        q = ("SELECT id, intervalle, last_checked, next_check FROM sources WHERE actif=1 AND fail_count=0 "
             "AND last_checked IS NOT NULL" + (" AND id=?" if sid else ""))
        with self.lock, self.conn:
            maj = []
            for r in self.conn.execute(q, (sid,) if sid else ()).fetchall():
                nc = max(now, int(r["last_checked"]) + max(int(general), int(r["intervalle"] or 0)))
                if nc > r["next_check"] or (nc < r["next_check"] and r["next_check"] > now + 600):
                    maj.append((nc, r["id"]))
            self.conn.executemany("UPDATE sources SET next_check=? WHERE id=?", maj)
        return len(maj)

    def claim(self, ids: list, until: int, table: str = "listings") -> None:
        assert table in ("listings", "sources")
        with self.lock, self.conn:
            self.conn.executemany(f"UPDATE {table} SET next_check=? WHERE id=?", [(until, i) for i in ids])

    def own_listings(self) -> list:
        """Fiches déclarées une par une dans la config (hors sources)."""
        with self.lock:
            return [self.full(r) for r in self.conn.execute(
                "SELECT * FROM listings WHERE source_id IS NULL ORDER BY id")]

    def sources(self) -> list:
        with self.lock:
            return [self.full(r) for r in self.conn.execute("SELECT * FROM sources ORDER BY vendor")]

    def count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]

    # ------------------------------------------------ résultat d'un contrôle
    def record(self, lid: str, res: Result, now: int, next_check: int, initial_ok: bool = True) -> Optional[dict]:
        """Enregistre un résultat. Renvoie l'évènement créé (changement de stock) ou None.

        initial_ok=False : une fiche vue pour la première fois en stock est un vrai évènement
        (nouveau produit apparu chez un revendeur déjà suivi), pas un « état initial ».
        """
        with self.lock, self.conn:
            row = self.conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
            if row is None:
                return None
            if res.error:
                self.conn.execute(
                    "UPDATE listings SET last_checked=?,last_error=?,fail_count=fail_count+1,next_check=? WHERE id=?",
                    (now, res.error, next_check, lid))
                return None
            prev = row["in_stock"]
            new = 1 if res.in_stock else 0
            last_stock = now if new else row["last_stock"]
            last_change = now if prev != new else row["last_change"]
            self.conn.execute(
                "UPDATE listings SET in_stock=?,qty=?,price=COALESCE(?,price),last_checked=?,last_change=?,"
                "last_stock=?,last_error=NULL,fail_count=0,next_check=? WHERE id=?",
                (new, res.qty, res.price, now, last_change, last_stock, next_check, lid))
            if prev == new or (new == 0 and prev is None):
                old_p, new_p = parse_price(row["price"]), parse_price(res.price)
                if (prev == 1 and new == 1 and old_p and new_p and old_p[1] == new_p[1]
                        and new_p[0] < old_p[0] * 0.95):
                    return {"type": "price_drop", "initial": False, "ts": now, "qty": res.qty,
                            "price": res.price, "old_price": row["price"]}
                return None  # pas de changement, ou premier passage « rupture »
            etype = "in_stock" if new else "out_of_stock"
            initial = prev is None and initial_ok
            cur = self.conn.execute(
                "INSERT INTO events(listing_id,ts,type,qty,price,initial) VALUES(?,?,?,?,?,?)",
                (lid, now, etype, res.qty, res.price, 1 if initial else 0))
            return {"id": cur.lastrowid, "type": etype, "initial": initial, "ts": now,
                    "qty": res.qty, "price": res.price, "nouveau": prev is None}

    def upsert_discovered(self, sid: str, l: dict, res: Result, now: int, first_scan: bool):
        """Crée/actualise une fiche trouvée par une source. Renvoie (évènement|None, fiche).

        La fiche est retrouvée par (source, adresse) : un renommage du revendeur ou un changement de
        classement ne crée pas de doublon. Un modèle choisi à la main (modele_force) est conservé.
        """
        with self.lock:
            with self.conn:
                found = self.conn.execute("SELECT id, modele_force FROM listings WHERE source_id=? AND url=?",
                                          (sid, l["url"])).fetchone()
                if found is None:
                    found = self.conn.execute("SELECT id, modele_force FROM listings WHERE id=?",
                                              (listing_id(l),)).fetchone()
                vals = {k: l.get(k, "") for k in BASE_COLS}
                if found is not None:
                    lid = found["id"]
                    vals.update(id=lid, sid=sid, nc=NEVER, product=found["modele_force"] or vals["product"])
                    self.conn.execute("UPDATE listings SET vendor=:vendor,country=:country,product=:product,sku=:sku,"
                                      "description=:description,source_id=:sid,next_check=:nc WHERE id=:id", vals)
                else:
                    lid = listing_id(l)
                    vals.update(id=lid, sid=sid, nc=NEVER)
                    self.conn.execute(
                        "INSERT INTO listings(id,vendor,country,product,sku,description,url,adapter,source_id,next_check)"
                        " VALUES(:id,:vendor,:country,:product,:sku,:description,:url,:adapter,:sid,:nc)", vals)
            event = self.record(lid, res, now, NEVER, initial_ok=first_scan)
            row = self.full(self.conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone())
        return event, row

    def record_source(self, sid: str, now: int, next_check: int, error: Optional[str] = None, found: int = 0) -> None:
        with self.lock, self.conn:
            if error:
                self.conn.execute("UPDATE sources SET last_checked=?,last_error=?,fail_count=fail_count+1,"
                                  "next_check=? WHERE id=?", (now, error, next_check, sid))
            else:
                self.conn.execute("UPDATE sources SET last_checked=?,last_ok=?,found=?,last_error=NULL,"
                                  "fail_count=0,next_check=? WHERE id=?", (now, now, found, next_check, sid))

    # ---------------------------------------------- lecture pour l'interface
    @staticmethod
    def _where(f: dict) -> tuple:
        parts, args = [], []
        for col in ("vendor", "country", "product"):
            v = (f or {}).get(col)
            if v:
                parts.append(f"lower(l.{col})=lower(?)")
                args.append(v)
        return (" AND " + " AND ".join(parts)) if parts else "", args

    def listings(self, f: Optional[dict] = None) -> list:
        w, args = self._where(f or {})
        with self.lock:
            rows = self.conn.execute(
                "SELECT l.*, s.last_error AS src_error, s.last_checked AS src_checked FROM listings l "
                f"LEFT JOIN sources s ON s.id=l.source_id WHERE 1=1{w} "
                "ORDER BY l.in_stock DESC, l.product, l.vendor, l.description", args).fetchall()
        out = []
        for r in rows:
            d = {k: v for k, v in dict(r).items() if k != "params"}
            d["last_error"] = d["last_error"] or d.pop("src_error")
            d.pop("src_error", None)
            d["last_checked"] = max(d["last_checked"] or 0, d.pop("src_checked") or 0) or None
            out.append(d)
        return out

    def events(self, f: Optional[dict] = None, limit: int = 50) -> list:
        w, args = self._where(f or {})
        with self.lock:
            rows = self.conn.execute(
                "SELECT e.id AS eid, e.ts, e.qty AS eqty, e.price AS eprice, l.* FROM events e "
                f"JOIN listings l ON l.id=e.listing_id WHERE e.type='in_stock'{w} ORDER BY e.id DESC LIMIT ?",
                args + [limit]).fetchall()
        return [dict(r) for r in rows]
