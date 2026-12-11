"""Compte d'administration : identifiant et mot de passe haché (pbkdf2), clé de session dans data/."""
from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import time
from typing import Optional

from werkzeug.security import check_password_hash, generate_password_hash

log = logging.getLogger("pipistrelle.auth")

HASH_METHOD = "pbkdf2:sha256:600000"


def ensure_admin(db, user: Optional[str], password: Optional[str]) -> bool:
    """Crée le compte au premier démarrage à partir de PIPISTRELLE_ADMIN_USER / _PASSWORD.

    Ensuite le compte en base fait foi (il se change dans l'écran Réglages). Renvoie True si un compte existe.
    """
    if db.one("SELECT 1 AS x FROM admin WHERE id=1"):
        return True
    if not (user and password):
        log.warning("Aucun compte d'administration : définir PIPISTRELLE_ADMIN_USER et PIPISTRELLE_ADMIN_PASSWORD "
                    "puis redémarrer")
        return False
    set_admin(db, user, password)
    log.info("compte d'administration « %s » créé", user)
    return True


def set_admin(db, user: str, password: str) -> None:
    user = (user or "").strip()
    if not user:
        raise ValueError("Identifiant vide")
    if len(password or "") < 8:
        raise ValueError("Mot de passe trop court : 8 caractères au moins")
    h = generate_password_hash(password, method=HASH_METHOD)
    db.x("INSERT INTO admin(id,utilisateur,hash,modifie) VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
         "utilisateur=excluded.utilisateur, hash=excluded.hash, modifie=excluded.modifie", (user, h, int(time.time())))


def check_login(db, user: str, password: str) -> bool:
    row = db.one("SELECT utilisateur, hash FROM admin WHERE id=1")
    if row is None:
        check_password_hash(generate_password_hash("x", method=HASH_METHOD), password or "")  # même durée
        return False
    same_user = hmac.compare_digest((user or "").strip().encode(), row["utilisateur"].encode())
    return check_password_hash(row["hash"], password or "") and same_user


def epoque(db, nouvelle: bool = False) -> str:
    """Valeur portée par chaque session et comparée à chaque requête : la changer (déconnexion, nouveau mot de
    passe) ferme d'un coup toutes les sessions ouvertes, y compris un cookie volé. Avant la 1.11.0, un cookie
    restait valable 14 jours quoi qu'on fasse."""
    row = None if nouvelle else db.one("SELECT valeur FROM reglages WHERE cle='auth.epoque'")
    if row is not None:
        return json.loads(row["valeur"])
    val = secrets.token_hex(16)
    db.x("INSERT INTO reglages(cle,valeur) VALUES('auth.epoque',?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur",
         (json.dumps(val),))
    return val


def admin_user(db) -> Optional[str]:
    row = db.one("SELECT utilisateur FROM admin WHERE id=1")
    return row["utilisateur"] if row else None


def secret_key(data_dir: str) -> bytes:
    """Clé de signature des sessions : générée au premier lancement, gardée dans data/secret_key."""
    path = os.path.join(data_dir, "secret_key")
    if os.path.exists(path):
        with open(path, "rb") as f:
            key = f.read().strip()
        if len(key) >= 32:
            return key
    key = secrets.token_hex(32).encode()
    os.makedirs(data_dir, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key
