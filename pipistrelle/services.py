"""Services optionnels (FlareSolverr, VPN Gluetun) : état, et installation depuis l'interface.

Deux modes :
- guidé (par défaut) : l'interface montre l'état et fabrique les lignes du .env et la commande à lancer ;
- pilotage (PIPISTRELLE_PILOTAGE=1, avec docker-compose.pilotage.yml) : le conteneur a accès au démon Docker
  et au dossier du projet ; il écrit le .env et lance « docker compose up -d <service> » lui-même.
  C'est l'équivalent d'un accès root à la machine hôte : à n'activer que sur un hôte dédié à Pipistrelle.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from typing import Callable, Optional

log = logging.getLogger("pipistrelle.services")

SERVICES = {
    "flare": {"nom": "FlareSolverr", "profil": "cloudflare", "service": "flaresolverr",
              "image": "ghcr.io/flaresolverr/flaresolverr:latest"},
    "vpn": {"nom": "VPN (Gluetun)", "profil": "vpn", "service": "gluetun", "image": "qmcgaw/gluetun:v3"},
}
ACTIONS = ("installer", "demarrer", "arreter", "desinstaller")
FOURNISSEURS = ["protonvpn", "mullvad", "airvpn", "nordvpn", "surfshark", "private internet access", "windscribe",
                "ivpn", "custom"]
TYPES_VPN = ["wireguard", "openvpn"]
SOCKET = "/var/run/docker.sock"
_SUR = re.compile(r"^[A-Za-z0-9._:/@+,=-]+$")


def valeur_env(v: str) -> str:
    """Valeur pour .env : entre apostrophes dès qu'elle sort des caractères sûrs (même règle que le script de déploiement)."""
    v = str(v)
    # une barre oblique inverse en fin de valeur « échappe » l'apostrophe fermante pour docker compose : la valeur
    # suivante devient alors une variable choisie par celui qui tape (audit du 11/12/2026)
    if any(c in v for c in "'\"\\`$") or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError("Caractère refusé dans une valeur du .env (apostrophe, guillemet, barre inverse, $, retour "
                         "à la ligne)")
    return v if _SUR.match(v) else f"'{v}'"


