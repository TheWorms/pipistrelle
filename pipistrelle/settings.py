"""Réglages généraux et réglages réseau, rangés dans la table `reglages` (clé -> valeur JSON).

Une clé absente de la base prend sa valeur par défaut ci-dessous. Certaines valeurs par défaut
viennent des variables d'environnement PIPISTRELLE_* (adresses de Gluetun et de FlareSolverr).
"""
from __future__ import annotations

import json
import os
import re

ECHELONS = ("direct", "proxy", "vpn", "flare")
NOMS_ECHELONS = {"direct": "Direct", "proxy": "Proxy", "vpn": "VPN", "flare": "FlareSolverr"}


def _env(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


def defaults() -> dict:
    return {
        # affichage
        "affichage.devise": "EUR",
        "affichage.prix_origine": True,
        "affichage.pleine_largeur": False,
        "affichage.theme": "auto",                 # auto (selon l'appareil), clair, sombre
        # blocs mis en avant sur l'accueil (une carte par modèle, au-dessus du tableau)
        "affichage.mur": True,                     # blocs affichés
        "affichage.mur_stock": "tous",             # tous, stock (en stock seulement), rupture (en rupture seulement)
        "affichage.mur_tri": "catalogue",          # catalogue, prix, prix_desc, stock, pays, nom
        "affichage.mur_pays": "",                  # pays des revendeurs pris en compte (vide : tous)
        "affichage.mur_familles": True,            # regroupés par famille
        "affichage.mur_max": 0,                    # nombre de blocs au plus (0 : tous)
        "taux.source": "bce",                     # bce ou manuel
        "taux.manuels": {"GBP": 0.86, "USD": 1.08, "CHF": 0.94},   # pour 1 €
        # scanner
        "scan.actif": True,
        "scan.intervalle": 300,
        "scan.alea": 60,
        "scan.delai": 20,                          # délai d'attente d'une requête (s)
        "scan.simultanees": 4,
        "scan.attente_max": 3600,                  # attente maximale après erreur (s)
        # administration
        "acces.vue_publique": "ouverte",           # ouverte ou protegee
        # réseau
        "reseau.echelle": list(ECHELONS),
        "reseau.rotation": "refus",                # refus, passage ou fixe
        "reseau.retour_direct_apres": 3600,        # nouvel essai en direct au plus tôt après (s)
        "reseau.ua": "rotation",                   # rotation, fixe ou perso
        "reseau.ua_perso": "",
        "reseau.langue": "fr-FR,fr;q=0.9,en;q=0.7",
        "reseau.pause_min": 3,
        "reseau.pause_max": 6,
        "reseau.cookies": True,
        "reseau.robots": True,
        "reseau.ralentir_429": True,
        "reseau.ip_url": "https://ipinfo.io/json",
        # VPN (conteneur Gluetun)
        "vpn.proxy": _env("PIPISTRELLE_VPN_PROXY", "http://gluetun:8888"),
        "vpn.controle": _env("PIPISTRELLE_VPN_CONTROLE", "http://gluetun:8000"),
        "vpn.coupe_circuit": True,
        "vpn.changer_apres_refus": True,
        "vpn.tout": False,
        # FlareSolverr
        "flare.url": _env("PIPISTRELLE_FLARESOLVERR_URL", "http://flaresolverr:8191/v1"),
        "flare.delai": 60,
        "flare.sortie": "directe",                 # directe, vpn ou proxy
        "flare.sessions": "reutiliser",            # reutiliser ou nouvelle
        # alertes
        "alertes.premier_passage": False,
        # journal : nombre de jours gardés (0 = toujours) ; les passages des revendeurs suivent la même règle
        "journal.conservation": 0,
    }


CHOIX = {
    "affichage.devise": ("EUR", "GBP", "USD", "CHF"),
    "affichage.theme": ("auto", "clair", "sombre"),
    "affichage.mur_stock": ("tous", "stock", "rupture"),
    "affichage.mur_tri": ("catalogue", "prix", "prix_desc", "stock", "pays", "nom"),
    "taux.source": ("bce", "manuel"),
    "acces.vue_publique": ("ouverte", "protegee"),
    "reseau.rotation": ("refus", "passage", "fixe"),
    "reseau.ua": ("rotation", "fixe", "perso"),
    "flare.sortie": ("directe", "vpn", "proxy"),
    "flare.sessions": ("reutiliser", "nouvelle"),
}


def get(db, key: str, default=None):
    row = db.one("SELECT valeur FROM reglages WHERE cle=?", (key,))
    if row is not None:
        return json.loads(row["valeur"])
    if default is not None:
        return default
    return defaults().get(key)


def is_set(db, key: str) -> bool:
    return db.one("SELECT 1 AS x FROM reglages WHERE cle=?", (key,)) is not None


def all_settings(db) -> dict:
    out = defaults()
    for r in db.q("SELECT cle, valeur FROM reglages"):
        out[r["cle"]] = json.loads(r["valeur"])
    return out


def check(key: str, value):
    """Contrôle une valeur avant enregistrement. Lève ValueError avec un message en français."""
    d = defaults()
    if key not in d:
        raise ValueError(f"Réglage inconnu : {key}")
    ref = d[key]
    if key in CHOIX and value not in CHOIX[key]:
        raise ValueError(f"Valeur refusée pour {key} : {value!r}")
    if isinstance(ref, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} attend vrai ou faux")
    elif isinstance(ref, int):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"{key} attend un nombre positif")
        value = int(value)
    elif isinstance(ref, list):
        if not isinstance(value, list):
            raise ValueError(f"{key} attend une liste")
        if key == "reseau.echelle":
            if sorted(value) != sorted(ECHELONS):
                raise ValueError("L'échelle doit contenir direct, proxy, vpn et flare, chacun une fois")
    elif isinstance(ref, dict):
        if not isinstance(value, dict) or not all(isinstance(v, (int, float)) and v > 0 for v in value.values()):
            raise ValueError(f"{key} attend des taux positifs")
        value = {str(k).upper(): float(v) for k, v in value.items()}
    elif isinstance(ref, str):
        if not isinstance(value, str):
            raise ValueError(f"{key} attend un texte")
        value = value.strip()
    if key == "reseau.pause_max" and isinstance(value, int) and value > 120:
        raise ValueError("Pause trop longue (120 s au plus)")
    if key == "affichage.mur_pays":
        value = value.upper()
        if value and not re.fullmatch(r"[A-Z]{2}", value):
            raise ValueError("Pays des blocs : un code de deux lettres (FR, DE, UK…), ou vide pour tous")
    if key == "affichage.mur_max" and value > 200:
        raise ValueError("Nombre de blocs : 200 au plus (0 pour tous)")
    if key == "journal.conservation" and value not in (0, 30, 90, 180):
        raise ValueError("Conservation du journal : toujours (0), 30, 90 ou 180 jours")
    if key == "scan.intervalle" and value < 60:
        raise ValueError("Intervalle trop court : 60 s au minimum (politesse envers les revendeurs)")
    return value


def put(db, key: str, value) -> None:
    value = check(key, value)
    db.x("INSERT INTO reglages(cle,valeur) VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur",
         (key, json.dumps(value, ensure_ascii=False)))


def put_many(db, values: dict) -> None:
    checked = {k: check(k, v) for k, v in values.items()}   # tout contrôler avant d'écrire
    for k, v in checked.items():
        put(db, k, v)
