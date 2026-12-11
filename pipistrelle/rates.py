"""Taux de change : flux quotidien de la BCE, mis en cache en base, avec des taux saisis à la main en secours."""
from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from typing import Callable, Optional

import requests

from . import settings

log = logging.getLogger("pipistrelle.taux")

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
SYMBOLES = {"EUR": "€", "GBP": "£", "USD": "$", "CHF": "CHF"}


def parse_ecb(xml_text: str) -> tuple:
    """(date, {devise: taux pour 1 €}) depuis le XML de la BCE."""
    root = ET.fromstring(xml_text)
    date, rates = None, {}
    for el in root.iter():
        if el.tag.endswith("Cube") and el.get("time"):
            date = el.get("time")
        if el.tag.endswith("Cube") and el.get("currency") and el.get("rate"):
            rates[el.get("currency").upper()] = float(el.get("rate"))
    if not rates:
        raise ValueError("aucun taux dans la réponse de la BCE")
    return date, rates


def refresh(db, fetch: Optional[Callable] = None, force: bool = False, now: Optional[float] = None) -> bool:
    """Relit les taux de la BCE au plus une fois par jour (ou tout de suite si force). Renvoie True si relus."""
    now = now or time.time()
    if settings.get(db, "taux.source") != "bce" and not force:
        return False
    last = db.one("SELECT MAX(maj) AS m FROM taux")["m"] or 0
    if not force and now - last < 20 * 3600:
        return False
    fetch = fetch or (lambda url: requests.get(url, timeout=20, headers={"User-Agent": "Pipistrelle (taux BCE)"}))
    try:
        r = fetch(ECB_URL)
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        date, rates = parse_ecb(r.text)
    except Exception as e:  # BCE injoignable : on garde l'ancien cache, puis les taux saisis à la main
        db.journal("erreur", f"Taux de la BCE non relus ({type(e).__name__} : {e}) : taux précédents ou manuels "
                             "utilisés", "Taux de change")
        log.warning("taux BCE : %s", e)
        db.x("INSERT INTO taux(devise,taux,date,maj) VALUES('_essai',0,NULL,?) ON CONFLICT(devise) DO UPDATE SET "
             "maj=excluded.maj", (int(now),))   # pas de nouvel essai avant le lendemain
        return False
    with db.lock, db.conn:
        for cur, rate in rates.items():
            db.conn.execute("INSERT INTO taux(devise,taux,date,maj) VALUES(?,?,?,?) ON CONFLICT(devise) DO UPDATE SET "
                            "taux=excluded.taux, date=excluded.date, maj=excluded.maj", (cur, rate, date, int(now)))
        db.conn.execute("DELETE FROM taux WHERE devise='_essai'")
    log.info("taux BCE du %s : %d devises", date, len(rates))
    return True


def taux(db) -> dict:
    """Taux pour 1 € (EUR = 1) : ceux de la BCE si la source est « bce » et qu'ils existent, sinon les manuels."""
    manuels = {k.upper(): float(v) for k, v in (settings.get(db, "taux.manuels") or {}).items()}
    out = {"EUR": 1.0, **manuels}
    if settings.get(db, "taux.source") == "bce":
        for r in db.q("SELECT devise, taux FROM taux WHERE devise!='_essai'"):
            out[r["devise"]] = r["taux"]
    return out


def info(db) -> dict:
    row = db.one("SELECT MAX(date) AS d, MAX(maj) AS m FROM taux WHERE devise!='_essai'")
    src = settings.get(db, "taux.source")
    return {"source": src, "date": row["d"], "maj": row["m"], "secours": src == "bce" and not row["d"],
            "devise": settings.get(db, "affichage.devise"), "prix_origine": settings.get(db, "affichage.prix_origine"),
            "taux": taux(db)}


def convertir(montant: Optional[float], de: str, vers: str, rates: dict) -> Optional[float]:
    if montant is None:
        return None
    de, vers = (de or "EUR").upper(), (vers or "EUR").upper()
    if de == vers:
        return float(montant)
    if de not in rates or vers not in rates:
        return None
    return float(montant) / rates[de] * rates[vers]


def formater(montant: Optional[float], devise: str) -> str:
    """89,07 € ; 76,00 £ ; 12,50 CHF (format français)."""
    if montant is None:
        return ""
    entier, dec = f"{montant:,.2f}".split(".")
    return entier.replace(",", " ") + "," + dec + " " + SYMBOLES.get(devise, devise)
