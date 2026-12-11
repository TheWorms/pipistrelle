"""Migrations numérotées de la base SQLite, appliquées au démarrage dans l'ordre.

Chaque migration est appliquée une seule fois et notée dans la table `schema_version`.
On n'en modifie jamais une qui a été publiée : on en ajoute une nouvelle.
"""
from __future__ import annotations

import json
import sqlite3
import time

# ------------------------------------------------------------------ données de départ (maquette)
FAMILLES = [
    ("rpi", "Raspberry Pi", "#c51a4a", 1),
    ("ard", "Arduino", "#00878f", 1),
    ("esp", "ESP32", "#d9452b", 1),
    ("opi", "Orange Pi", "#f08a00", 1),
    ("jet", "NVIDIA Jetson", "#5f9400", 1),
    ("rad", "Radxa", "#2f6fe0", 0),
]

MODELES = [
    ("PI5", "Pi 5", "rpi", ["raspberry pi 5"]),
    ("PI500", "Pi 500", "rpi", ["raspberry pi 500"]),
    ("PI4", "Pi 4", "rpi", ["raspberry pi 4"]),
    ("PI400", "Pi 400", "rpi", ["raspberry pi 400"]),
    ("PI3", "Pi 3", "rpi", ["raspberry pi 3"]),
    ("PIZERO2", "Pi Zero 2 W", "rpi", ["pi zero 2"]),
    ("PIZERO", "Pi Zero", "rpi", ["pi zero"]),
    ("CM5", "CM5", "rpi", ["cm5", "compute module 5"]),
    ("CM4", "CM4", "rpi", ["cm4", "compute module 4"]),
    ("PICO", "Pico", "rpi", ["raspberry pi pico"]),
    ("UNOR4", "Uno R4", "ard", ["uno r4"]),
    ("UNOQ", "Uno Q", "ard", ["uno q"]),
    ("NANOESP", "Nano ESP32", "ard", ["nano esp32"]),
    ("MEGA", "Mega 2560", "ard", ["mega 2560"]),
    ("S3", "ESP32-S3", "esp", ["esp32-s3", "esp32 s3"]),
    ("C6", "ESP32-C6", "esp", ["esp32-c6", "esp32 c6"]),
    ("OPI5", "Orange Pi 5", "opi", ["orange pi 5"]),
    ("OPIZ3", "Orange Pi Zero 3", "opi", ["orange pi zero 3"]),
    ("ORIN", "Orin Nano", "jet", ["orin nano"]),
    ("ROCK5", "Rock 5B", "rad", ["rock 5b", "rock 5 b"]),
]

EXCLUSIONS = ["kit", "starter", "boîtier", "boitier", "case", "shield", "hat", "alimentation", "power supply",
              "cooler", "ventilateur", "câble", "cable", "écran", "display", "adaptateur", "nappe"]

# Canaux d'alerte proposés (un de chaque, inactifs et vides au départ).
CANAUX = ["telegram", "discord", "matrix", "slack", "mastodon", "bluesky",
          "ntfy", "gotify", "pushover", "courriel", "webhook", "homeassistant"]

EVENEMENTS_DEFAUT = ["retour_stock", "nouveau_en_stock", "echec_1h", "acces_repare"]


# ------------------------------------------------------------------------------- migrations
def _m1_schema_origine(conn: sqlite3.Connection) -> None:
    """Schéma de la première version (fiches, évènements, sources)."""
    from .db import SCHEMA

    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    if "source_id" not in cols:  # base créée par la toute première version
        conn.execute("ALTER TABLE listings ADD COLUMN source_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS li_src ON listings(source_id)")


