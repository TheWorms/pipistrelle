"""Import et export de la configuration au format TOML.

- Au premier lancement, base vide seulement : import de config.toml (et de sources.toml à côté).
- Écran Réglages : export de toute la configuration, et import d'un texte TOML collé (même format,
  ou ancien format de config.toml). Les secrets (mots de passe, jetons) ne sont jamais exportés.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import tomllib
from typing import Optional

from . import settings
from .config import CURRENCY, load_config, normalize_listing, normalize_source
from .db import SRC_COLS, source_id

log = logging.getLogger("pipistrelle.import")

# colonnes de `sources` gérées par l'administration (le reste va dans params)
SOURCE_COLS = ("actif", "intervalle", "acces", "acces_mode", "echelons", "reparer", "retour_direct", "familles",
               "alertes")
SOURCE_JSON = ("echelons", "familles")
ECHELON_FETCH = {"flaresolverr": "flare"}


# ------------------------------------------------------------------------------- TOML
def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_val(x)}" for k, x in v.items()) + " }"
    return json.dumps(str(v), ensure_ascii=False)


def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _table(name: str, values: dict, array: bool = False, indent: str = "") -> str:
    head = f"{indent}[[{name}]]" if array else f"{indent}[{name}]"
    lines = [head] + [f"{indent}{_key(k)} = {_val(v)}" for k, v in values.items() if v is not None]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------ export
def export_toml(db) -> str:
    s = settings.all_settings(db)
    parts = ["# Pipistrelle : configuration complète (sans les mots de passe ni les jetons).\n"
             f"# Exportée le {time.strftime('%d/%m/%Y à %H:%M')}. Se recolle dans Réglages > Importer.\n"]
    for f in db.q("SELECT * FROM familles ORDER BY rang, nom"):
        parts.append(_table("famille", {"cle": f["cle"], "nom": f["nom"], "couleur": f["couleur"],
                                        "active": bool(f["active"])}, array=True))
        for m in db.q("SELECT * FROM modeles WHERE famille=? ORDER BY rang, code", (f["cle"],)):
            parts.append(_table("famille.modele", {"code": m["code"], "nom": m["nom"],
                                                   "mots_cles": json.loads(m["mots_cles"]),
                                                   "actif": bool(m["actif"])}, array=True, indent="  "))
    groups: dict = {}
    for k, v in s.items():
        g, _, name = k.partition(".")
        groups.setdefault(g, {})[name] = v
    for g in ("affichage", "taux", "scan", "acces", "reseau", "vpn", "flare", "alertes"):
        if g in groups:
            parts.append(_table(f"reglages.{g}", groups[g]))
    parts.append(_table("catalogue", {"exclusions": [r["mot"] for r in db.q("SELECT mot FROM exclusions ORDER BY mot")]}))
    for p in db.q("SELECT * FROM proxys ORDER BY id"):
        parts.append(_table("proxy", {"nom": p["nom"], "type": p["type"], "adresse": p["adresse"],
                                      "utilisateur": p["utilisateur"] or None, "pays": p["pays"] or None,
                                      "actif": bool(p["actif"])}, array=True))
    from .alerts import CHANNEL_TYPES

    for c in db.q("SELECT * FROM canaux ORDER BY id"):
        spec = CHANNEL_TYPES.get(c["type"], {})
        champs = {k: v for k, v in json.loads(c["champs"]).items()
                  if k not in spec.get("secrets", ()) and v not in ("", None)}
        if champs or c["actif"]:
            parts.append(_table("canal", {"type": c["type"], "actif": bool(c["actif"]), "champs": champs}, array=True))
    for r in db.q("SELECT * FROM regles ORDER BY id"):
        parts.append(_table("regle", {
            "nom": r["nom"], "active": bool(r["active"]), "modeles": json.loads(r["modeles"]),
            "pays": json.loads(r["pays"]), "prix_max": r["prix_max"], "evenements": json.loads(r["evenements"]),
            "silence_debut": r["silence_debut"], "silence_fin": r["silence_fin"],
            "silence_sauf": json.loads(r["silence_sauf"]), "regroupement": r["regroupement"]}, array=True))
    for f in db.q("SELECT * FROM flux ORDER BY id"):
        parts.append(_table("flux", {"nom": f["nom"], "cle": f["cle"], "modeles": json.loads(f["modeles"]),
                                     "pays": json.loads(f["pays"]), "revendeurs": json.loads(f["revendeurs"]),
                                     "familles": json.loads(f["familles"])}, array=True))
    for src in db.q("SELECT * FROM sources ORDER BY vendor"):
        params = json.loads(src["params"] or "{}")
        out = {"vendor": src["vendor"], "country": src["country"], "adapter": src["adapter"], "url": src["url"]}
        out.update({k: v for k, v in params.items() if not k.startswith("_")})
        for col in SOURCE_COLS:
            v = src.get(col)
            if v is None:
                continue
            out[col] = json.loads(v) if col in SOURCE_JSON else (bool(v) if col in ("actif", "reparer",
                                                                                    "retour_direct") else v)
        parts.append(_table("source", out, array=True))
    for l in db.q("SELECT * FROM listings WHERE source_id IS NULL ORDER BY vendor"):
        out = {k: l[k] for k in ("vendor", "country", "product", "sku", "description", "url", "adapter")}
        out.update(json.loads(l["params"] or "{}"))
        parts.append(_table("listing", out, array=True))
    return "\n".join(p for p in parts if p)


# ------------------------------------------------------------------------------ import
def _source_row(db, s: dict, now: int) -> str:
    """Crée ou met à jour un revendeur (retrouvé par nom ou par adresse). Renvoie son identifiant."""
    s = dict(s)
    admin = {k: s.pop(k) for k in list(s) if k in SOURCE_COLS}
    fetch = s.get("fetch")
    if fetch in ECHELON_FETCH and "acces" not in admin:
        admin["acces"] = ECHELON_FETCH[fetch]
    base = {k: s[k] for k in SRC_COLS}
    params = {k: v for k, v in s.items() if k not in SRC_COLS}
    found = db.one("SELECT id FROM sources WHERE lower(vendor)=lower(?) OR url=?", (base["vendor"], base["url"]))
    sid = found["id"] if found else source_id(base)
    vals = {**base, "params": json.dumps(params, ensure_ascii=False), "id": sid}
    if found:
        db.x("UPDATE sources SET vendor=:vendor,country=:country,adapter=:adapter,url=:url,params=:params WHERE id=:id",
             vals)
    else:
        db.x("INSERT INTO sources(id,vendor,country,adapter,url,params,cree) VALUES(:id,:vendor,:country,:adapter,"
             ":url,:params,:cree)", {**vals, "cree": now})
    for col, v in admin.items():
        if col in SOURCE_JSON:
            v = json.dumps(v if isinstance(v, list) else [], ensure_ascii=False)
        elif isinstance(v, bool):
            v = int(v)
        db.x(f"UPDATE sources SET {col}=? WHERE id=?", (v, sid))
    db.x("UPDATE sources SET modifie=? WHERE id=?", (now, sid))
    return sid


def _channels_from_notify(db, n: dict) -> int:
    from .alerts import channel_from_legacy

    count = 0
    for kind, champs in channel_from_legacy(n):
        row = db.one("SELECT champs FROM canaux WHERE type=?", (kind,))
        merged = {**json.loads(row["champs"]), **champs} if row else champs
        db.x("UPDATE canaux SET champs=?, actif=1 WHERE type=?", (json.dumps(merged, ensure_ascii=False), kind))
        count += 1
    regle = db.one("SELECT id FROM regles ORDER BY id LIMIT 1")
    if regle:
        if n.get("products"):
            db.x("UPDATE regles SET modeles=? WHERE id=?", (json.dumps([str(p).upper() for p in n["products"]]), regle["id"]))
        if n.get("countries"):
            db.x("UPDATE regles SET pays=? WHERE id=?", (json.dumps([str(p).upper() for p in n["countries"]]), regle["id"]))
    return count


def _legacy_settings(db, data: dict) -> None:
    sc = data.get("scan") or {}
    pairs = {"interval": "scan.intervalle", "jitter": "scan.alea", "timeout": "scan.delai", "workers": "scan.simultanees"}
    for old, new in pairs.items():
        if old in sc:
            settings.put(db, new, int(sc[old]))
    if "host_delay" in sc:
        d = max(0, int(sc["host_delay"]))
        settings.put(db, "reseau.pause_min", d)
        settings.put(db, "reseau.pause_max", d + 3 if d else 0)
    if sc.get("flaresolverr_url"):
        settings.put(db, "flare.url", str(sc["flaresolverr_url"]))
    from .config import DEFAULT_UA

    if sc.get("user_agent") and sc["user_agent"] != DEFAULT_UA:
        settings.put(db, "reseau.ua", "perso")
        settings.put(db, "reseau.ua_perso", str(sc["user_agent"]))
    if (data.get("notify") or {}).get("notify_initial"):
        settings.put(db, "alertes.premier_passage", True)


# Réglages qui disent où envoyer des requêtes ou des secrets : ils viennent du déploiement (variables d'environnement,
# page Réseau), jamais d'un fichier importé — un « catalogue partagé » ne doit pas pouvoir détourner le scanner.
REGLAGES_NON_IMPORTES = ("vpn.proxy", "vpn.controle", "flare.url", "reseau.ip_url")
_COULEUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def valider(data: dict) -> None:
    """Refuse un fichier dangereux ou bancal avant d'écrire quoi que ce soit (mêmes règles que les formulaires).
    Avant la 1.11.0, l'import acceptait une adresse file://, une couleur libre (injectée dans la page), un
    intervalle non numérique (qui cassait ensuite la liste des revendeurs)."""
    from .adapters import ADAPTERS, DISCOVERERS
    from .network import adresse_interne

    def adresse(u, quoi):
        raison = adresse_interne(str(u))
        if raison:
            raise ValueError(f"Import refusé : {quoi} « {str(u)[:80]} » : {raison}")

    for f in data.get("famille", []) or []:
        if "couleur" in f and not _COULEUR.match(str(f["couleur"])):
            raise ValueError(f"Import refusé : couleur « {str(f['couleur'])[:30]} » (attendu : #rrggbb)")
    for s in data.get("source", []) or []:
        nom = str(s.get("vendor") or s.get("url") or "?")[:60]
        for u in [s.get("url"), *(s.get("urls") or []), *(s.get("pages_produits") or [])]:
            if u is not None:
                adresse(u, f"adresse du revendeur {nom}")
        if s.get("adapter") is not None and s["adapter"] not in DISCOVERERS:
            raise ValueError(f"Import refusé : méthode inconnue pour {nom} : {str(s['adapter'])[:30]}")
        iv = s.get("intervalle")
        if iv is not None and (isinstance(iv, bool) or not isinstance(iv, int) or not 60 <= iv <= 7 * 86400):
            raise ValueError(f"Import refusé : intervalle de {nom} (en secondes, de 60 à 604800)")
        for k, rx in (("currency", r"[A-Za-z]{3}"), ("country", r"[A-Za-z]{2,3}")):
            if s.get(k) is not None and not re.fullmatch(rx, str(s[k])):
                raise ValueError(f"Import refusé : {k} de {nom} : « {str(s[k])[:20]} »")
    for l in data.get("listing", []) or []:
        if l.get("url") is not None:
            adresse(l["url"], "adresse de fiche")
        if l.get("adapter") is not None and l["adapter"] not in ADAPTERS:
            raise ValueError(f"Import refusé : méthode de fiche inconnue : {str(l['adapter'])[:30]}")
        if l.get("currency") is not None and not re.fullmatch(r"[A-Za-z]{3}", str(l["currency"])):
            raise ValueError(f"Import refusé : devise de fiche « {str(l['currency'])[:20]} »")
        for k in ("in_regex", "out_regex"):
            if l.get(k) is not None:
                if len(str(l[k])) > 200:
                    raise ValueError(f"Import refusé : {k} trop long (200 caractères au plus)")
                try:
                    re.compile(str(l[k]))
                except re.error:
                    raise ValueError(f"Import refusé : {k} n'est pas une expression valide") from None


def import_data(db, data: dict, base_dir: Optional[str] = None, garder_choix: bool = False) -> dict:
    """Importe un dict TOML (ancien format config.toml ou format d'export). Renvoie un résumé chiffré.

    garder_choix : les familles et modèles déjà en base gardent leur interrupteur (affichée, actif) ; sert au
    réimport d'un fichier livré, pour ne pas rallumer ce que l'administrateur a éteint."""
    valider(data)
    now = int(time.time())
    out = {"revendeurs": 0, "fiches": 0, "familles": 0, "modeles": 0, "canaux": 0, "proxys": 0, "flux": 0,
           "reglages": 0}
    # catalogue
    for rang, f in enumerate(data.get("famille", [])):
        cle = str(f.get("cle") or re.sub(r"[^a-z0-9]", "", str(f["nom"]).lower())[:12] or f"f{rang}")
        db.x("INSERT INTO familles(cle,nom,couleur,active,rang) VALUES(?,?,?,?,?) ON CONFLICT(cle) DO UPDATE SET "
             "nom=excluded.nom, couleur=excluded.couleur" + ("" if garder_choix else ", active=excluded.active"),
             (cle, str(f["nom"]), str(f.get("couleur", "#888888")), int(bool(f.get("active", True))), rang))
        out["familles"] += 1
        for mr, m in enumerate(f.get("modele", [])):
            db.x("INSERT INTO modeles(code,nom,famille,mots_cles,actif,rang) VALUES(?,?,?,?,?,?) ON CONFLICT(code) DO "
                 "UPDATE SET nom=excluded.nom, famille=excluded.famille, mots_cles=excluded.mots_cles"
                 + ("" if garder_choix else ", actif=excluded.actif"), (str(m["code"]).upper(), str(m["nom"]), cle,
                                          json.dumps([str(k).lower() for k in m.get("mots_cles", [])],
                                                     ensure_ascii=False), int(bool(m.get("actif", True))), mr))
            out["modeles"] += 1
    excl = (data.get("catalogue") or {}).get("exclusions", data.get("exclusions"))
    if isinstance(excl, list):
        for mot in excl:
            db.x("INSERT OR IGNORE INTO exclusions(mot) VALUES(?)", (str(mot).lower().strip(),))
    if out["familles"] or excl:
        db.toucher_catalogue()
    # réglages
    for group, values in (data.get("reglages") or {}).items():
        for k, v in (values or {}).items():
            if f"{group}.{k}" in REGLAGES_NON_IMPORTES:
                log.warning("import : réglage %s.%s ignoré (il vient du déploiement, pas d'un fichier)", group, k)
                continue
            try:
                settings.put(db, f"{group}.{k}", v)
                out["reglages"] += 1
            except ValueError as e:
                log.warning("import : %s", e)
    _legacy_settings(db, data)
    # réseau
    for p in data.get("proxy", []):
        if not db.one("SELECT id FROM proxys WHERE adresse=?", (str(p["adresse"]),)):
            db.x("INSERT INTO proxys(nom,type,adresse,utilisateur,pays,actif) VALUES(?,?,?,?,?,?)",
                 (str(p.get("nom") or p["adresse"]), str(p.get("type", "HTTP")).upper(), str(p["adresse"]),
                  str(p.get("utilisateur", "")), str(p.get("pays", "")).upper(), int(bool(p.get("actif", True)))))
            out["proxys"] += 1
    # alertes
    if data.get("notify"):
        out["canaux"] += _channels_from_notify(db, data["notify"])
    for c in data.get("canal", []):
        row = db.one("SELECT champs FROM canaux WHERE type=?", (str(c["type"]),))
        if row is None:
            continue
        merged = {**json.loads(row["champs"]), **(c.get("champs") or {})}
        db.x("UPDATE canaux SET champs=?, actif=? WHERE type=?",
             (json.dumps(merged, ensure_ascii=False), int(bool(c.get("actif"))), str(c["type"])))
        out["canaux"] += 1
    for i, r in enumerate(data.get("regle", [])):
        row = db.q("SELECT id FROM regles ORDER BY id")
        vals = (str(r.get("nom", "Règle")), int(bool(r.get("active", True))), json.dumps(r.get("modeles", [])),
                json.dumps(r.get("pays", [])), r.get("prix_max"), json.dumps(r.get("evenements", [])),
                r.get("silence_debut"), r.get("silence_fin"), json.dumps(r.get("silence_sauf", [])),
                int(r.get("regroupement", 10)))
        if i < len(row):
            db.x("UPDATE regles SET nom=?,active=?,modeles=?,pays=?,prix_max=?,evenements=?,silence_debut=?,"
                 "silence_fin=?,silence_sauf=?,regroupement=? WHERE id=?", vals + (row[i]["id"],))
        else:
            db.x("INSERT INTO regles(nom,active,modeles,pays,prix_max,evenements,silence_debut,silence_fin,"
                 "silence_sauf,regroupement) VALUES(?,?,?,?,?,?,?,?,?,?)", vals)
    for f in data.get("flux", []):
        cle = slug(str(f.get("cle") or f["nom"]))
        db.x("INSERT INTO flux(nom,cle,modeles,pays,revendeurs,familles) VALUES(?,?,?,?,?,?) ON CONFLICT(cle) DO "
             "UPDATE SET nom=excluded.nom, modeles=excluded.modeles, pays=excluded.pays, "
             "revendeurs=excluded.revendeurs, familles=excluded.familles",
             (str(f["nom"]), cle, json.dumps(f.get("modeles", [])), json.dumps(f.get("pays", [])),
              json.dumps(f.get("revendeurs", [])), json.dumps(f.get("familles", []))))
        out["flux"] += 1
    # revendeurs et fiches
    for i, s in enumerate(data.get("source", [])):
        _source_row(db, normalize_source(s, i), now)
        out["revendeurs"] += 1
    listings = [normalize_listing(x, i) for i, x in enumerate(data.get("listing", []))]
    if listings:
        db.add_listings(listings)
        out["fiches"] = len(listings)
    return out


def slug(texte: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFD", texte.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60] or "flux"


def import_text(db, text: str, garder_choix: bool = False) -> dict:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"TOML illisible : {e}") from None
    return import_data(db, data, garder_choix=garder_choix)


def base_vide(db) -> bool:
    return (db.one("SELECT COUNT(*) AS n FROM sources")["n"] == 0
            and db.one("SELECT COUNT(*) AS n FROM listings")["n"] == 0)


def first_launch_import(db, config_path: Optional[str]) -> Optional[dict]:
    """Importe config.toml (et sources.toml à côté) une seule fois, et seulement si la base est vide."""
    if settings.is_set(db, "import.premier_lancement") or not base_vide(db):
        return None
    summary = None
    if config_path and os.path.exists(config_path):
        with open(config_path, "rb") as f:
            data = tomllib.load(f)
        cfg = load_config(config_path)            # fusionne sources.toml s'il existe
        data["source"] = [{k: v for k, v in s.items()} for s in cfg["source"]]
        summary = import_data(db, data)
        db.journal("acces", f"Configuration importée depuis {os.path.basename(config_path)} : "
                            f"{summary['revendeurs']} revendeurs, {summary['canaux']} canaux d'alerte")
        log.info("premier lancement : %s importé (%s)", config_path, summary)
    db.x("INSERT INTO reglages(cle,valeur) VALUES('import.premier_lancement',?)", (json.dumps(int(time.time())),))
    return summary


__all__ = ["export_toml", "import_data", "import_text", "first_launch_import", "slug", "CURRENCY"]


# Fichiers livrés avec Pipistrelle, importés une fois au démarrage. Augmenter la version d'un fichier quand il change :
# il est alors réimporté (ajout ou mise à jour, sans rien retirer ; un revendeur supprimé à la main reviendrait).
INCLUS = [
    ("catalogue-cartes.toml", "import.catalogue_cartes", 6, "Catalogue des cartes"),
    ("revendeurs-conseilles.toml", "import.revendeurs_conseilles", 1, "Revendeurs vérifiés"),
    ("revendeurs-conseilles-2.toml", "import.revendeurs_conseilles_2", 1, "Revendeurs des familles sans revendeur"),
    ("revendeurs-conseilles-3.toml", "import.revendeurs_conseilles_3", 1, "Revendeurs du rapprochement des tableaux"),
    ("revendeurs-conseilles-4.toml", "import.revendeurs_conseilles_4", 1, "Revendeurs lus par leur rayon"),
    ("revendeurs-conseilles-5.toml", "import.revendeurs_conseilles_5", 1, "Revendeurs de la recherche plus poussée"),
    ("revendeurs-conseilles-6.toml", "import.revendeurs_conseilles_6", 1, "Revendeurs des familles sans boutique"),
    ("revendeurs-conseilles-7.toml", "import.revendeurs_conseilles_7", 1, "Revendeurs de la recherche complète"),
    ("revendeurs-conseilles-8.toml", "import.revendeurs_conseilles_8", 1, "Revendeurs de rpilocator"),
]
DONNEES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "donnees")


def imports_inclus(db, dossier: str = DONNEES) -> list:
    """Importe les fichiers livrés (catalogue des cartes, revendeurs vérifiés) qui ne l'ont pas encore été."""
    faits = []
    for fichier, cle, version, nom in INCLUS:
        row = db.one("SELECT valeur FROM reglages WHERE cle=?", (cle,))
        if row is not None and json.loads(row["valeur"]) >= version:
            continue
        chemin = os.path.join(dossier, fichier)
        if not os.path.exists(chemin):
            log.warning("fichier livré absent : %s", chemin)
            continue
        with open(chemin, encoding="utf-8") as f:   # réimport d'une nouvelle version : les interrupteurs sont gardés
            out = import_text(db, f.read(), garder_choix=row is not None)
        detail = ", ".join(f"{v} {k}" for k, v in out.items() if v)
        db.journal("acces", f"{nom} ajouté (version {version}) : {detail}", "Réglages")
        log.info("%s importé : %s", fichier, detail)
        db.x("INSERT INTO reglages(cle,valeur) VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur",
             (cle, json.dumps(version)))
        faits.append((fichier, out))
    return faits
