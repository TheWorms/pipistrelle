"""Données de la vue publique et des flux RSS : fiches suivies, prix convertis, filtres des flux."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Optional
from xml.sax.saxutils import escape as _escape

_HORS_XML = {c: None for c in [*range(0, 9), 11, 12, *range(14, 32), 0xFFFE, 0xFFFF]}


def escape(texte) -> str:
    """Échappement XML sans les caractères de contrôle, interdits en XML 1.0."""
    return _escape(str(texte if texte is not None else "").translate(_HORS_XML))

from . import rates, settings
from .config import CURRENCY
from .db import parse_price

_SQL_FICHES = """
SELECT l.id, l.vendor, l.country, l.product, l.sku, l.description, l.url, l.in_stock, l.qty, l.price,
       l.last_checked, l.last_change, l.last_stock, l.last_error, l.source_id,
       s.acces, s.params AS s_params, s.familles AS s_familles, s.last_checked AS s_checked, s.last_error AS s_error,
       m.nom AS modele_nom, m.famille AS famille, m.rang AS m_rang, f.rang AS f_rang
FROM listings l
LEFT JOIN sources s ON s.id = l.source_id
JOIN modeles m ON m.code = l.product
JOIN familles f ON f.cle = m.famille
WHERE l.suivi = 1 AND m.actif = 1 AND f.active = 1 AND (s.id IS NULL OR s.actif = 1)
"""


def _devise_source(row: dict) -> str:
    params = json.loads(row.get("s_params") or "{}")
    return params.get("currency") or CURRENCY.get(row["country"], "EUR")


def fiches(db, rates_: Optional[dict] = None) -> list:
    """Fiches de la vue publique : suivies, chez un revendeur actif, d'un modèle et d'une famille affichés."""
    disp = settings.get(db, "affichage.devise")
    rates_ = rates_ or rates.taux(db)
    out = []
    for r in db.q(_SQL_FICHES + " ORDER BY l.in_stock DESC, f.rang, m.rang, l.vendor"):
        fam = json.loads(r.get("s_familles") or "[]")
        if fam and r["famille"] not in fam:
            continue
        p = parse_price(r["price"], _devise_source(r))
        conv = rates.convertir(p[0], p[1], disp, rates_) if p else None
        out.append({
            "id": r["id"], "ref": r["sku"], "description": r["description"], "modele": r["product"],
            "modele_nom": r["modele_nom"], "famille": r["famille"], "revendeur": r["source_id"] or r["vendor"],
            "revendeur_nom": r["vendor"], "pays": r["country"], "url": r["url"], "stock": bool(r["in_stock"]),
            "qte": r["qty"], "vu_en_stock": r["last_stock"],
            "controle": max(r["last_checked"] or 0, r["s_checked"] or 0) or None,
            "erreur": r["last_error"] or r["s_error"], "acces": r["acces"] or "direct",
            "prix": p[0] if p else None, "devise": p[1] if p else None, "prix_converti": conv,
        })
    return out


def flux_filtres(f: dict) -> dict:
    return {k: json.loads(f.get(k) or "[]") for k in ("modeles", "pays", "revendeurs", "familles")}


def _accepte(filt: dict, modele: str, pays: str, revendeur: str, famille: str) -> bool:
    return ((not filt["modeles"] or modele in filt["modeles"]) and (not filt["pays"] or pays in filt["pays"])
            and (not filt["revendeurs"] or revendeur in filt["revendeurs"])
            and (not filt["familles"] or famille in filt["familles"]))


def compte_flux(db, f: dict, liste: Optional[list] = None) -> int:
    filt = flux_filtres(f)
    liste = liste if liste is not None else fiches(db)
    return sum(1 for x in liste if x["stock"] and _accepte(filt, x["modele"], x["pays"], x["revendeur"], x["famille"]))


def rss(db, f: dict, base_url: str, limit: int = 60) -> str:
    """Flux RSS 2.0 d'un flux nommé : les dernières remises en stock qui passent ses filtres."""
    filt = flux_filtres(f)
    disp = settings.get(db, "affichage.devise")
    orig_on = settings.get(db, "affichage.prix_origine")
    rates_ = rates.taux(db)
    rows = db.q("SELECT e.id AS eid, e.ts, e.qty AS eqty, e.price AS eprice, l.vendor, l.country, l.product, "
                "l.description, l.url, l.source_id, s.params AS s_params, s.familles AS s_familles, "
                "m.nom AS modele_nom, m.famille FROM events e JOIN listings l ON l.id = e.listing_id "
                "LEFT JOIN sources s ON s.id = l.source_id JOIN modeles m ON m.code = l.product "
                "JOIN familles f ON f.cle = m.famille WHERE e.type = 'in_stock' AND l.suivi = 1 AND m.actif = 1 "
                "AND f.active = 1 AND (s.id IS NULL OR s.actif = 1) ORDER BY e.id DESC LIMIT 1000")
    items = []
    for e in rows:
        if not _accepte(filt, e["product"], e["country"], e["source_id"] or e["vendor"], e["famille"]):
            continue
        p = parse_price(e["eprice"], _devise_source(e))
        prix = ""
        if p:
            conv = rates.convertir(p[0], p[1], disp, rates_)
            prix = rates.formater(conv, disp) if conv is not None else rates.formater(p[0], p[1])
            if orig_on and conv is not None and p[1] != disp:
                prix += f" ({rates.formater(p[0], p[1])})"
        title = f"{e['description']} en stock chez {e['vendor']} ({e['country']})"
        desc = title + (f". Prix : {prix}." if prix else ".") + (f" {e['eqty']} pièces." if e["eqty"] else "")
        pub = format_datetime(datetime.fromtimestamp(e["ts"], tz=timezone.utc), usegmt=True)
        items.append(
            "<item>"
            f"<title>{escape(title)}</title><link>{escape(e['url'])}</link>"
            f"<description>{escape(desc)}</description><pubDate>{pub}</pubDate>"
            f"<guid isPermaLink=\"false\">pipistrelle-{f['cle']}-{e['eid']}</guid>"
            f"<category>{escape(e['modele_nom'])}</category></item>")
        if len(items) >= limit:
            break
    base = base_url.rstrip("/")
    self_url = f"{base}/flux/{f['cle']}.xml"
    now = format_datetime(datetime.fromtimestamp(time.time(), tz=timezone.utc), usegmt=True)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>{escape('Pipistrelle : ' + f['nom'])}</title><link>{escape(base + '/')}</link>"
            f"<description>{escape('Alertes de stock de cartes de développement (' + f['nom'] + ')')}</description>"
            f"<language>fr</language><lastBuildDate>{now}</lastBuildDate><ttl>5</ttl>"
            f'<atom:link href="{escape(self_url)}" rel="self" type="application/rss+xml"/>'
            f"{''.join(items)}</channel></rss>")
