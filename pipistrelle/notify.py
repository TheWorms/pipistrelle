from __future__ import annotations

import logging
from urllib.parse import urlsplit

import requests

log = logging.getLogger("pipistrelle.notify")


def message(listing: dict, event: dict) -> tuple[str, str]:
    title = f"Stock ({listing['country']}) : {listing['description']} chez {listing['vendor']}"
    bits = ["EN STOCK"]
    if event.get("qty"):
        bits.append(f"{event['qty']} dispo")
    if event.get("price"):
        bits.append(str(event["price"]))
    return title, " - ".join(bits) + "\n" + listing["url"]


class Notifier:
    def __init__(self, cfg: dict):
        self.c = cfg["notify"]

    def wanted(self, listing: dict, event: dict) -> bool:
        if event["type"] != "in_stock":
            return False
        if event.get("initial") and not self.c["notify_initial"]:
            return False
        for key, col in (("products", "product"), ("countries", "country"), ("vendors", "vendor")):
            allowed = [str(x).lower() for x in self.c.get(key, [])]
            if allowed and str(listing[col]).lower() not in allowed:
                return False
        return True

    def notify(self, listing: dict, event: dict) -> None:
        if not self.wanted(listing, event):
            return
        title, body = message(listing, event)
        for name, fn in (("ntfy", self._ntfy), ("telegram", self._telegram), ("webhook", self._webhook)):
            try:
                fn(title, body, listing)
            except Exception as e:  # une notif ratée ne doit pas bloquer le scan
                log.warning("notification %s échouée: %s", name, e)

    def _ntfy(self, title, body, l):
        url = self.c["ntfy_url"]
        if not url:
            return
        u = urlsplit(url)
        topic = u.path.strip("/")
        requests.post(
            f"{u.scheme}://{u.netloc}",
            json={"topic": topic, "title": title, "message": body, "click": l["url"],
                  "priority": 4, "tags": ["tada"]},
            timeout=15,
        ).raise_for_status()

    def _telegram(self, title, body, l):
        if not (self.c["telegram_token"] and self.c["telegram_chat_id"]):
            return
        requests.post(
            f"https://api.telegram.org/bot{self.c['telegram_token']}/sendMessage",
            json={"chat_id": self.c["telegram_chat_id"], "text": f"{title}\n{body}",
                  "disable_web_page_preview": True},
            timeout=15,
        ).raise_for_status()

    def _webhook(self, title, body, l):
        if not self.c["webhook_url"]:
            return
        text = f"**{title}**\n{body}"
        requests.post(self.c["webhook_url"], json={"content": text, "text": text}, timeout=15).raise_for_status()
