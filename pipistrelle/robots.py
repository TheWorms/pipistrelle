"""Lecture de robots.txt selon la RFC 9309 (jokers * et ancre $, la règle la plus longue l'emporte)."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

AGENT = "pipistrelle"
MAX_OCTETS = 500 * 1024      # RFC 9309 : un robot peut s'arrêter à 500 Kio
MAX_REGLES = 2000            # par fichier
MAX_MOTIF = 512              # caractères par règle


class Motif:
    """Motif de robots.txt (« * » = suite quelconque, « $ » final = fin de l'adresse), apparié sans expression
    régulière : chaque morceau entre deux « * » est cherché à la suite du précédent, en temps linéaire. Avant la
    1.11.0, « /************! » se traduisait en « .*.*.*… » et gelait tout le programme (retour arrière)."""

    def __init__(self, pattern: str):
        self.ancre = pattern.endswith("$")
        corps = pattern[:-1] if self.ancre else pattern
        self.morceaux = corps.split("*")          # « a**b » donne un morceau vide : sans effet

    def match(self, path: str) -> bool:
        premier, reste = self.morceaux[0], self.morceaux[1:]
        if not path.startswith(premier):
            return False
        pos = len(premier)
        if not reste:
            return pos == len(path) if self.ancre else True
        for i, m in enumerate(reste):
            dernier = i == len(reste) - 1
            if dernier and self.ancre:
                return path.endswith(m) and len(path) - len(m) >= pos
            j = path.find(m, pos)
            if j < 0:
                return False
            pos = j + len(m)
        return True


class Robots:
    """Règles d'un robots.txt. Les groupes « pipistrelle » priment, sinon le groupe « * »."""

    def __init__(self, text: str = "", allow_all: bool = False, disallow_all: bool = False):
        self.allow_all, self.disallow_all = allow_all, disallow_all
        self.groups: list = []          # [(agents, [(allow, motif écrit, Motif)], crawl_delay)]
        self._n = 0
        self._parse((text or "")[:MAX_OCTETS])

    def _parse(self, text: str) -> None:
        agents: list = []
        rules: list = []
        delay: Optional[float] = None
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if not last_was_agent and agents:
                    self.groups.append((agents, rules, delay))
                    agents, rules, delay = [], [], None
                agents.append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if not agents:
                continue
            if key in ("allow", "disallow") and value and len(value) <= MAX_MOTIF and self._n < MAX_REGLES:
                self._n += 1
                rules.append((key == "allow", value, Motif(value)))
            elif key == "crawl-delay":
                try:
                    delay = float(value)
                except ValueError:
                    pass
        if agents:
            self.groups.append((agents, rules, delay))

    def _rules(self, agent: str) -> tuple:
        mine = [g for g in self.groups if any(a != "*" and a in agent.lower() for a in g[0])]
        chosen = mine or [g for g in self.groups if "*" in g[0]]
        rules = [r for g in chosen for r in g[1]]
        delays = [g[2] for g in chosen if g[2] is not None]
        return rules, (max(delays) if delays else None)

    def allowed(self, url: str, agent: str = AGENT) -> bool:
        if self.allow_all:
            return True
        if self.disallow_all:
            return False
        u = urlsplit(url)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        best = None
        for allow, pattern, rx in self._rules(agent)[0]:
            if rx.match(path):
                key = (len(pattern), allow)          # plus long d'abord ; à égalité, allow l'emporte
                if best is None or key > best[0]:
                    best = (key, allow)
        return True if best is None else best[1]

    def crawl_delay(self, agent: str = AGENT) -> Optional[float]:
        return self._rules(agent)[1]


def robots_url(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}/robots.txt"


def from_response(status: int, text: str) -> tuple:
    """(Robots, explication) selon la réponse obtenue pour robots.txt."""
    if status == 200:
        return Robots(text), "lu"
    if 400 <= status < 500 and status != 429:
        return Robots(allow_all=True), f"absent (HTTP {status}) : tout est autorisé"
    if status >= 500:
        return Robots(disallow_all=True), f"en erreur (HTTP {status}) : lecture suspendue par prudence"
    return Robots(allow_all=True), f"illisible (HTTP {status}) : tout est autorisé"