def _m2_administration(conn: sqlite3.Connection) -> None:
    """Tables de l'administration : catalogue, réseau, alertes, journal, réglages."""
    for col, decl in [
        ("actif", "INTEGER NOT NULL DEFAULT 1"),
        ("intervalle", "INTEGER"),                      # secondes ; NULL = réglage général
        ("acces", "TEXT NOT NULL DEFAULT 'direct'"),    # échelon retenu : direct, proxy, vpn, flare
        ("acces_mode", "TEXT NOT NULL DEFAULT 'auto'"),  # auto (échelle) ou un échelon imposé
        ("echelons", "TEXT NOT NULL DEFAULT '[]'"),     # échelons autorisés (vide = tous)
        ("reparer", "INTEGER NOT NULL DEFAULT 1"),
        ("retour_direct", "INTEGER NOT NULL DEFAULT 1"),
        ("familles", "TEXT NOT NULL DEFAULT '[]'"),     # familles suivies (vide = toutes)
        ("score", "INTEGER"),
        ("alertes", "TEXT NOT NULL DEFAULT 'regles'"),  # regles ou jamais
        ("echec_depuis", "INTEGER"),
        ("alerte_echec", "INTEGER"),
        ("essai_direct", "INTEGER"),
        ("cree", "INTEGER"),
        ("modifie", "INTEGER"),
    ]:
        conn.execute(f"ALTER TABLE sources ADD COLUMN {col} {decl}")
    conn.execute("ALTER TABLE listings ADD COLUMN suivi INTEGER NOT NULL DEFAULT 1")
    conn.execute("ALTER TABLE listings ADD COLUMN modele_force TEXT")
    for stmt in """
        CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS familles (
            cle TEXT PRIMARY KEY, nom TEXT NOT NULL, couleur TEXT NOT NULL DEFAULT '#888888',
            active INTEGER NOT NULL DEFAULT 1, rang INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS modeles (
            code TEXT PRIMARY KEY, nom TEXT NOT NULL, famille TEXT NOT NULL,
            mots_cles TEXT NOT NULL DEFAULT '[]', actif INTEGER NOT NULL DEFAULT 1, rang INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS exclusions (mot TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS passages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT NOT NULL, ts INTEGER NOT NULL,
            resultat TEXT NOT NULL, acces TEXT, fiches INTEGER, requetes INTEGER, duree_ms INTEGER, detail TEXT);
        CREATE INDEX IF NOT EXISTS pa_src ON passages(source_id, id);
        CREATE TABLE IF NOT EXISTS journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, type TEXT NOT NULL,
            revendeur TEXT NOT NULL DEFAULT '', source_id TEXT, detail TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS jo_ts ON journal(ts);
        CREATE TABLE IF NOT EXISTS proxys (
            id INTEGER PRIMARY KEY AUTOINCREMENT, nom TEXT NOT NULL, type TEXT NOT NULL, adresse TEXT NOT NULL,
            utilisateur TEXT NOT NULL DEFAULT '', mot_de_passe TEXT NOT NULL DEFAULT '', pays TEXT NOT NULL DEFAULT '',
            actif INTEGER NOT NULL DEFAULT 1, latence_ms INTEGER, etat TEXT NOT NULL DEFAULT 'inconnu',
            teste INTEGER, ip_sortie TEXT, erreur TEXT);
        CREATE TABLE IF NOT EXISTS canaux (
            id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL UNIQUE, actif INTEGER NOT NULL DEFAULT 0,
            champs TEXT NOT NULL DEFAULT '{}', dernier_envoi INTEGER, dernier_test INTEGER, derniere_erreur TEXT);
        CREATE TABLE IF NOT EXISTS regles (
            id INTEGER PRIMARY KEY AUTOINCREMENT, nom TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            modeles TEXT NOT NULL DEFAULT '[]', pays TEXT NOT NULL DEFAULT '[]', prix_max REAL,
            evenements TEXT NOT NULL DEFAULT '[]', silence_debut INTEGER, silence_fin INTEGER,
            silence_sauf TEXT NOT NULL DEFAULT '[]', regroupement INTEGER NOT NULL DEFAULT 10);
        CREATE TABLE IF NOT EXISTS flux (
            id INTEGER PRIMARY KEY AUTOINCREMENT, nom TEXT NOT NULL, cle TEXT NOT NULL UNIQUE,
            modeles TEXT NOT NULL DEFAULT '[]', pays TEXT NOT NULL DEFAULT '[]',
            revendeurs TEXT NOT NULL DEFAULT '[]', familles TEXT NOT NULL DEFAULT '[]');
        CREATE TABLE IF NOT EXISTS taux (devise TEXT PRIMARY KEY, taux REAL NOT NULL, date TEXT, maj INTEGER);
        CREATE TABLE IF NOT EXISTS admin (
            id INTEGER PRIMARY KEY CHECK (id = 1), utilisateur TEXT NOT NULL, hash TEXT NOT NULL, modifie INTEGER);
        CREATE TABLE IF NOT EXISTS alertes_attente (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, cle TEXT NOT NULL, revendeur TEXT,
            titre TEXT NOT NULL, corps TEXT NOT NULL, lien TEXT);
        CREATE TABLE IF NOT EXISTS alertes_envois (cle TEXT PRIMARY KEY, ts INTEGER NOT NULL)
    """.split(";"):
        if stmt.strip():
            conn.execute(stmt)


