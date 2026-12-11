"""Services optionnels depuis l'interface (pilotage de docker compose ou mode guidé), identité copiée du navigateur,
pleine page, fichiers Docker du pilotage. Aucun vrai Docker : un faux exécutant note les commandes."""
import json
import os
import stat
import subprocess

import pytest
import yaml

from aide import Net, reseau, sans_pause
from pipistrelle import auth, settings
from pipistrelle.config import load_config
from pipistrelle.db import DB
from pipistrelle.network import entetes, profil_de
from pipistrelle.services import Pilote, lire_env, regler_env, valeur_env
from pipistrelle.web import create_app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FauxDocker:
    def __init__(self, ps=None, code=0):
        self.appels, self.ps, self.code = [], ps or [], code

    def __call__(self, cmd, capture_output=True, text=True, env=None, timeout=None, cwd=None):
        self.appels.append((cmd, env, cwd))
        out = "\n".join(json.dumps(c) for c in self.ps) if "ps" in cmd else "Container gluetun  Started"
        return subprocess.CompletedProcess(cmd, self.code, out, "")


@pytest.fixture
def projet(tmp_path):
    d = tmp_path / "opt-pipistrelle"
    d.mkdir()
    (d / "docker-compose.yml").write_text(open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8").read())
    env = d / ".env"
    env.write_text("# commentaire\nPIPISTRELLE_ADMIN_USER=admin\nCOMPOSE_PROFILES=''\nWIREGUARD_PRIVATE_KEY=''\n")
    env.chmod(0o600)
    return d


def pilote(projet, docker, **extra):
    return Pilote(environ={"PIPISTRELLE_PILOTAGE": "1", "PIPISTRELLE_PROJET": str(projet), "PATH": "/usr/bin",
                           "PIPISTRELLE_ADMIN_PASSWORD": "ne-doit-pas-passer", **extra}, run=docker)


def test_env_file_editing_keeps_rest_and_mode(projet):
    env = projet / ".env"
    regler_env(str(env), {"COMPOSE_PROFILES": "vpn,cloudflare", "SERVER_COUNTRIES": "France, Belgium",
                          "NOUVELLE": "a+b/c="})
    texte = env.read_text()
    assert texte.startswith("# commentaire\nPIPISTRELLE_ADMIN_USER=admin\n")
    assert "COMPOSE_PROFILES=vpn,cloudflare\n" in texte and "SERVER_COUNTRIES='France, Belgium'\n" in texte
    assert texte.endswith("NOUVELLE=a+b/c=\n") and stat.S_IMODE(os.stat(env).st_mode) == 0o600
    assert lire_env(str(env))["SERVER_COUNTRIES"] == "France, Belgium" and lire_env(str(env))["WIREGUARD_PRIVATE_KEY"] == ""
    with pytest.raises(ValueError):
        valeur_env("l'apostrophe")


def test_guided_mode_reasons(projet):
    ok, raison = Pilote(environ={}).actif()
    assert ok is False and "mode guidé" in raison
    p = Pilote(environ={"PIPISTRELLE_PILOTAGE": "1", "PIPISTRELLE_PROJET": "/nulle/part"})
    assert "dossier du projet introuvable" in p.actif()[1]
    with pytest.raises(PermissionError):
        Pilote(environ={}).installer("flare")
    assert Pilote(environ={}).etat()["pilotage"] is False


def test_install_and_stop_services_through_compose(projet):
    docker = FauxDocker()
    p = pilote(projet, docker)
    assert p.actif() == (True, "")
    p.installer("flare")
    cmd, env, cwd = docker.appels[-1]
    assert cmd == ["docker", "compose", "--project-directory", str(projet), "--profile", "cloudflare", "up", "-d",
                   "--force-recreate", "flaresolverr"]
    assert "PIPISTRELLE_ADMIN_PASSWORD" not in env and cwd == str(projet)           # environnement minimal
    assert lire_env(str(projet / ".env"))["COMPOSE_PROFILES"] == "cloudflare"
    with pytest.raises(ValueError):                                                # clé WireGuard manquante
        p.installer("vpn", {"fournisseur": "protonvpn", "type": "wireguard"})
    res = p.installer("vpn", {"fournisseur": "mullvad", "type": "wireguard", "cle_privee": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "pays": "Sweden"})
    env = lire_env(str(projet / ".env"))
    assert env["COMPOSE_PROFILES"] == "cloudflare,vpn" and env["VPN_SERVICE_PROVIDER"] == "mullvad"
    assert env["WIREGUARD_PRIVATE_KEY"] == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=" and env["SERVER_COUNTRIES"] == "Sweden"
    assert len(env["PIPISTRELLE_GLUETUN_API_KEY"]) >= 20 and res["cle_controle"] == env["PIPISTRELLE_GLUETUN_API_KEY"]
    assert docker.appels[-1][0][-5:] == ["vpn", "up", "-d", "--force-recreate", "gluetun"]
    with pytest.raises(ValueError):
        p.installer("vpn", {"fournisseur": "inconnu"})
    p.arreter("flare")                                              # arrêté, pas retiré ; plus relancé par une MAJ
    assert docker.appels[-1][0][-2:] == ["stop", "flaresolverr"]
    assert lire_env(str(projet / ".env"))["COMPOSE_PROFILES"] == "vpn"
    p.demarrer("flare")
    assert docker.appels[-1][0][-3:] == ["up", "-d", "flaresolverr"]
    assert lire_env(str(projet / ".env"))["COMPOSE_PROFILES"] == "vpn,cloudflare"
    p.desinstaller("flare")                                         # conteneur et image retirés, profil enlevé
    assert docker.appels[-2][0][-4:] == ["rm", "--stop", "--force", "flaresolverr"]
    assert docker.appels[-1][0] == ["docker", "image", "rm", "ghcr.io/flaresolverr/flaresolverr:latest"]
    assert lire_env(str(projet / ".env"))["COMPOSE_PROFILES"] == "vpn"
    with pytest.raises(RuntimeError):
        pilote(projet, FauxDocker(code=1)).installer("flare")


def test_state_reads_containers_and_env(projet):
    docker = FauxDocker(ps=[{"Service": "gluetun", "State": "running", "Status": "Up 2 minutes (healthy)"}])
    regler_env(str(projet / ".env"), {"WIREGUARD_PRIVATE_KEY": "secret", "VPN_SERVICE_PROVIDER": "protonvpn"})
    st = pilote(projet, docker).etat()
    assert st["pilotage"] and st["conteneurs"]["gluetun"]["etat"] == "running"
    assert st["env"]["cle_wireguard"] is True and "secret" not in json.dumps(st)        # la clé ne sort pas


# --------------------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path, projet, monkeypatch):
    for v in ("PIPISTRELLE_PUBLIC_URL", "PIPISTRELLE_PROXY_FIX"):
        monkeypatch.delenv(v, raising=False)
    db = DB(str(tmp_path / "s.db"))
    sans_pause(db)
    auth.ensure_admin(db, "admin", "un-mot-de-passe-long")
    docker = FauxDocker()
    rs = reseau(db, Net())
    app = create_app(load_config(None), db, reseau=rs, pilote=pilote(projet, docker), data_dir=str(tmp_path / "d"))
    c = app.test_client()
    csrf = c.get("/api/session").get_json()["csrf"]
    csrf = c.post("/api/connexion", json={"utilisateur": "admin", "mot_de_passe": "un-mot-de-passe-long"},
                  headers={"X-CSRF-Token": csrf}).get_json()["csrf"]
    return c, {"X-CSRF-Token": csrf}, db, docker, rs


def attendre(c, tid):
    import time
    for _ in range(200):
        t = c.get(f"/api/admin/taches/{tid}").get_json()
        if t["statut"] != "en_cours":
            return t
        time.sleep(0.02)
    return t


def test_services_api(client, projet):
    c, h, db, docker, rs = client
    d = c.get("/api/admin/services").get_json()
    assert d["pilotage"] is True and set(d["services"]) == {"flare", "vpn"} and "protonvpn" in d["fournisseurs"]
    assert d["services"]["flare"]["joignable"] is False
    r = c.post("/api/admin/services/vpn/installer", json={"fournisseur": "protonvpn", "type": "wireguard",
                                                          "cle_privee": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "pays": "France"}, headers=h)
    t = attendre(c, r.get_json()["tache"])
    assert t["statut"] == "fini", t
    assert rs.env["PIPISTRELLE_GLUETUN_API_KEY"] == lire_env(str(projet / ".env"))["PIPISTRELLE_GLUETUN_API_KEY"]
    assert "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=" not in json.dumps(t) and "VPN (Gluetun) installé et démarré" in db.one(
        "SELECT detail FROM journal ORDER BY id DESC")["detail"]
    assert c.post("/api/admin/services/vpn/installer", json={"fournisseur": "pirate"}, headers=h).status_code == 400
    assert c.post("/api/admin/services/autre/installer", json={}, headers=h).status_code == 404
    assert c.post("/api/admin/services/flare/installer", json={}).status_code == 403             # sans jeton CSRF


def test_services_api_in_guided_mode(tmp_path, monkeypatch):
    db = DB(str(tmp_path / "g.db"))
    auth.ensure_admin(db, "admin", "un-mot-de-passe-long")
    app = create_app(load_config(None), db, pilote=Pilote(environ={}), data_dir=str(tmp_path / "d"))
    c = app.test_client()
    csrf = c.get("/api/session").get_json()["csrf"]
    csrf = c.post("/api/connexion", json={"utilisateur": "admin", "mot_de_passe": "un-mot-de-passe-long"},
                  headers={"X-CSRF-Token": csrf}).get_json()["csrf"]
    d = c.get("/api/admin/services").get_json()
    assert d["pilotage"] is False and "mode guidé" in d["raison"]
    r = c.post("/api/admin/services/flare/installer", json={}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 403 and "mode guidé" in r.get_json()["erreur"]


def test_copy_browser_identity_and_full_width(client):
    c, h, db, docker, rs = client
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 "
          "Safari/537.36 Edg/144.0.0.0")
    r = c.post("/api/admin/reseau/navigateur", json={}, headers={**h, "User-Agent": ua,
                                                                 "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"})
    assert r.get_json() == {"ua": ua, "langue": "fr-FR,fr;q=0.9,en;q=0.8", "famille": "edge", "plateforme": "Windows"}
    assert settings.get(db, "reseau.ua") == "perso" and settings.get(db, "reseau.ua_perso") == ua
    hd = entetes(rs.profil("s1"), settings.get(db, "reseau.langue"))
    assert hd["User-Agent"] == ua and '"Microsoft Edge";v="144"' in hd["sec-ch-ua"] and hd["sec-ch-ua-platform"] == '"Windows"'
    assert c.get("/api/etat").get_json()["pleine_largeur"] is False
    c.patch("/api/admin/reglages", json={"affichage.pleine_largeur": True}, headers=h)
    assert c.get("/api/etat").get_json()["pleine_largeur"] is True


def test_profile_from_user_agent():
    assert profil_de("Mozilla/5.0 (X11; Linux x86_64; rv:147.0) Gecko/20100101 Firefox/147.0")["famille"] == "firefox"
    p = profil_de("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                  "Version/26.2 Safari/605.1.15")
    assert p["famille"] == "safari" and p["plateforme"] == '"macOS"' and "sec-ch-ua" not in entetes(p, "fr")
    assert profil_de("curl/8")["famille"] == "autre"


def test_pilotage_compose_file_and_dockerfile():
    c = yaml.safe_load(open(os.path.join(ROOT, "docker-compose.pilotage.yml"), encoding="utf-8"))
    p = c["services"]["pipistrelle"]
    assert "/var/run/docker.sock:/var/run/docker.sock" in p["volumes"] and p["environment"]["PIPISTRELLE_PILOTAGE"] == "1"
    assert p["group_add"] and "${PIPISTRELLE_PROJET}:${PIPISTRELLE_PROJET}" in p["volumes"]
    d = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    assert "COPY --from=docker:29-cli /usr/local/bin/docker" in d and "cli-plugins/docker-compose" in d
    e = open(os.path.join(ROOT, ".env.example"), encoding="utf-8").read()
    assert "# COMPOSE_FILE=docker-compose.yml:docker-compose.pilotage.yml" in e


def test_pilotage_helper_script(tmp_path):
    """scripts/pilotage.sh, pour installer sans script de déploiement."""
    import shutil
    projet = tmp_path / "pipistrelle"
    (projet / "scripts").mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "scripts", "pilotage.sh"), projet / "scripts" / "pilotage.sh")
    for f in ("docker-compose.yml", "docker-compose.pilotage.yml"):
        shutil.copy(os.path.join(ROOT, f), projet / f)
    (projet / ".env").write_text("PIPISTRELLE_ADMIN_USER=moi\nCOMPOSE_PROFILES=''\n")
    (projet / ".env").chmod(0o600)
    faux = tmp_path / "bin"
    faux.mkdir()
    (faux / "docker").write_text('#!/usr/bin/env bash\necho "docker $*" >> "$JOURNAL"\n')
    (faux / "docker").chmod(0o755)
    socket = tmp_path / "docker.sock"
    socket.write_text("")
    env = {**os.environ, "PATH": f"{faux}:{os.environ['PATH']}", "JOURNAL": str(tmp_path / "journal"),
           "PIPISTRELLE_DOCKER_SOCKET": str(socket)}
    script = str(projet / "scripts" / "pilotage.sh")
    r = subprocess.run(["bash", script, "activer"], input="n\n", capture_output=True, text=True, env=env)
    assert "Rien n'a été modifié" in r.stdout and "COMPOSE_FILE" not in (projet / ".env").read_text()
    r = subprocess.run(["bash", script, "activer"], input="o\n", capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    e = lire_env(str(projet / ".env"))
    assert e["COMPOSE_FILE"] == "docker-compose.yml:docker-compose.pilotage.yml" and e["PIPISTRELLE_PROJET"] == str(projet)
    assert e["DOCKER_GID"] == str(os.stat(socket).st_gid) and e["PIPISTRELLE_ADMIN_USER"] == "moi"
    assert stat.S_IMODE(os.stat(projet / ".env").st_mode) == 0o600                     # droits conservés
    assert open(tmp_path / "journal").read().splitlines()[:2] == ["docker compose down", "docker compose up -d"]
    r = subprocess.run(["bash", script, "etat"], capture_output=True, text=True, env=env)
    assert r.stdout.startswith("Pilotage autorisé")
    r = subprocess.run(["bash", script, "retirer"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "COMPOSE_FILE" not in lire_env(str(projet / ".env"))
    assert "mode guidé" in subprocess.run(["bash", script, "etat"], capture_output=True, text=True, env=env).stdout


def test_custom_wireguard_vpn(projet):
    docker = FauxDocker()
    p = pilote(projet, docker)
    with pytest.raises(ValueError, match="adresse IP"):
        p.installer("vpn", {"fournisseur": "custom", "cle_privee": "k", "adresses": "10.0.0.2/32",
                            "cle_publique": "pub", "endpoint": "vpn.exemple.fr:51820"})
    with pytest.raises(ValueError, match="nécessaires"):
        p.installer("vpn", {"fournisseur": "custom", "cle_privee": "k"})
    p.installer("vpn", {"fournisseur": "custom", "type": "wireguard", "cle_privee": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "pays": "France",
                        "adresses": "10.66.0.2/32, fd00::2/128", "cle_publique": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=", "cle_partagee": "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC=",
                        "endpoint": "203.0.113.10:51820"})
    e = lire_env(str(projet / ".env"))
    assert (e["VPN_SERVICE_PROVIDER"], e["WIREGUARD_ADDRESSES"], e["WIREGUARD_PUBLIC_KEY"]) == \
        ("custom", "10.66.0.2/32,fd00::2/128", "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=")
    assert (e["VPN_ENDPOINT_IP"], e["VPN_ENDPOINT_PORT"], e["SERVER_COUNTRIES"], e["WIREGUARD_PRESHARED_KEY"]) == \
        ("203.0.113.10", "51820", "", "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC=")
    p.installer("vpn", {})                     # « Installer » de Réglages : la configuration en place est gardée
    assert lire_env(str(projet / ".env"))["VPN_ENDPOINT_IP"] == "203.0.113.10"
    p.installer("vpn", {"fournisseur": "protonvpn", "pays": "France"})          # retour à un fournisseur connu
    e = lire_env(str(projet / ".env"))
    assert e["VPN_ENDPOINT_IP"] == "" and e["WIREGUARD_PUBLIC_KEY"] == "" and e["SERVER_COUNTRIES"] == "France"
    assert e["WIREGUARD_PRIVATE_KEY"] == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="                            # la clé déjà enregistrée reste
    c = yaml.safe_load(open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8"))["services"]["gluetun"]
    for v in ("WIREGUARD_ADDRESSES", "WIREGUARD_PUBLIC_KEY", "VPN_ENDPOINT_IP", "VPN_ENDPOINT_PORT"):
        assert c["environment"][v] == "${" + v + ":-}"
    assert c["environment"]["SERVER_COUNTRIES"] == "${SERVER_COUNTRIES:-}"


def test_exit_ip_in_top_bar_for_admin_only(client):
    c, h, db, docker, rs = client
    anonyme = c.application.test_client()
    assert anonyme.get("/api/etat").get_json()["sortie_ip"] is None
    assert c.get("/api/etat").get_json()["sortie_ip"] is None                    # pas encore relevée
    rs.transport.add("direct", "https://ipinfo.io/json", __import__("aide").R(200, json.dumps(
        {"ip": "198.51.100.7", "country_iso": "FR"})))
    out = c.post("/api/admin/reseau/ip", json={}, headers=h).get_json()
    assert out[0]["ip"] == "198.51.100.7"
    ip = c.get("/api/etat").get_json()["sortie_ip"]
    assert ip["ip"] == "198.51.100.7" and ip["pays"] == "FR" and ip["via"] == "direct" and ip["vpn"] is None
    assert anonyme.get("/api/etat").get_json()["sortie_ip"] is None             # jamais montrée sans connexion



def test_vpn_shield_green_only_when_vpn_answered(client):
    """Pastille de sortie : bouclier vert si le VPN a répondu au dernier relevé, rouge s'il n'a pas répondu."""
    c, h, db, docker, rs = client
    anonyme = c.application.test_client()
    releve = c.application.extensions["pipistrelle"]["releve_sortie"]
    assert c.get("/api/etat").get_json()["vpn_actif"] is None                    # sortie directe
    settings.put(db, "vpn.tout", True)
    assert c.get("/api/etat").get_json()["vpn_actif"] is None                    # pas encore relevée
    releve([{"echelon": "direct", "ok": True, "ip": "198.51.100.7", "pays": "FR"},
            {"echelon": "vpn", "ok": True, "ip": "203.0.113.9", "pays": "ch"}])
    e = c.get("/api/etat").get_json()
    assert e["vpn_actif"] is True and e["sortie_ip"]["via"] == "vpn" and e["sortie_ip"]["pays"] == "CH"
    assert anonyme.get("/api/etat").get_json()["vpn_actif"] is True             # sans l'IP pour un visiteur
    releve([{"echelon": "direct", "ok": True, "ip": "198.51.100.7", "pays": "FR"},
            {"echelon": "vpn", "ok": False, "erreur": "VPN injoignable (ConnectError)"}])
    e = c.get("/api/etat").get_json()
    assert e["vpn_actif"] is False and e["sortie_ip"]["via"] == "direct"
    releve([{"echelon": "direct", "ok": True, "ip": "198.51.100.7", "pays": "FR"}])   # VPN pas même tenté
    assert c.get("/api/etat").get_json()["vpn_actif"] is False
    settings.put(db, "vpn.tout", False)
    assert c.get("/api/etat").get_json()["vpn_actif"] is None

def test_flaresolverr_recreated_when_too_big(tmp_path, projet, monkeypatch):
    """11/12/2026 : conteneur FlareSolverr à 12,5 Go, disque du serveur plein. Avec le pilotage, il est recréé."""
    class Docker(FauxDocker):
        taille = "12.5GB (virtual 13.2GB)"

        def __call__(self, cmd, capture_output=True, text=True, env=None, timeout=None, cwd=None):
            self.appels.append((cmd, env, cwd))
            if cmd[:3] == ["docker", "ps", "-s"]:
                return subprocess.CompletedProcess(cmd, 0, self.taille + "\n", "")
            return subprocess.CompletedProcess(cmd, 0, "Container flaresolverr  Recreated", "")
    docker = Docker()
    p = pilote(projet, docker)
    assert p.taille_mo("flare") == pytest.approx(12.5 * 1024)
    docker.taille = "512kB (virtual 700MB)"
    assert p.taille_mo("flare") == pytest.approx(0.5)
    db = DB(str(tmp_path / "f.db"))
    sans_pause(db)
    settings.put(db, "flare.url", "http://flaresolverr:8191/v1")
    net = Net()
    rs = reseau(db, net)
    app = create_app(load_config(None), db, scanner=None, reseau=rs, data_dir=str(tmp_path / "data"), pilote=p)
    tache = app.extensions["flare_periodique"]
    tache()                                                       # 0,5 Mo : rien à faire
    assert not any("--force-recreate" in c for c, _, _ in docker.appels)
    assert any(c[0] == "flare-session" and c[1] == "sessions.list" for c in net.calls)   # ménage des sessions
    docker.taille = "2.4GB (virtual 3.1GB)"
    monkeypatch.setattr("pipistrelle.web.time.time", lambda: 10 ** 10)                  # une heure plus tard
    tache()
    recree = [c for c, _, _ in docker.appels if "--force-recreate" in c]
    assert recree and recree[0][-3:] == ["--force-recreate", "--no-deps", "flaresolverr"]
    assert "FlareSolverr recréé : 2.4 Go" in db.q("SELECT detail FROM journal ORDER BY id DESC")[0]["detail"]
    sans = pilote(projet, Docker(), PIPISTRELLE_PILOTAGE="0")                            # mode guidé : rien
    assert sans.taille_mo("flare") is None
