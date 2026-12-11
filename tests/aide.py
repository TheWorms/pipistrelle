"""Outils communs aux essais : réponses et transport réseau simulés (aucune requête vers Internet)."""
import json

import requests

from pipistrelle import settings
from pipistrelle.network import Reseau, Rythme

VPN = "http://gluetun:8888"


class R:
    def __init__(self, status=200, text="", headers=None, url=""):
        self.status_code, self.text, self.headers, self.url = status, text, headers or {}, url

    def json(self):
        return json.loads(self.text)


class Net:
    """Transport simulé : réponses par (accès, adresse) ; l'accès est déduit du proxy utilisé."""

    def __init__(self):
        self.routes, self.calls, self.down = {}, [], set()

    def add(self, acces, url, resp):
        self.routes[(acces, url)] = resp

    def site(self, url, resp, acces=("direct", "proxy", "vpn", "flare")):
        for a in acces:
            self.routes[(a, url)] = resp

    def __call__(self, method, url, *, session=None, proxies=None, headers=None, json_body=None, timeout=None):
        if method == "POST" and url.endswith("/v1") and json_body.get("cmd", "").startswith("sessions."):
            self.calls.append(("flare-session", json_body["cmd"], json_body))
            if "flare" in self.down:
                raise requests.ConnectionError("refusée")
            if json_body["cmd"] == "sessions.list":
                return R(200, json.dumps({"status": "ok", "sessions": getattr(self, "flare_sessions", [])}))
            return R(200, json.dumps({"status": "ok", "message": "The session has been removed."}))
        if method == "POST" and url.endswith("/v1"):
            self.calls.append(("flare", json_body["url"], json_body))
            if "flare" in self.down:
                raise requests.ConnectionError("refusée")
            r = self.routes.get(("flare", json_body["url"]))
            if r is None:
                r = R(404, "introuvable")
            return R(200, json.dumps({"status": "ok", "solution": {"status": r.status_code, "response": r.text,
                                                                     "headers": r.headers, "url": json_body["url"]}}))
        p = (proxies or {}).get("https")
        acces = "direct" if not p else "vpn" if p == VPN else "proxy:" + p.split("://")[-1].split("@")[-1]
        self.calls.append((acces, url, headers))
        if acces in self.down or (acces.startswith("proxy") and "proxy" in self.down):
            raise requests.exceptions.ProxyError("proxy arrêté")
        return self.routes.get((acces, url), R(404, "introuvable"))

    def requetes(self, host):
        return [c for c in self.calls if host in c[1]]


def sans_pause(db):
    settings.put(db, "reseau.pause_min", 0)
    settings.put(db, "reseau.pause_max", 0)


def reseau(db, net):
    return Reseau(db, transport=net, rythme=Rythme(sleep=lambda s: None), env={})
