"""Alertes : canaux Apprise, règles, regroupement par revendeur, heures de silence.

Chaque canal se règle dans l'écran Alertes par quelques champs ; ce module en construit l'URL Apprise.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Callable, Optional
from urllib.parse import quote, urlsplit

log = logging.getLogger("pipistrelle.alertes")

# type -> nom, couleur, sigle, groupe, champs [(clé, libellé, exemple)], secrets (jamais renvoyés au navigateur)
REPRISES = (120, 300, 900, 1800, 3600)     # secondes avant chaque nouvel essai d'une alerte non envoyée

CHANNEL_TYPES: dict = {
    "telegram": {"nom": "Telegram", "couleur": "#2aa0da", "sigle": "TG", "groupe": "bots",
                 "champs": [("jeton", "Jeton du bot", "123456:ABC-exemple"),
                            ("discussion", "Discussion", "identifiant numérique ou @canal")],
                 "secrets": ("jeton",)},
    "discord": {"nom": "Discord", "couleur": "#5865f2", "sigle": "DC", "groupe": "bots",
                "champs": [("webhook", "Webhook", "https://discord.com/api/webhooks/…"),
                           ("salon", "Salon (pour mémoire)", "#bricolage")],
                "secrets": ("webhook",)},
    "matrix": {"nom": "Matrix", "couleur": "#0dbd8b", "sigle": "MX", "groupe": "bots",
               "champs": [("serveur", "Serveur", "https://matrix.org"), ("salon", "Salon", "!rpi:matrix.org"),
                          ("utilisateur", "Utilisateur", "pipistrelle"),
                          ("mot_de_passe", "Mot de passe ou jeton d'accès", "")],
               "secrets": ("mot_de_passe",)},
    "slack": {"nom": "Slack", "couleur": "#611f69", "sigle": "SL", "groupe": "bots",
              "champs": [("webhook", "Webhook", "https://hooks.slack.com/services/…")],
              "secrets": ("webhook",)},
    "mastodon": {"nom": "Mastodon", "couleur": "#6364ff", "sigle": "MA", "groupe": "bots",
                 "champs": [("instance", "Instance", "https://mastodon.social"), ("jeton", "Jeton", ""),
                            ("destinataire", "Message privé à (facultatif)", "@pseudo")],
                 "secrets": ("jeton",)},
    "bluesky": {"nom": "Bluesky", "couleur": "#1185fe", "sigle": "BS", "groupe": "bots",
                "champs": [("identifiant", "Identifiant", "pipistrelle.bsky.social"),
                           ("mot_de_passe", "Mot de passe d'app", "")],
                "secrets": ("mot_de_passe",)},
    "ntfy": {"nom": "ntfy", "couleur": "#317f6f", "sigle": "NT", "groupe": "push",
             "champs": [("sujet", "Sujet", "https://ntfy.sh/un-sujet-secret"),
                        ("priorite", "Priorité", "Haute"), ("jeton", "Jeton d'accès (facultatif)", "")],
             "secrets": ("jeton",)},
    "gotify": {"nom": "Gotify", "couleur": "#1f88c9", "sigle": "GO", "groupe": "push",
               "champs": [("serveur", "Serveur", "https://gotify.exemple.lan"), ("jeton", "Jeton", "")],
               "secrets": ("jeton",)},
    "pushover": {"nom": "Pushover", "couleur": "#249df1", "sigle": "PO", "groupe": "push",
                 "champs": [("utilisateur", "Clé utilisateur", ""), ("jeton", "Jeton d'app", "")],
                 "secrets": ("utilisateur", "jeton")},
    "courriel": {"nom": "Courriel", "couleur": "#5b626e", "sigle": "@", "groupe": "other",
                 "champs": [("serveur", "Serveur SMTP", "smtp.exemple.fr:587"), ("utilisateur", "Utilisateur", ""),
                            ("mot_de_passe", "Mot de passe", ""), ("expediteur", "Expéditeur", "pipistrelle@exemple.fr"),
                            ("destinataire", "Destinataire", "moi@exemple.fr")],
                 "secrets": ("mot_de_passe",)},
    "webhook": {"nom": "Webhook", "couleur": "#14161a", "sigle": "{}", "groupe": "other",
                "champs": [("url", "URL", "https://n8n.exemple.lan/webhook/rpi"), ("format", "Format", "JSON")],
                "secrets": ("url",)},
    "homeassistant": {"nom": "Home Assistant", "couleur": "#18bcf2", "sigle": "HA", "groupe": "other",
                      "champs": [("url", "URL", "http://homeassistant.lan:8123"), ("jeton", "Jeton", "")],
                      "secrets": ("jeton",)},
}

PRIORITES_NTFY = {"min": "min", "basse": "low", "normale": "default", "haute": "high", "urgente": "max",
                  "low": "low", "default": "default", "high": "high", "max": "max"}
FORMATS_WEBHOOK = {"json": "json", "formulaire": "form", "form": "form", "xml": "xml"}


def _need(champs: dict, *keys) -> list:
    vals = [str(champs.get(k) or "").strip() for k in keys]
    missing = [k for k, v in zip(keys, vals) if not v]
    if missing:
        raise ValueError("Champ manquant : " + ", ".join(missing))
    return vals


def _host_url(raw: str, label: str):
    u = urlsplit(raw if "://" in raw else "https://" + raw)
    if not u.hostname:
        raise ValueError(f"{label} : adresse illisible")
    return u


def apprise_url(kind: str, champs: dict, click: Optional[str] = None) -> str:
    """Construit l'URL Apprise d'un canal à partir des champs saisis. Lève ValueError si un champ manque."""
    q = lambda s: quote(str(s), safe="")  # noqa: E731
    if kind == "telegram":
        jeton, chat = _need(champs, "jeton", "discussion")
        return f"tgram://{jeton}/{q(chat)}"
    if kind == "discord":
        (hook,) = _need(champs, "webhook")
        parts = [p for p in urlsplit(hook).path.split("/") if p]
        if len(parts) < 4 or parts[-3] != "webhooks":
            raise ValueError("Webhook Discord attendu : https://discord.com/api/webhooks/<id>/<jeton>")
        return f"discord://{parts[-2]}/{parts[-1]}"
    if kind == "matrix":
        serveur, salon, secret = _need(champs, "serveur", "salon", "mot_de_passe")
        u = _host_url(serveur, "Serveur Matrix")
        scheme = "matrix" if u.scheme == "http" else "matrixs"
        host = u.hostname + (f":{u.port}" if u.port else "")
        user = str(champs.get("utilisateur") or "").strip()
        auth = f"{q(user)}:{q(secret)}" if user else q(secret)
        return f"{scheme}://{auth}@{host}/{q(salon)}"
    if kind == "slack":
        (hook,) = _need(champs, "webhook")
        parts = [p for p in urlsplit(hook).path.split("/") if p]
        if len(parts) < 4 or parts[0] != "services":
            raise ValueError("Webhook Slack attendu : https://hooks.slack.com/services/T…/B…/…")
        return "slack://" + "/".join(parts[1:4])
    if kind == "mastodon":
        instance, jeton = _need(champs, "instance", "jeton")
        u = _host_url(instance, "Instance Mastodon")
        scheme = "mastodon" if u.scheme == "http" else "mastodons"
        dest = str(champs.get("destinataire") or "").strip()
        return f"{scheme}://{q(jeton)}@{u.hostname}" + (f"/{q(dest if dest.startswith('@') else '@' + dest)}"
                                                         if dest else "")
    if kind == "bluesky":
        ident, mdp = _need(champs, "identifiant", "mot_de_passe")
        return f"bsky://{ident.lstrip('@')}@{q(mdp)}"
    if kind == "ntfy":
        (sujet,) = _need(champs, "sujet")
        u = _host_url(sujet, "Sujet ntfy")
        topic = u.path.strip("/")
        if not topic:
            raise ValueError("Sujet ntfy attendu : https://ntfy.sh/mon-sujet")
        scheme = "ntfy" if u.scheme == "http" else "ntfys"
        host = u.hostname + (f":{u.port}" if u.port else "")
        prio = PRIORITES_NTFY.get(str(champs.get("priorite") or "haute").strip().lower(), "high")
        args = [f"priority={prio}"]
        if champs.get("jeton"):
            args.append(f"token={q(champs['jeton'])}")
        if click:
            args.append(f"click={q(click)}")
        return f"{scheme}://{host}/{q(topic)}?" + "&".join(args)
    if kind == "gotify":
        serveur, jeton = _need(champs, "serveur", "jeton")
        u = _host_url(serveur, "Serveur Gotify")
        scheme = "gotify" if u.scheme == "http" else "gotifys"
        host = u.hostname + (f":{u.port}" if u.port else "") + u.path.rstrip("/")
        return f"{scheme}://{host}/{q(jeton)}"
    if kind == "pushover":
        user, jeton = _need(champs, "utilisateur", "jeton")
        return f"pover://{q(user)}@{q(jeton)}"
    if kind == "courriel":
        serveur, dest = _need(champs, "serveur", "destinataire")
        host, _, port = serveur.partition(":")
        port = port or "587"
        user = str(champs.get("utilisateur") or "").strip()
        mdp = str(champs.get("mot_de_passe") or "")
        exp = str(champs.get("expediteur") or user or dest).strip()
        auth = f"{q(user)}:{q(mdp)}@" if user else ""
        mode = "ssl" if port == "465" else "starttls"
        return (f"mailtos://{auth}{host}:{port}?smtp={q(host)}&mode={mode}&from={q(exp)}&to={q(dest)}"
                f"&name=Pipistrelle")
    if kind == "webhook":
        (url,) = _need(champs, "url")
        u = _host_url(url, "URL du webhook")
        fmt = FORMATS_WEBHOOK.get(str(champs.get("format") or "json").strip().lower(), "json")
        scheme = fmt + ("s" if u.scheme == "https" else "")
        rest = u.hostname + (f":{u.port}" if u.port else "") + (u.path or "/") + (f"?{u.query}" if u.query else "")
        return f"{scheme}://{rest}"
    if kind == "homeassistant":
        url, jeton = _need(champs, "url", "jeton")
        u = _host_url(url, "URL de Home Assistant")
        scheme = "hassio" if u.scheme == "http" else "hassios"
        return f"{scheme}://{u.hostname}:{u.port or (80 if scheme == 'hassio' else 443)}/{q(jeton)}"
    raise ValueError(f"Type de canal inconnu : {kind}")


def channel_from_legacy(notify: dict) -> list:
    """Canaux de l'ancienne section [notify] de config.toml : [(type, champs)]."""
    out = []
    if notify.get("ntfy_url"):
        out.append(("ntfy", {"sujet": str(notify["ntfy_url"]), "priorite": "Haute"}))
    if notify.get("telegram_token") and notify.get("telegram_chat_id"):
        out.append(("telegram", {"jeton": str(notify["telegram_token"]), "discussion": str(notify["telegram_chat_id"])}))
    hook = str(notify.get("webhook_url") or "")
    if hook:
        host = urlsplit(hook).hostname or ""
        if "discord" in host:
            out.append(("discord", {"webhook": hook}))
        elif "slack" in host:
            out.append(("slack", {"webhook": hook}))
        else:
            out.append(("webhook", {"url": hook, "format": "JSON"}))
    return out


