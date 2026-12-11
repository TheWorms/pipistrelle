<p align="center"><img src="pipistrelle/static/logo.png" alt="Pipistrelle" height="110"></p>

<p align="center"><a href="README.md">Français</a> · <b>English</b></p>

# Pipistrelle: development board stock across resellers

Pipistrelle tracks the stock of development boards (Raspberry Pi, Arduino, ESP32, Orange Pi, NVIDIA Jetson…) across
resellers. It is self-hosted, for personal use.

**Inspired by [rpilocator](https://rpilocator.com)**, the site that tracked Raspberry Pi stock across resellers and
closed because resellers blocked its crawler. Pipistrelle takes the idea and extends it to other boards, but everyone
runs it at home, at a pace that stays polite to resellers. It reuses no code from rpilocator; its list of candidate
resellers (`pipistrelle/candidates.toml`) starts from the ones rpilocator tracked.

**The interface is in French.** Screen and button names below are given as they appear, with a translation.

- **Public view**: board families, a wall of models with the best converted price, a filterable table (reference,
  board, reseller, stock, last seen in stock, price incl. VAT, last check), alert sound, automatic refresh, light or
  dark theme.
- **Administration** (username and password): resellers and their health (last 24 checks, score), a wizard that adds
  a reseller and diagnoses and repairs access, tracked boards (families, models, keywords, exclusions), network
  (proxies, VPN, FlareSolverr, browser identity), alerts (12 channels, rules, RSS feeds), log, settings.
- **Access repaired automatically**: on a refusal (403, 429, Cloudflare challenge, empty page), Pipistrelle moves to
  the next access method (direct → proxy → VPN → FlareSolverr), remembers the one that works and goes back to direct
  as soon as possible.
- **Prices converted** into the chosen currency (daily ECB rates, manual rates as a fallback).

## Screenshots

<p align="center"><img src="captures/accueil-clair.png" alt="Home: boards in stock by family, best converted price" width="100%"></p>

<table>
<tr><td width="50%"><img src="captures/revendeurs.png" alt="Resellers"></td><td width="50%"><img src="captures/cartes.png" alt="Tracked boards"></td></tr>
<tr><td align="center">Resellers: state, access, last 24 checks, score</td><td align="center">Tracked boards: families, models, resellers</td></tr>
<tr><td width="50%"><img src="captures/reseau.png" alt="Network and access"></td><td width="50%"><img src="captures/alertes.png" alt="Alerts"></td></tr>
<tr><td align="center">Network and access: direct, proxy, VPN, FlareSolverr ladder</td><td align="center">Alerts: 12 channels, rules, RSS feeds</td></tr>
<tr><td width="50%"><img src="captures/accueil-sombre.png" alt="Home in dark theme"></td><td width="50%" align="center"><img src="captures/telephone.png" alt="Home on a phone" width="45%"></td></tr>
<tr><td align="center">Dark theme</td><td align="center">On a phone</td></tr>
</table>

Demo instance: 40 resellers read from their pages of 11 December 2026, with that day's prices and stock, and the
recommended exclusion words.

## Install with Docker, in 5 minutes

You need Docker and Docker Compose (v2 or later).

```bash
git clone https://github.com/TheWorms/pipistrelle.git && cd pipistrelle
cp .env.example .env && chmod 600 .env
nano .env                          # at least: PIPISTRELLE_ADMIN_USER and PIPISTRELLE_ADMIN_PASSWORD
mkdir -p data                      # data folder, owned by uid 1000 (the container user)
docker compose up -d --build
```

**Without building anything**: a ready-made image is published for each version on `ghcr.io/theworms/pipistrelle`,
for PCs (amd64) and Raspberry Pi (arm64). In `.env`, uncomment `PIPISTRELLE_IMAGE=ghcr.io/theworms/pipistrelle:latest`
(or pin a version, `:1.13.0`), then run `docker compose pull pipistrelle && docker compose up -d` instead of the last
line.

Open `http://<server>:8080`. On first start, Pipistrelle creates its database in `data/`, imports `config.toml`
(resellers and settings) into it and creates the admin account from `.env`. After that, everything is set in the
interface: `config.toml` is not read again.

Optional services, by profile:

```bash
docker compose --profile vpn up -d                       # + Gluetun: VPN step
docker compose --profile vpn --profile cloudflare up -d  # + FlareSolverr: Cloudflare challenges
```

Pipistrelle starts and works without them: the **Réseau et accès** (Network and access) screen simply shows
"Gluetun injoignable" or "FlareSolverr injoignable" (unreachable), and the access ladder skips those steps.

### Installing the services from the interface

**Réglages → Services optionnels** (Settings → Optional services) shows the state of FlareSolverr and the VPN, with
"Installer", "Démarrer", "Arrêter" and "Désinstaller" (install, start, stop, uninstall: container and image removed,
configuration kept) as relevant. The VPN is set up in **Réseau et accès → VPN** (provider, private key or `.conf` file,
country). By default (guided mode), these screens prepare the `.env` lines and the command to run. For the buttons to
run Docker themselves, allow control once, on the host, in the Pipistrelle folder:

```bash
./scripts/pilotage.sh activer     # remove: ./scripts/pilotage.sh retirer ; status: ./scripts/pilotage.sh etat
```

The script fills `COMPOSE_FILE`, `PIPISTRELLE_PROJET` and `DOCKER_GID` in `.env` (see `.env.example`) and restarts the
stack. **Warning:** the container then gets access to the Docker daemon, which amounts to root access on the host;
keep this for a machine (or an LXC container) dedicated to Pipistrelle. `.env` must belong to uid 1000.

### Behind a reverse proxy (HTTPS)

With Caddy, nginx or Traefik in front of Pipistrelle, set in `.env`: `PIPISTRELLE_PUBLIC_URL` (public address, for
the links in RSS feeds), `PIPISTRELLE_PROXY_FIX=1` (number of proxies in front) and `PIPISTRELLE_TRUSTED_PROXY` (the
proxy's IP address: only its `X-Forwarded-*` headers are trusted). To reach a local HTTPS service signed by your own
certificate authority (ntfy, Gotify…), see `PIPISTRELLE_CA_FILE`.

### Updating

```bash
git pull && docker compose up -d --build                         # image built on site
git pull && docker compose pull pipistrelle && docker compose up -d   # ready-made image (PIPISTRELLE_IMAGE)
```

The database upgrades itself on start (migrations); take a backup first (see below).

## Adding a first reseller

**Administration → Ajouter un revendeur** (Add a reseller), then 5 steps:

1. **Address**: paste the address of a collection, a category or a product page, and choose the allowed access
   methods.
2. **Diagnosis** (live): address reachable, robots.txt, anti-bot protection, platform (Shopify, WooCommerce,
   PrestaShop, JSON-LD, unknown), boards found and kits set aside, price and currency, stock, stability over 3 reads,
   cost of one check. Each repair attempt is shown ("Direct : 403 → VPN : OK"); a score out of 100 and the method
   kept conclude.
3. **Reading**: name, price, currency, stock, reference and variants on 3 sample pages. If a field is missing,
   Pipistrelle suggests a CSS selector that works on all 3 pages; apply it or type your own. You cannot go on until
   every required field is read everywhere. A category or product page can be added by hand.
4. **Listings**: tick the products to track, correct the model; products "à classer" (to sort) and kits set aside on
   request.
5. **Save**: name, country, currency, interval, access, alerts, then a summary.

Running a reseller through the wizard again (button in its details) updates it.

Classification puts each product in a family and a model by keywords: the longest keyword wins, an exclusion word
sets the product aside. Two subtleties: "Developer Kit", "Development Kit" or "DevKit" mean the board itself (Jetson,
ESP32, M5Stack) and do not trigger the "kit" exclusion; an excluded word placed after the start of the winning keyword
("Grove AI HAT", "ESP32-PoE") does not set it aside; at the head of the keyword (a brand), it always does. The
starting exclusion words are those of the original mock-up.

**Cartes suivies → Mots d'exclusion** (Tracked boards → Exclusion words): adding a word ("SDCard", "tool",
"addon"…) sets aside the products whose title contains it, as a whole word, plural included. Before adding, the screen
shows the listings the word would hide; they are hidden at once and come back if the word is removed (a listing
unticked by hand in the wizard never comes back on its own). The "Ajouter les mots conseillés" (Add the recommended
words) button takes
[pipistrelle/donnees/exclusions-conseillees.toml](pipistrelle/donnees/exclusions-conseillees.toml) (SD cards, tools,
add-ons, cases, power supplies, cables… in French, English, Italian, German, Dutch, Czech, Polish, Spanish, Swedish
and Japanese), with the same preview before confirming.

## Board catalogue and verified resellers

- [pipistrelle/donnees/catalogue-cartes.toml](pipistrelle/donnees/catalogue-cartes.toml): 41 families and 633 models
  (Raspberry Pi, Orange Pi, Banana Pi, Radxa, ODROID, Jetson, LattePanda, Firefly, NanoPi, Khadas, Pine64,
  BeagleBoard, Milk-V, Arduino, ESP32, M5Stack, Seeed, Adafruit, SparkFun, UP Board, Toradex…), with their keywords.
  Built by `scripts/catalogue-cartes.py` (spelling variants: hyphen or space, "+" or "plus", "2W" or "2 W"); codes
  already in place (PI5, CM4, OPI5, ROCK5…) are kept, and existing listings stay sorted. A family tab only appears in
  the public view once it has listings.
- `pipistrelle/donnees/revendeurs-conseilles*.toml`: 141 resellers from 36 countries, including every reseller
  rpilocator tracked. Those whose real page was read (boards recognised, price, stock, robots.txt respected) are
  enabled; the others are imported disabled, with the reason: outside Europe, Cloudflare challenge or page rendered by
  JavaScript (to try through FlareSolverr), reading to finish in the wizard. A reseller can follow several shelves (`urls`); those whose shelf has no readable catalogue
  are read from their product list (`liste` adapter).

These files ship with Pipistrelle and are **added automatically on start, once** (log: "Catalogue des cartes ajouté",
"Revendeurs vérifiés ajouté"): a reseller or model deleted afterwards does not come back. They can be imported again
through Réglages → Sauvegarde → Importer… (Settings → Backup → Import); importing adds or updates, it never removes.

## Network: proxy, VPN, FlareSolverr

- **Top bar**: three badges, the scanner state, the exit (VPN or direct, with the flag and exit IP for the logged-in
  admin) and the time until the next check.
- **Proxies** (Network screen): HTTP, HTTPS or SOCKS5, with credentials; tested when added (latency, exit IP);
  rotation on refusal, on every check, or fixed per reseller.
- **VPN**: `vpn` profile, a [Gluetun](https://github.com/qdm12/gluetun) container with its HTTP proxy (port 8888). In
  `.env`: `VPN_SERVICE_PROVIDER`, `VPN_TYPE`, `WIREGUARD_PRIVATE_KEY`, `SERVER_COUNTRIES` (ProtonVPN over WireGuard,
  exit in France, by default) and `PIPISTRELLE_GLUETUN_API_KEY` (control server key, generated by
  `docker run --rm qmcgaw/gluetun genkey`), used to show the exit IP and for the "Changer de serveur" (Change server)
  button. After any change to Gluetun: `docker compose down && docker compose --profile vpn up -d`, never a plain
  `restart`. ProtonVPN and the other known providers: the private key is enough. Another WireGuard VPN (`custom`
  provider): import its `.conf` file in Réseau et accès → VPN, which fills in address, public key and endpoint. With
  "Tout le scanner passe par le VPN" (the whole scanner goes through the VPN), no request to a reseller leaves with your
  IP (FlareSolverr included); only the ECB rates and the alerts go out directly.
- **FlareSolverr**: `cloudflare` profile. Slower and heavier (Chromium): keep it for resellers behind a challenge, and
  put it **last** in the ladder. It can itself go out through the VPN (Network screen). Each session keeps a Chrome
  browser open, with its files on the container's disk: Pipistrelle keeps 3 at most and closes those idle for 30 min;
  with control allowed, it recreates the container when it goes over 2 GB (one session per reseller can fill a 16 GB
  disk).
- **Identity**: rotation of consistent browsers (Chrome, Firefox, Safari), language, cookies per reseller, a random
  3 to 6 s pause between two requests to the same site, slowing down after a 429, robots.txt respected. The "Copier mon
  navigateur" (Copy my browser) button takes the User-Agent and languages of the admin's browser.

## Alerts and RSS feeds

- **Channels** (Alerts screen): Telegram, Discord, Matrix, Slack, Mastodon, Bluesky, ntfy, Gotify, Pushover, SMTP
  email, JSON webhook, Home Assistant, through the [Apprise](https://github.com/caronc/apprise) library. Each channel
  has its switch and a "Envoyer un test" (Send a test) button. Tokens and passwords are never sent back to the browser.
- **When to notify**: models, countries, maximum price (in the display currency), events (back in stock, new product
  already in stock, price drop of more than 5 %, reseller failing for 1 h, access repaired automatically), quiet hours
  with exceptions, grouping by reseller over 10 minutes.
- **Named RSS feeds**, each with its filters: `/flux/<name>.xml` (the `tout` feed, "everything", always exists). The
  former `/feed/` address is still available.

## Home page blocks

Réglages → Affichage → "Cartes mises en avant sur l'accueil" (Settings → Display → Boards featured on the home page):
the blocks above the table (one per model, with the best price) can be hidden; show boards in stock and out of stock,
in stock only or out of stock only; order them by catalogue order, by ascending or descending price, by number of
listings in stock, by country (France first) or by name; count only the resellers of one country; group them by
family or not; limit their number. The table keeps every product.

## Log

The log (Administration → Journal) keeps everything by default. The "Garder 30 / 90 / 180 jours" (Keep 30 / 90 / 180
days) menu deletes older lines, along with reseller checks of the same age: at once, then four times a day.

## Backup and restore

All data lives in `data/`: the `pipistrelle.db` database (SQLite in WAL mode) and `secret_key` (session key). Hot
backup, without stopping the service:

```bash
docker compose exec pipistrelle python -c "import sqlite3; s = sqlite3.connect('/app/data/pipistrelle.db'); d = sqlite3.connect('/app/data/sauvegarde.db'); s.backup(d); d.close()"
tar czf pipistrelle-$(date +%F).tar.gz data/sauvegarde.db data/secret_key && rm data/sauvegarde.db
```

Restore: `docker compose down`, put `pipistrelle.db` and `secret_key` back in `data/`, `docker compose up -d`. The
configuration alone (without history or secrets) can also be exported as TOML: Réglages → Sauvegarde.

## Known limits

- Resellers blocking crawlers is what stopped rpilocator: Pipistrelle spaces its requests and repairs access, but a
  site can still refuse everything. Do not go below a 2-minute interval.
- No JavaScript rendering: a site whose products only appear after JavaScript runs cannot be read.
- The starting exclusion words (those of the mock-up) let accessories "for Raspberry Pi" through: import
  `pipistrelle/donnees/exclusions-conseillees.toml`.
- Without control allowed, Gluetun settings (provider, key, country) are copied by hand into `.env`: the Réseau et
  accès screen prepares the lines.
- RSS feeds stay readable without logging in, even when the public view is protected (an RSS reader does not log in).

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q                                  # no test depends on the Internet
PIPISTRELLE_SCANNER=0 python -m pipistrelle serve    # interface on http://localhost:8080, scanner paused
```

Command line: `python -m pipistrelle scan` (one pass), `list`, `check <url>` (one product page), `discover <url>` (one
catalogue), `probe` (the candidate resellers in `pipistrelle/candidates.toml`).

Environment variables: see `.env.example` (comments in French). Inter and Inter Tight fonts are served locally (SIL
OFL licence, `pipistrelle/static/polices/OFL-Inter.txt`).

## Licence

Code under the MIT licence (see `LICENSE`). Inter and Inter Tight fonts under the SIL OFL licence. Project inspired by
[rpilocator](https://rpilocator.com), not affiliated with it.