def lire_env(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            out[k.strip()] = v
    return out


def regler_env(path: str, valeurs: dict) -> None:
    """Remplace (ou ajoute) des lignes CLÉ=valeur dans le .env, sans toucher au reste ; droits conservés."""
    lignes = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
    restant = dict(valeurs)
    out = []
    for line in lignes:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in restant:
            out.append(f"{k}={valeur_env(restant.pop(k))}")
        else:
            out.append(line)
    out += [f"{k}={valeur_env(v)}" for k, v in restant.items()]
    texte = "\n".join(out) + "\n"
    # écrit sur place : même fichier, même propriétaire, mêmes droits, et aucun droit d'écriture sur le dossier.
    # Le nouveau contenu est écrit par-dessus l'ancien puis le fichier est raccourci : un disque plein ou un arrêt
    # brutal ne laisse jamais un .env vide (la clé WireGuard n'existe que là).
    donnees = texte.encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        ecrit = 0
        while ecrit < len(donnees):
            ecrit += os.write(fd, donnees[ecrit:])
        os.ftruncate(fd, len(donnees))
        os.fsync(fd)
    finally:
        os.close(fd)


def profils(env: dict) -> list:
    return [p for p in env.get("COMPOSE_PROFILES", "").replace(" ", "").split(",") if p]


CUSTOM = ("WIREGUARD_ADDRESSES", "WIREGUARD_PUBLIC_KEY", "WIREGUARD_PRESHARED_KEY", "VPN_ENDPOINT_IP",
          "VPN_ENDPOINT_PORT")


_CLE_WG = re.compile(r"^[A-Za-z0-9+/]{42,43}={0,2}$")
_PAYS_VPN = re.compile(r"^[A-Za-zÀ-ÿ ,.()-]{1,120}$")


def cle_wireguard(v: str, nom: str = "clé privée WireGuard") -> str:
    if not _CLE_WG.match(v or ""):
        raise ValueError(f"VPN : {nom} invalide (44 caractères en base64 attendus)")
    return v


def reglages_vpn_custom(options: dict, fournisseur: str) -> dict:
    """Variables de Gluetun pour un VPN WireGuard « custom » (fichier .conf) ; vidées pour un fournisseur connu."""
    if fournisseur != "custom":
        return {k: "" for k in CUSTOM}
    import ipaddress

    adresses = str(options.get("adresses") or "").replace(" ", "")
    cle_pub = str(options.get("cle_publique") or "").strip()
    endpoint = str(options.get("endpoint") or "").strip()
    if not (adresses and cle_pub and endpoint):
        raise ValueError("VPN custom : adresse, clé publique du serveur et point d'accès (IP:port) sont nécessaires")
    hote, _, port = endpoint.rpartition(":")
    hote = hote.strip("[]")
    try:
        ipaddress.ip_address(hote)
    except ValueError:
        raise ValueError("VPN custom : le point d'accès doit être une adresse IP (Gluetun n'accepte pas un nom)") from None
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("VPN custom : port du point d'accès invalide")
    try:
        for a in adresses.split(","):
            ipaddress.ip_interface(a)
    except ValueError:
        raise ValueError("VPN custom : adresses attendues sous la forme 10.2.0.2/32 (séparées par des virgules)") from None
    cle_wireguard(cle_pub, "clé publique du serveur")
    if options.get("cle_partagee"):
        cle_wireguard(str(options["cle_partagee"]).strip(), "clé partagée")
    return {"WIREGUARD_ADDRESSES": adresses, "WIREGUARD_PUBLIC_KEY": cle_pub,
            "WIREGUARD_PRESHARED_KEY": str(options.get("cle_partagee") or "").strip(), "VPN_ENDPOINT_IP": hote,
            "VPN_ENDPOINT_PORT": port, "SERVER_COUNTRIES": ""}


class Pilote:
    """Pilotage de docker compose depuis le conteneur (ou mode guidé si ce n'est pas possible)."""

    def __init__(self, environ: Optional[dict] = None, run: Optional[Callable] = None):
        self.environ = environ if environ is not None else dict(os.environ)
        self.run = run or subprocess.run
        self.projet = self.environ.get("PIPISTRELLE_PROJET", "").strip()

    # ------------------------------------------------------------------ disponibilité
    def actif(self) -> tuple:
        """(True, "") si le pilotage est possible, sinon (False, raison en français)."""
        if self.environ.get("PIPISTRELLE_PILOTAGE", "").strip() not in ("1", "oui", "true"):
            return False, "pilotage non autorisé sur ce serveur (mode guidé)"
        if not self.projet or not os.path.exists(os.path.join(self.projet, "docker-compose.yml")):
            return False, f"dossier du projet introuvable dans le conteneur ({self.projet or 'PIPISTRELLE_PROJET vide'})"
        if not os.path.exists(SOCKET) and self.run is subprocess.run:
            return False, f"{SOCKET} absent : le démon Docker n'est pas monté dans le conteneur"
        if self.run is subprocess.run and not shutil.which("docker"):
            return False, "commande docker absente de l'image"
        return True, ""

    @property
    def env_path(self) -> str:
        return os.path.join(self.projet, ".env")

    def _compose(self, *args: str, timeout: int = 900) -> tuple:
        """docker compose dans le dossier du projet, avec un environnement minimal (le .env du projet fait foi)."""
        env = {"PATH": self.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp"}
        if self.environ.get("DOCKER_HOST"):
            env["DOCKER_HOST"] = self.environ["DOCKER_HOST"]
        cmd = ["docker", "compose", "--project-directory", self.projet, *args]
        p = self.run(cmd, capture_output=True, text=True, env=env, timeout=timeout, cwd=self.projet)
        sortie = ((p.stdout or "") + (p.stderr or "")).strip()
        return p.returncode, sortie

    # ------------------------------------------------------------------ état
    def etat(self) -> dict:
        ok, raison = self.actif()
        out = {"pilotage": ok, "raison": raison, "conteneurs": {}, "env": {}}
        if not ok:
            return out
        env = lire_env(self.env_path)
        out["env"] = {"COMPOSE_PROFILES": ",".join(profils(env)), "VPN_SERVICE_PROVIDER": env.get("VPN_SERVICE_PROVIDER", ""),
                      "VPN_TYPE": env.get("VPN_TYPE", ""), "SERVER_COUNTRIES": env.get("SERVER_COUNTRIES", ""),
                      "cle_wireguard": bool(env.get("WIREGUARD_PRIVATE_KEY")),
                      "cle_controle": bool(env.get("PIPISTRELLE_GLUETUN_API_KEY"))}
        code, sortie = self._compose("--profile", "vpn", "--profile", "cloudflare", "ps", "--all", "--format", "json",
                                     timeout=30)
        if code == 0:
            for line in sortie.splitlines():
                line = line.strip()
                if not line.startswith(("{", "[")):
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                for c in data if isinstance(data, list) else [data]:
                    out["conteneurs"][c.get("Service", "")] = {"etat": c.get("State", ""), "statut": c.get("Status", "")}
        return out

    # ------------------------------------------------------------------ actions
    def installer(self, cle: str, options: Optional[dict] = None) -> dict:
        """Ajoute le profil au .env (et les réglages du VPN), puis crée et démarre le conteneur du service."""
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        spec = SERVICES[cle]
        options = options or {}
        env = lire_env(self.env_path)
        p = profils(env)
        maj = {}
        if spec["profil"] not in p:
            maj["COMPOSE_PROFILES"] = ",".join(p + [spec["profil"]])
        if cle == "vpn":
            if options.get("fournisseur"):   # formulaire du VPN envoyé ; sans lui (Réglages), le .env reste tel quel
                maj.update(reglages_vpn_custom(options, str(options["fournisseur"]).lower()))
            fournisseur = str(options.get("fournisseur") or env.get("VPN_SERVICE_PROVIDER") or "protonvpn").lower()
            type_vpn = str(options.get("type") or env.get("VPN_TYPE") or "wireguard").lower()
            if fournisseur not in FOURNISSEURS or type_vpn not in TYPES_VPN:
                raise ValueError("Fournisseur ou type de VPN inconnu")
            maj.update(VPN_SERVICE_PROVIDER=fournisseur, VPN_TYPE=type_vpn)
            if options.get("pays") and fournisseur != "custom":
                pays = str(options["pays"]).strip()
                if not _PAYS_VPN.match(pays):
                    raise ValueError("VPN : pays attendus en lettres, séparés par des virgules (France, Netherlands)")
                maj["SERVER_COUNTRIES"] = pays
            if options.get("cle_privee"):
                maj["WIREGUARD_PRIVATE_KEY"] = cle_wireguard(str(options["cle_privee"]).strip())
            if type_vpn == "wireguard" and not (maj.get("WIREGUARD_PRIVATE_KEY") or env.get("WIREGUARD_PRIVATE_KEY")):
                raise ValueError("Clé privée WireGuard manquante")
            if not env.get("PIPISTRELLE_GLUETUN_API_KEY"):
                import secrets
                maj["PIPISTRELLE_GLUETUN_API_KEY"] = secrets.token_urlsafe(18).replace("-", "a").replace("_", "b")
        if maj:
            regler_env(self.env_path, maj)
        code, sortie = self._compose("--profile", spec["profil"], "up", "-d", "--force-recreate", spec["service"])
        if code != 0:
            raise RuntimeError(f"docker compose a échoué : {sortie[-400:]}")
        return {"ok": True, "sortie": sortie[-600:], "cle_controle": maj.get("PIPISTRELLE_GLUETUN_API_KEY")}

    def _profil(self, cle: str, present: bool) -> None:
        """Ajoute ou retire le profil du service dans COMPOSE_PROFILES (une mise à jour suit ce choix)."""
        spec = SERVICES[cle]
        p = profils(lire_env(self.env_path))
        if present and spec["profil"] not in p:
            regler_env(self.env_path, {"COMPOSE_PROFILES": ",".join(p + [spec["profil"]])})
        elif not present and spec["profil"] in p:
            regler_env(self.env_path, {"COMPOSE_PROFILES": ",".join(x for x in p if x != spec["profil"])})

    def _action(self, cle: str, *args: str, timeout: int = 900) -> str:
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        code, sortie = self._compose("--profile", SERVICES[cle]["profil"], *args, timeout=timeout)
        if code != 0:
            raise RuntimeError(f"docker compose a échoué : {sortie[-400:]}")
        return sortie

    def demarrer(self, cle: str) -> dict:
        """Démarre le conteneur (le crée s'il n'existe plus) avec la configuration en place."""
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        self._profil(cle, True)
        return {"ok": True, "sortie": self._action(cle, "up", "-d", SERVICES[cle]["service"])[-600:]}

    def arreter(self, cle: str) -> dict:
        """Arrête le conteneur sans le retirer ; une mise à jour ne le relancera pas (profil retiré du .env)."""
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        self._profil(cle, False)
        return {"ok": True, "sortie": self._action(cle, "stop", SERVICES[cle]["service"], timeout=120)[-600:]}

    def taille_mo(self, cle: str) -> Optional[float]:
        """Place prise sur le disque par le conteneur du service (sa couche modifiable), en Mo ; None si inconnue."""
        ok, _ = self.actif()
        if not ok:
            return None
        env = {"PATH": self.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp"}
        if self.environ.get("DOCKER_HOST"):
            env["DOCKER_HOST"] = self.environ["DOCKER_HOST"]
        nom = SERVICES[cle]["service"]
        try:
            p = self.run(["docker", "ps", "-s", "--filter", f"name=^{nom}$", "--format", "{{.Size}}"],
                         capture_output=True, text=True, env=env, timeout=60, cwd=self.projet)
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.match(r"\s*([\d.]+)\s*([kMGT]?B)", (p.stdout or "").strip()) if p.returncode == 0 else None
        if not m:
            return None
        return float(m.group(1)) * {"B": 1 / 1048576, "kB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1048576}[m.group(2)]

    def recreer(self, cle: str) -> dict:
        """Conteneur neuf, même configuration : sa couche modifiable (fichiers temporaires) est rendue au disque."""
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        sortie = self._action(cle, "up", "-d", "--force-recreate", "--no-deps", SERVICES[cle]["service"], timeout=300)
        return {"ok": True, "sortie": sortie[-600:]}

    def desinstaller(self, cle: str) -> dict:
        """Retire le conteneur et son image (place libérée) ; la configuration du .env est gardée."""
        ok, raison = self.actif()
        if not ok:
            raise PermissionError(raison)
        self._profil(cle, False)
        sortie = self._action(cle, "rm", "--stop", "--force", SERVICES[cle]["service"], timeout=120)
        env = {"PATH": self.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp"}
        p = self.run(["docker", "image", "rm", SERVICES[cle]["image"]], capture_output=True, text=True, env=env,
                     timeout=120, cwd=self.projet)
        image = "image supprimée" if p.returncode == 0 else "image gardée (encore utilisée ou absente)"
        return {"ok": True, "sortie": (sortie + "\n" + image)[-600:]}