def public_fields(kind: str, champs: dict) -> dict:
    """Champs d'un canal tels qu'envoyés au navigateur : les secrets sont remplacés par un indicateur."""
    spec = CHANNEL_TYPES[kind]
    out = {}
    for key, _label, _ex in spec["champs"]:
        v = champs.get(key, "")
        out[key] = {"defini": bool(v)} if key in spec["secrets"] else v
    return out


def merge_fields(kind: str, old: dict, new: dict) -> dict:
    """Un secret laissé vide dans le formulaire garde sa valeur enregistrée."""
    spec = CHANNEL_TYPES[kind]
    keys = {k for k, _l, _e in spec["champs"]}
    out = dict(old)
    for k, v in (new or {}).items():
        if k not in keys:
            continue
        v = "" if v is None else str(v).strip()
        if k in spec["secrets"] and v == "":
            continue
        out[k] = v
    return out


# ------------------------------------------------------------------------------ moteur
EVENEMENTS = {
    "retour_stock": "Retour en stock",
    "nouveau_en_stock": "Nouveau produit déjà en stock",
    "baisse_prix": "Baisse de prix de plus de 5 %",
    "echec_1h": "Revendeur en échec depuis 1 h",
    "acces_repare": "Accès réparé automatiquement",
}


def envoyer_apprise(kind: str, champs: dict, titre: str, corps: str, lien: Optional[str] = None) -> None:
    """Envoie un message sur un canal. Lève une exception en cas d'échec."""
    import apprise

    url = apprise_url(kind, champs, click=lien)
    ap = apprise.Apprise()
    if not ap.add(url):
        raise ValueError("Réglage du canal refusé par Apprise (champ mal saisi ?)")
    if not ap.notify(title=titre, body=corps):
        raise RuntimeError("Le service n'a pas accepté le message (voir le journal du conteneur)")