def _m3_donnees_de_depart(conn: sqlite3.Connection) -> None:
    """Familles, modèles, mots d'exclusion, canaux, règle générale et flux « Tout » de la maquette."""
    for rang, (cle, nom, couleur, active) in enumerate(FAMILLES):
        conn.execute("INSERT OR IGNORE INTO familles(cle,nom,couleur,active,rang) VALUES(?,?,?,?,?)",
                     (cle, nom, couleur, active, rang))
    for rang, (code, nom, fam, mots) in enumerate(MODELES):
        conn.execute("INSERT OR IGNORE INTO modeles(code,nom,famille,mots_cles,actif,rang) VALUES(?,?,?,?,1,?)",
                     (code, nom, fam, json.dumps(mots, ensure_ascii=False), rang))
    for mot in EXCLUSIONS:
        conn.execute("INSERT OR IGNORE INTO exclusions(mot) VALUES(?)", (mot,))
    for t in CANAUX:
        conn.execute("INSERT OR IGNORE INTO canaux(type) VALUES(?)", (t,))
    if not conn.execute("SELECT 1 FROM regles").fetchone():
        conn.execute("INSERT INTO regles(nom,evenements) VALUES('Règle générale',?)", (json.dumps(EVENEMENTS_DEFAUT),))
    conn.execute("INSERT OR IGNORE INTO flux(nom,cle) VALUES('Tout','tout')")


def _m4_fiches_ecartees(conn: sqlite3.Connection) -> None:
    """Raison du masquage d'une fiche par le catalogue (mot d'exclusion…), pour la rendre si le mot est retiré.
    NULL : fiche suivie, ou décochée à la main dans l'assistant (jamais rendue d'office)."""
    conn.execute("ALTER TABLE listings ADD COLUMN ecarte TEXT")


def _m5_reprises_et_absences(conn: sqlite3.Connection) -> None:
    """Contrôle complet du 11/12/2026. alertes_reprise : alertes dont l'envoi a échoué sur un canal, à renvoyer.
    listings.absences : passages réussis de suite où la fiche n'a plus été vue chez son revendeur (elle est masquée
    au bout de trois, « ecarte = disparue », et revient d'elle-même si elle reparaît)."""
    conn.execute("CREATE TABLE alertes_reprise (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, "
                 "canal_id INTEGER NOT NULL, titre TEXT NOT NULL, corps TEXT NOT NULL, lien TEXT, revendeur TEXT, "
                 "source_id TEXT, essais INTEGER NOT NULL DEFAULT 1, prochain INTEGER NOT NULL)")
    conn.execute("ALTER TABLE listings ADD COLUMN absences INTEGER NOT NULL DEFAULT 0")


MIGRATIONS = [
    (1, "schéma d'origine", _m1_schema_origine),
    (2, "tables de l'administration", _m2_administration),
    (3, "données de départ de la maquette", _m3_donnees_de_depart),
    (4, "raison du masquage des fiches", _m4_fiches_ecartees),
    (5, "reprise des alertes, fiches disparues", _m5_reprises_et_absences),
]


def appliquer(conn: sqlite3.Connection) -> list:
    """Applique les migrations manquantes, chacune dans sa transaction. Renvoie les numéros appliqués."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, nom TEXT NOT NULL, "
                 "applique INTEGER NOT NULL)")
    conn.commit()
    faites = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    appliquees = []
    for num, nom, fn in MIGRATIONS:
        if num in faites:
            continue
        with conn:
            conn.execute("BEGIN")  # le DDL n'ouvre pas de transaction tout seul : migration atomique
            fn(conn)
            conn.execute("INSERT INTO schema_version(version,nom,applique) VALUES(?,?,?)", (num, nom, int(time.time())))
        appliquees.append(num)
    return appliquees


def version(conn: sqlite3.Connection) -> int:
    r = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return r[0] or 0
