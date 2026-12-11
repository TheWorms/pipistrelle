"""Le dépôt public : README en deux langues, image Docker construite par GitHub, choix de l'image dans .env."""
import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def lire(chemin):
    return open(os.path.join(ROOT, chemin), encoding="utf-8").read()


def test_readme_in_french_and_english_with_the_same_structure():
    fr, en = lire("README.md"), lire("README.en.md")
    assert '<b>Français</b> · <a href="README.en.md">English</a>' in fr
    assert '<a href="README.md">Français</a> · <b>English</b>' in en
    titres = lambda t: [len(m) for m in re.findall(r"^(#+) ", t, re.M)]
    assert titres(fr) == titres(en)                                    # mêmes sections, au même niveau
    assert fr.count("```") == en.count("```")
    liens = lambda t: sorted(re.findall(r"\]\((https?://[^)]+|pipistrelle/[^)]+)\)", t))
    assert liens(fr) == liens(en)
    version = re.search(r'__version__ = "([0-9.]+)"', lire("pipistrelle/__init__.py"))[1]
    assert f":{version}`" in fr and f":{version}`" in en                  # l'exemple d'image vise la version du jour


def test_github_builds_the_image_for_pc_and_raspberry_pi_on_each_version_tag():
    w = yaml.safe_load(lire(".github/workflows/docker.yml"))
    declencheur = w.get("on", w.get(True))                                 # « on » se lit True en YAML 1.1
    assert declencheur == {"push": {"tags": ["v*"]}}
    job = w["jobs"]["publier"]
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    etapes = {e.get("id") or e["name"]: e for e in job["steps"]}
    assert etapes["nom"]["run"] == 'echo "image=ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/pipistrelle" >> "$GITHUB_OUTPUT"'
    construire = etapes["Construire et publier"]["with"]
    assert construire["platforms"] == "linux/amd64,linux/arm64" and construire["push"] is True
    texte = lire(".github/workflows/docker.yml")
    assert re.findall(r"secrets\.(\w+)", texte) == ["GITHUB_TOKEN"]          # aucun autre secret à régler
    assert all(re.search(r"@v\d+$", e["uses"]) for e in job["steps"] if "uses" in e)


def test_image_choice_in_env_keeps_the_local_build_by_default():
    compose = yaml.safe_load(lire("docker-compose.yml"))["services"]["pipistrelle"]
    assert compose["build"] == "." and compose["image"] == "${PIPISTRELLE_IMAGE:-pipistrelle:local}"
    exemple = lire(".env.example")
    assert "# PIPISTRELLE_IMAGE=ghcr.io/theworms/pipistrelle:latest" in exemple
    assert not re.search(r"^PIPISTRELLE_IMAGE=", exemple, re.M)            # commentée : rien ne change sans le vouloir


def test_screenshots_in_both_readmes_exist_and_are_all_used():
    fichiers = sorted(f for f in os.listdir(os.path.join(ROOT, "captures")) if f.endswith(".png"))
    for nom in ("README.md", "README.en.md"):
        cites = sorted(set(re.findall(r'src="captures/([\w-]+\.png)"', lire(nom))))
        assert cites == fichiers, nom
    for f in fichiers:                                                     # de vraies images PNG, pas trop lourdes
        brut = open(os.path.join(ROOT, "captures", f), "rb").read()
        assert brut[:8] == b"\x89PNG\r\n\x1a\n" and len(brut) < 600_000, f
