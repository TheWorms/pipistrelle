from __future__ import annotations

import copy
import os
import tomllib

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULTS = {
    "server": {"host": "0.0.0.0", "port": 8080, "db": "data/pipistrelle.db"},
    "scan": {
        "interval": 300,      # secondes entre deux contrôles d'une même fiche / source
        "jitter": 60,         # aléa ajouté (0..jitter) pour ne pas être régulier
        "timeout": 20,
        "workers": 4,
        "host_delay": 3,      # secondes mini entre deux requêtes vers un même site
        "user_agent": DEFAULT_UA,
        "flaresolverr_url": "",   # ex. http://localhost:8191/v1 (pour fetch = "flaresolverr")
    },
    "notify": {
        "notify_initial": False,   # prévenir aussi si déjà en stock au 1er passage
        "ntfy_url": "",            # ex. https://ntfy.sh/mon-sujet-secret
        "telegram_token": "",
        "telegram_chat_id": "",
        "webhook_url": "",         # Discord / Slack / Mattermost (JSON content+text)
        "products": [],            # filtres : liste vide = tout
        "countries": [],
        "vendors": [],
    },
}


CURRENCY = {"FR": "EUR", "DE": "EUR", "IT": "EUR", "NL": "EUR", "BE": "EUR", "AT": "EUR", "ES": "EUR", "PT": "EUR",
            "UK": "GBP", "US": "USD", "CN": "USD", "CH": "CHF", "SE": "SEK", "DK": "DKK", "PL": "PLN", "CA": "CAD",
            "AU": "AUD", "IN": "INR", "MX": "MXN", "ZA": "ZAR", "TR": "TRY"}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _require(raw: dict, keys: tuple, label: str, idx: int) -> None:
    for key in keys:
        if not raw.get(key):
            raise ValueError(f"[[{label}]] n°{idx + 1}: champ obligatoire manquant: {key}")


def normalize_listing(raw: dict, idx: int = 0) -> dict:
    _require(raw, ("vendor", "country", "product", "url"), "listing", idx)
    l = dict(raw)
    l["country"] = str(l["country"]).upper()
    l["product"] = str(l["product"]).upper()
    l.setdefault("adapter", "jsonld")
    if CURRENCY.get(l["country"]):
        l.setdefault("currency", CURRENCY[l["country"]])
    l.setdefault("sku", "")
    l.setdefault("description", l["product"])
    return l


def normalize_source(raw: dict, idx: int = 0) -> dict:
    _require(raw, ("vendor", "country", "url"), "source", idx)
    s = dict(raw)
    s["country"] = str(s["country"]).upper()
    s.setdefault("adapter", "shopify_collection")
    if CURRENCY.get(s["country"]):
        s.setdefault("currency", CURRENCY[s["country"]])
    return s


def load_config(path: str | None) -> dict:
    data: dict = {}
    if path:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    cfg = _merge(DEFAULTS, {k: v for k, v in data.items() if k not in ("listing", "source")})
    cfg["listing"] = [normalize_listing(x, i) for i, x in enumerate(data.get("listing", []))]
    sources = list(data.get("source", []))
    extra = os.path.join(os.path.dirname(os.path.abspath(path)), "sources.toml") if path else ""
    if extra and os.path.exists(extra):  # revendeurs validés par `python -m pipistrelle probe`
        with open(extra, "rb") as f:
            key = lambda s: (str(s.get("vendor", "")).lower(), str(s.get("country", "")).upper())
            known = {key(s) for s in sources}
            sources += [s for s in tomllib.load(f).get("source", []) if key(s) not in known]
    cfg["source"] = [normalize_source(x, i) for i, x in enumerate(sources)]
    return cfg
