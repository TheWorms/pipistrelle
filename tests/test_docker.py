"""Étape 6 : fichiers Docker cohérents (vérification statique : pas de démon Docker dans les essais)."""
import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def lire(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_compose_services_profiles_and_limits():
    c = yaml.safe_load(lire("docker-compose.yml"))
    s = c["services"]
    assert set(s) == {"pipistrelle", "gluetun", "flaresolverr"}
    p = s["pipistrelle"]
    assert "profiles" not in p and p["ports"] == ["8080:8080"] and "./data:/app/data" in p["volumes"]
    assert p["environment"]["PIPISTRELLE_VPN_PROXY"] == "http://gluetun:8888"
    assert p["environment"]["PIPISTRELLE_FLARESOLVERR_URL"] == "http://flaresolverr:8191/v1"
    assert "depends_on" not in p                                 # démarre sans les profils optionnels
    g = s["gluetun"]
    assert g["profiles"] == ["vpn"] and g["cap_add"] == ["NET_ADMIN"] and g["devices"] == ["/dev/net/tun:/dev/net/tun"]
    assert g["environment"]["HTTPPROXY"] == "on" and g["environment"]["VPN_TYPE"] == "${VPN_TYPE:-wireguard}"
    assert s["flaresolverr"]["profiles"] == ["cloudflare"]
    for name, svc in s.items():
        assert svc.get("mem_limit"), name
    assert "WIREGUARD_PRIVATE_KEY" not in p["environment"]       # la clé VPN ne va qu'à Gluetun


def test_env_example_documents_every_variable_and_holds_no_secret():
    compose, env = lire("docker-compose.yml"), lire(".env.example")
    used = set(re.findall(r"\$\{([A-Z_]+)", compose))
    defined = {l.split("=", 1)[0] for l in env.splitlines() if l and not l.startswith("#")}
    avec_defaut = set(re.findall(r"\$\{([A-Z_]+):-", compose))       # ex. PIPISTRELLE_IMAGE : documentée en commentaire
    commentees = set(re.findall(r"^# ([A-Z_]+)=", env, re.M))
    assert used - avec_defaut <= defined, used - avec_defaut - defined
    assert avec_defaut <= defined | commentees, avec_defaut - defined - commentees
    lines = env.splitlines()
    for i, l in enumerate(lines):                                 # chaque variable a son commentaire au-dessus
        if l and not l.startswith("#"):
            assert lines[i - 1].startswith("#"), l
    assert "factice" in env and "change-moi" in env


def test_dockerfile_multistage_nonroot_healthcheck():
    d = lire("Dockerfile")
    assert d.count("FROM python:3.12-slim") == 2 and "AS dependances" in d
    assert "USER pipistrelle" in d and "HEALTHCHECK" in d and "/health" in d
    assert "PIPISTRELLE_DATA=/app/data" in d and 'VOLUME ["/app/data"]' in d and "EXPOSE 8080" in d


def test_secrets_and_data_are_ignored():
    gi = lire(".gitignore").splitlines()
    for item in (".env", "data/", "*.db", "sources.toml"):
        assert item in gi
    di = lire(".dockerignore").splitlines()
    assert ".env" in di and "data" in di