def _dans_silence(heure: int, debut: Optional[int], fin: Optional[int]) -> bool:
    if debut is None or fin is None or debut == fin:
        return False
    return debut <= heure < fin if debut < fin else (heure >= debut or heure < fin)


class Alertes:
    """Décide quoi envoyer (règles, silence, regroupement) et l'envoie sur les canaux actifs.

    S'utilise comme le Notifier historique : notify(fiche, évènement) pour le stock,
    revendeur(type, source, détail) pour les échecs et réparations, tick() pour vider la file regroupée.
    """

    def __init__(self, db, envoyer: Optional[Callable] = None, now: Callable = time.time,
                 heure: Optional[Callable] = None):
        self.db = db
        self.envoyer = envoyer or envoyer_apprise
        self.now = now
        self.heure = heure or (lambda: datetime.now().hour)

    # ------------------------------------------------------------ outils
    def _rates(self):
        from . import rates
        return rates.taux(self.db)

    def prix(self, price_text: Optional[str], default_cur: str = "") -> tuple:
        """(prix converti formaté, prix d'origine formaté ou « », montant converti)."""
        from . import rates, settings
        from .db import parse_price

        p = parse_price(price_text, default_cur)
        if not p:
            return (price_text or "", "", None)
        disp = settings.get(self.db, "affichage.devise")
        conv = rates.convertir(p[0], p[1], disp, self._rates())
        if conv is None:
            return (rates.formater(p[0], p[1]), "", None)
        orig = rates.formater(p[0], p[1]) if p[1] != disp and settings.get(self.db, "affichage.prix_origine") else ""
        return (rates.formater(conv, disp), orig, conv)

    def regles(self) -> list:
        out = []
        for r in self.db.q("SELECT * FROM regles WHERE active=1 ORDER BY id"):
            for k in ("modeles", "pays", "evenements", "silence_sauf"):
                r[k] = json.loads(r[k] or "[]")
            out.append(r)
        return out

    def canaux_actifs(self) -> list:
        return [dict(c, champs=json.loads(c["champs"])) for c in self.db.q("SELECT * FROM canaux WHERE actif=1")]

    # ------------------------------------------------------------ évènements de stock
    def type_evenement(self, event: dict) -> Optional[str]:
        from . import settings

        if event["type"] == "price_drop":
            return "baisse_prix"
        if event["type"] != "in_stock":
            return None
        if event.get("initial") and not settings.get(self.db, "alertes.premier_passage"):
            return None
        return "nouveau_en_stock" if event.get("nouveau") else "retour_stock"

    def message_stock(self, listing: dict, event: dict, kind: str) -> tuple:
        conv, orig, _ = self.prix(event.get("price") or listing.get("price"), listing.get("currency", ""))
        lieu = f"chez {listing['vendor']} ({listing['country']})"
        if kind == "baisse_prix":
            old, _o, _x = self.prix(event.get("old_price"))
            titre = f"🔻 {listing['description']} : baisse de prix {lieu}"
            corps = f"{old} → {conv}" + (f" ({orig})" if orig else "")
        else:
            titre = f"🟢 {'Nouveau : ' if kind == 'nouveau_en_stock' else ''}{listing['description']} en stock {lieu}"
            bits = [conv + (f" ({orig})" if orig else "")] if conv else []
            if event.get("qty"):
                bits.append(f"{event['qty']} pièces")
            corps = " · ".join(bits)
        return titre, (corps + "\n" + listing["url"]).strip()

    def correspond(self, regle: dict, kind: str, listing: Optional[dict], conv: Optional[float]) -> bool:
        if kind not in regle["evenements"]:
            return False
        if listing is None:
            return True
        if regle["modeles"] and listing.get("product") not in regle["modeles"]:
            return False
        if regle["pays"] and listing.get("country") not in regle["pays"]:
            return False
        if regle["prix_max"] and conv is not None and conv > float(regle["prix_max"]):
            return False
        return True

    def notify(self, listing: dict, event: dict) -> None:
        kind = self.type_evenement(event)
        if not kind:
            return
        _c, _o, conv = self.prix(event.get("price") or listing.get("price"), listing.get("currency", ""))
        regles = [r for r in self.regles() if self.correspond(r, kind, listing, conv)]
        if not regles:
            return
        titre, corps = self.message_stock(listing, event, kind)
        heure = self.heure()
        if all(_dans_silence(heure, r["silence_debut"], r["silence_fin"]) and listing.get("product")
               not in r["silence_sauf"] for r in regles):
            self.db.journal("alerte", f"« {titre} » non envoyé : heures de silence", listing.get("vendor", ""),
                            listing.get("source_id"))
            return
        fenetre = max(int(r["regroupement"] or 0) for r in regles) * 60
        cle = listing.get("source_id") or listing.get("vendor", "")
        now = int(self.now())
        dernier = self.db.one("SELECT ts FROM alertes_envois WHERE cle=?", (cle,))
        if fenetre and dernier and now - dernier["ts"] < fenetre:
            self.db.x("INSERT INTO alertes_attente(ts,cle,revendeur,titre,corps,lien) VALUES(?,?,?,?,?,?)",
                      (now, cle, listing.get("vendor", ""), titre, corps, listing.get("url")))
            return
        self._diffuser(titre, corps, listing.get("url"), listing.get("vendor", ""), listing.get("source_id"))
        if fenetre:
            self.db.x("INSERT INTO alertes_envois(cle,ts) VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET ts=excluded.ts",
                      (cle, now))

    def revendeur(self, kind: str, src: dict, detail: str) -> None:
        if not [r for r in self.regles() if self.correspond(r, kind, None, None)]:
            return
        if kind == "echec_1h":
            titre = f"🔴 {src['vendor']} en échec depuis 1 h"
        else:
            titre = f"🔵 {src['vendor']} : accès réparé automatiquement"
        self._diffuser(titre, detail, src.get("url"), src["vendor"], src.get("id"))

    def reprendre(self) -> int:
        """Renvoie les alertes dont l'envoi a échoué (2, 5, 15, 30 puis 60 min après), canal par canal ; abandonne
        au bout de six essais ou de six heures. Renvoie le nombre d'alertes enfin envoyées."""
        now = int(self.now())
        envoyees = 0
        for r in self.db.q("SELECT * FROM alertes_reprise WHERE prochain<=? ORDER BY id LIMIT 50", (now,)):
            c = self.db.one("SELECT * FROM canaux WHERE id=? AND actif=1", (r["canal_id"],))
            if c is None:                                   # canal supprimé ou éteint entre-temps
                self.db.x("DELETE FROM alertes_reprise WHERE id=?", (r["id"],))
                continue
            nom = CHANNEL_TYPES[c["type"]]["nom"]
            try:
                self.envoyer(c["type"], json.loads(c["champs"]), r["titre"], r["corps"], r["lien"])
            except Exception as e:
                if r["essais"] >= len(REPRISES) or now - r["ts"] > 6 * 3600:
                    self.db.x("DELETE FROM alertes_reprise WHERE id=?", (r["id"],))
                    self.db.journal("erreur", f"« {r['titre']} » abandonné sur {nom} après {r['essais'] + 1} essais "
                                              f"({e})"[:500], r["revendeur"] or "", r["source_id"])
                else:
                    self.db.x("UPDATE alertes_reprise SET essais=essais+1, prochain=? WHERE id=?",
                              (now + REPRISES[r["essais"]], r["id"]))
                continue
            self.db.x("DELETE FROM alertes_reprise WHERE id=?", (r["id"],))
            self.db.x("UPDATE canaux SET dernier_envoi=?, derniere_erreur=NULL WHERE id=?", (now, c["id"]))
            self.db.journal("alerte", f"« {r['titre']} » envoyé sur {nom} à la reprise (essai {r['essais'] + 1})"[:500],
                            r["revendeur"] or "", r["source_id"])
            envoyees += 1
        return envoyees

    def tick(self) -> int:
        """Envoie les alertes regroupées dont la fenêtre est passée. Renvoie le nombre de messages envoyés."""
        now = int(self.now())
        sent = self.reprendre()
        fenetre = max([int(r["regroupement"] or 0) for r in self.regles()] or [0]) * 60
        for g in self.db.q("SELECT cle, MIN(ts) AS premier, COUNT(*) AS n FROM alertes_attente GROUP BY cle"):
            dernier = self.db.one("SELECT ts FROM alertes_envois WHERE cle=?", (g["cle"],))
            if dernier and now - dernier["ts"] < fenetre:
                continue
            rows = self.db.q("SELECT * FROM alertes_attente WHERE cle=? ORDER BY id", (g["cle"],))
            vendor = rows[0]["revendeur"]
            if len(rows) == 1:
                titre, corps, lien = rows[0]["titre"], rows[0]["corps"], rows[0]["lien"]
            else:
                titre = f"🟢 {len(rows)} alertes chez {vendor}"
                corps = "\n".join(f"• {r['titre'].lstrip('🟢🔻 ')}\n  {r['corps'].splitlines()[0]}" for r in rows)
                lien = rows[0]["lien"]
            self._diffuser(titre, corps, lien, vendor, g["cle"])
            self.db.x("DELETE FROM alertes_attente WHERE cle=? AND id<=?", (g["cle"], rows[-1]["id"]))
            self.db.x("INSERT INTO alertes_envois(cle,ts) VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET ts=excluded.ts",
                      (g["cle"], now))
            sent += 1
        return sent

    # ------------------------------------------------------------ envoi
    def _diffuser(self, titre: str, corps: str, lien: Optional[str], vendor: str, sid: Optional[str]) -> list:
        ok, ko = [], []
        now = int(self.now())
        for c in self.canaux_actifs():
            nom = CHANNEL_TYPES[c["type"]]["nom"]
            try:
                self.envoyer(c["type"], c["champs"], titre, corps, lien)
                self.db.x("UPDATE canaux SET dernier_envoi=?, derniere_erreur=NULL WHERE id=?", (now, c["id"]))
                ok.append(nom)
            except Exception as e:
                self.db.x("UPDATE canaux SET derniere_erreur=? WHERE id=?", (f"{type(e).__name__} : {e}"[:300], c["id"]))
                ko.append(f"{nom} ({e})")
                log.warning("alerte %s : %s", nom, e)
                # à renvoyer sur ce canal (panne passagère du service de notification) : avant la 1.11.0, une
                # alerte de retour en stock dont l'envoi échouait était perdue
                self.db.x("INSERT INTO alertes_reprise(ts,canal_id,titre,corps,lien,revendeur,source_id,prochain) "
                          "VALUES(?,?,?,?,?,?,?,?)", (now, c["id"], titre, corps, lien, vendor, sid, now + REPRISES[0]))
        if ok or ko:
            txt = f"« {titre} »" + (f" envoyé sur {', '.join(ok)}" if ok else "")
            if ko:
                txt += ("; " if ok else " ") + "échec sur " + ", ".join(ko)
            self.db.journal("alerte" if ok else "erreur", txt[:500], vendor, sid)
        return ok

    def tester(self, canal_id: int) -> dict:
        c = self.db.one("SELECT * FROM canaux WHERE id=?", (canal_id,))
        if c is None:
            raise KeyError("Canal introuvable")
        nom = CHANNEL_TYPES[c["type"]]["nom"]
        now = int(self.now())
        conv, orig, _ = self.prix("76.00 GBP")
        titre = "🟢 Raspberry Pi 5 (8GB RAM) en stock chez Pimoroni (UK)"
        corps = (f"Message de test de Pipistrelle ({nom}).\n{conv}" + (f" ({orig})" if orig else "")
                 + " · 4 pièces\nhttps://shop.pimoroni.com/products/raspberry-pi-5")
        try:
            self.envoyer(c["type"], json.loads(c["champs"]), titre, corps, None)
        except Exception as e:
            msg = f"{type(e).__name__} : {e}"[:300]
            self.db.x("UPDATE canaux SET dernier_test=?, derniere_erreur=? WHERE id=?", (now, msg, canal_id))
            self.db.journal("erreur", f"Test {nom} en échec : {msg}", nom)
            return {"ok": False, "erreur": msg}
        self.db.x("UPDATE canaux SET dernier_test=?, derniere_erreur=NULL WHERE id=?", (now, canal_id))
        self.db.journal("alerte", "Message de test envoyé", nom)
        return {"ok": True}

    def apercu(self) -> dict:
        """Aperçu du message de l'écran Alertes, avec la devise d'affichage."""
        conv, orig, _ = self.prix("76.00 GBP")
        return {"titre": "🟢 Raspberry Pi 5 (8GB RAM) en stock chez Pimoroni (UK)",
                "corps": conv + (f" ({orig})" if orig else "") + " · 4 pièces · à l'instant",
                "lien": "shop.pimoroni.com/products/raspberry-pi-5"}
