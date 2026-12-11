"""Point d'entrée : python -m pipistrelle {serve,scan,list,check,discover} [-c config.toml]"""
from __future__ import annotations

import argparse
import logging
import os
import json
import signal
import sys
import threading
import time
import tomllib

from . import adapters
from .auth import ensure_admin
from .config import load_config, normalize_source
from .db import DB
from .importer import first_launch_import, imports_inclus
from .scanner import Scanner, make_flaresolverr, make_http


def apply_env(cfg: dict) -> dict:
    """Variables d'environnement PIPISTRELLE_* : dossier des données, adresse et port d'écoute."""
    data = os.environ.get("PIPISTRELLE_DATA", "").strip()
    if data:
        cfg["server"]["db"] = os.path.join(data, "pipistrelle.db")
    if os.environ.get("PIPISTRELLE_HOST", "").strip():
        cfg["server"]["host"] = os.environ["PIPISTRELLE_HOST"].strip()
    if os.environ.get("PIPISTRELLE_PORT", "").strip():
        cfg["server"]["port"] = int(os.environ["PIPISTRELLE_PORT"])
    return cfg


def _setup(args):
    """Ouvre la base (migrations), importe config.toml au premier lancement, crée le compte d'administration."""
    cfg = apply_env(load_config(args.config))
    data = os.path.dirname(os.path.abspath(cfg["server"]["db"]))
    os.makedirs(data, exist_ok=True)
    if not os.access(data, os.W_OK):
        sys.exit(f"Le dossier des données {data} n'est pas accessible en écriture pour l'utilisateur {os.getuid()} : "
                 "sur l'hôte, « sudo chown -R 1000:1000 data » dans le dossier de Pipistrelle, puis relancer.")
    db = DB(cfg["server"]["db"])
    first_launch_import(db, args.config)
    imports_inclus(db)                     # catalogue des cartes et revendeurs vérifiés, une fois
    ensure_admin(db, os.environ.get("PIPISTRELLE_ADMIN_USER"), os.environ.get("PIPISTRELLE_ADMIN_PASSWORD"))
    return cfg, db


def _http(args, cfg):
    if getattr(args, "fetch", "") == "flaresolverr":
        if not cfg["scan"]["flaresolverr_url"]:
            cfg["scan"]["flaresolverr_url"] = "http://localhost:8191/v1"
        return make_flaresolverr(cfg)
    return make_http(cfg)


def ca_maison() -> None:
    """PIPISTRELLE_CA_FILE : certificat d'une autorité maison (services *.lan en HTTPS). On fabrique un paquet
    « autorités publiques + autorité maison » et on le donne à requests (REQUESTS_CA_BUNDLE) et à ssl (SSL_CERT_FILE)."""
    path = os.environ.get("PIPISTRELLE_CA_FILE", "").strip()
    if not path:
        return
    log = logging.getLogger("pipistrelle")
    if not os.path.exists(path):
        log.warning("PIPISTRELLE_CA_FILE=%s introuvable : autorités publiques seules", path)
        return
    import certifi
    import tempfile

    bundle = os.path.join(tempfile.gettempdir(), "pipistrelle-ca.pem")
    with open(certifi.where(), "rb") as a, open(path, "rb") as b, open(bundle, "wb") as out:
        out.write(a.read() + b"\n" + b.read() + b"\n")
    os.environ["REQUESTS_CA_BUNDLE"] = os.environ["SSL_CERT_FILE"] = bundle
    log.info("autorité maison ajoutée : %s", path)


def options_waitress() -> dict:
    """Derrière Caddy, l'adresse du visiteur et le « https » arrivent par les en-têtes X-Forwarded-*.

    PIPISTRELLE_TRUSTED_PROXY=<adresse IP de Caddy> : waitress ne les croit que venant de cette adresse et les efface
    pour tout autre client (recommandé : le port 8080 est joignable sur le réseau local).
    Sinon, avec PIPISTRELLE_PROXY_FIX > 0, ils sont crus de n'importe qui, comme avant la 1.11.0 : un poste du réseau
    local peut alors se faire passer pour une autre adresse (limiteur de connexion contourné)."""
    from .web import MAX_REQUETE

    opts = {"threads": 8, "ident": "Pipistrelle", "max_request_body_size": MAX_REQUETE + 65536}
    confiance = os.environ.get("PIPISTRELLE_TRUSTED_PROXY", "").strip()
    if confiance:
        opts.update(trusted_proxy=confiance, trusted_proxy_count=1, clear_untrusted_proxy_headers=True,
                    trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"})
    elif int(os.environ.get("PIPISTRELLE_PROXY_FIX", "0") or 0) > 0:
        opts["clear_untrusted_proxy_headers"] = False
        logging.getLogger("pipistrelle").warning(
            "PIPISTRELLE_TRUSTED_PROXY non réglé : les en-têtes X-Forwarded-* sont crus de tout client du port 8080")
    return opts


def arret_propre(stop: threading.Event, fil: threading.Thread, db) -> None:
    """SIGTERM (docker stop, mise à jour) : la boucle s'arrête, la base est refermée, puis on sort. Sans cela le
    processus, numéro 1 du conteneur, ignorait le signal et se faisait tuer au bout de 10 s."""
    def sortir(signum, _frame):
        logging.getLogger("pipistrelle").info("signal %s : arrêt", signal.Signals(signum).name)
        stop.set()
        fil.join(timeout=6)
        try:
            with db.lock:
                db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                db.conn.close()
        except Exception:
            pass
        os._exit(0)
    for s in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(s, sortir)
        except ValueError:      # hors du fil principal (essais)
            pass


def chien_de_garde(stop: threading.Event, fil: threading.Thread, periode: float = 60.0, sortie=os._exit) -> None:
    """Si le fil du scanner meurt, plus rien n'est lu alors que l'interface répond encore : on sort, Docker
    relance le conteneur (restart: unless-stopped)."""
    while not stop.wait(periode):
        if not fil.is_alive():
            logging.getLogger("pipistrelle").error("le fil du scanner est mort : sortie pour relance")
            sortie(1)
            return


def cmd_serve(args):
    from . import rates
    from .alerts import Alertes
    from .network import Reseau
    from .web import create_app

    ca_maison()
    cfg, db = _setup(args)
    alertes = Alertes(db)
    scanner = Scanner(cfg, db, alertes)
    scanner.taches += [alertes.tick, lambda: rates.refresh(db)]
    stop = threading.Event()
    fil = threading.Thread(target=scanner.run_forever, args=(stop,), daemon=True, name="scanner")
    fil.start()
    arret_propre(stop, fil, db)
    threading.Thread(target=chien_de_garde, args=(stop, fil), daemon=True, name="garde").start()
    app = create_app(cfg, db, scanner=scanner, reseau=scanner.reseau, alertes=alertes)
    host, port = cfg["server"]["host"], int(cfg["server"]["port"])
    logging.getLogger("pipistrelle").info("interface sur http://%s:%s", host, port)
    try:
        from waitress import serve

        serve(app, host=host, port=port, **options_waitress())
    except ImportError:
        app.run(host=host, port=port, threaded=True)


def cmd_scan(args):
    cfg, db = _setup(args)
    Scanner(cfg, db).scan_once()
    cmd_list(args, db)


def _line(l: dict) -> str:
    st = {1: "EN STOCK", 0: "rupture", None: "?"}[l["in_stock"]]
    return (f"{st:9} {l['product']:8} ({l['country']}) {l['vendor'][:14]:14} "
            f"{l['description'][:52]:52} {l['price'] or '':>12}  {l['last_error'] or ''}")


def cmd_list(args, db=None):
    if db is None:
        _, db = _setup(args)
    for s in db.sources():
        state = f"ERREUR: {s['last_error']}" if s["last_error"] else f"{s['found']} fiches"
        print(f"[source] ({s['country']}) {s['vendor']:16} {state}")
    for l in db.listings():
        print(_line(l))


def cmd_check(args):
    """Teste une URL produit avec chaque adaptateur et affiche un bloc [[listing]] prêt à coller."""
    cfg = load_config(args.config)
    http = _http(args, cfg)
    ok = None
    for name in ("shopify", "prestashop", "jsonld", "css"):  # noqa
        res = adapters.run({"url": args.url, "adapter": name, "sku": args.sku or ""}, http)
        state = "erreur: " + res.error if res.error else ("EN STOCK" if res.in_stock else "rupture")
        print(f"[{name:10}] {state}" + (f"  prix={res.price}" if res.price else "")
              + (f"  qté={res.qty}" if res.qty else ""))
        if ok is None and not res.error and name != "css":
            ok = name
    ok = ok or "css"
    print("\n# À coller dans config.toml (ajuster vendor/country/product/description) :")
    print(f'[[listing]]\nvendor = "?"\ncountry = "FR"\nproduct = "PI5"\ndescription = "?"\n'
          f'adapter = "{ok}"\nurl = "{args.url}"')
    if args.fetch:
        print(f'fetch = "{args.fetch}"')
    if ok == "css":
        print('selector = "?"   # sélecteur CSS de la zone de stock de la page')


def cmd_discover(args):
    """Teste une source catalogue : liste tous les produits Pi reconnus."""
    cfg = load_config(args.config)
    src = {"vendor": args.vendor, "country": args.country.upper(), "adapter": args.adapter,
           "url": args.url, "currency": args.currency}
    d = adapters.discover(src, _http(args, cfg))
    if d.error:
        sys.exit(f"erreur: {d.error}")
    for l, r in sorted(d.items, key=lambda x: (x[0]["product"], x[0]["description"])):
        print(f"{'EN STOCK' if r.in_stock else 'rupture':9} {l['product']:8} {l['description'][:60]:60} {r.price or ''}")
    print(f"\n{len(d.items)} fiches. Bloc à coller dans config.toml :")
    print(f'[[source]]\nvendor = "{args.vendor}"\ncountry = "{args.country.upper()}"\n'
          f'adapter = "{args.adapter}"\nurl = "{args.url}"'
          + (f'\ncurrency = "{args.currency}"' if args.currency else "")
          + (f'\nfetch = "{args.fetch}"' if args.fetch else ""))


def _toml_block(s: dict) -> str:
    lines = ["[[source]]"]
    for k, v in s.items():
        if isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k} = {v}")
        elif isinstance(v, list):
            lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
        else:
            lines.append(f"{k} = {json.dumps(str(v), ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def cmd_probe(args):
    """Teste tous les revendeurs candidats depuis ce réseau et écrit ceux qui répondent dans sources.toml."""
    cfg = load_config(args.config)
    path = args.candidates or os.path.join(os.path.dirname(__file__), "candidates.toml")
    with open(path, "rb") as f:
        cands = [normalize_source(s, i) for i, s in enumerate(tomllib.load(f).get("source", []))]
    base = _http(args, cfg)

    def http(url):
        time.sleep(1.5)
        return base(url)

    out_path = os.path.join(os.path.dirname(os.path.abspath(args.config or "config.toml")), "sources.toml")
    key = lambda s: (s["vendor"].lower(), s["country"])
    kept = {}
    if os.path.exists(out_path):
        with open(out_path, "rb") as f:
            kept = {key(normalize_source(s)): s for s in tomllib.load(f).get("source", [])}
    ok = fail = 0
    for s in cands:
        if args.only and args.only.lower() not in s["vendor"].lower():
            continue
        if args.fetch:
            s["fetch"] = args.fetch
        print(f"({s['country']}) {s['vendor']:22} ", end="", flush=True)
        d = adapters.discover(s, http)
        if d.error or not d.items:
            fail += 1
            print(f"ÉCHEC  {d.error}")
            continue
        ok += 1
        stock = sum(1 for _, r in d.items if r.in_stock)
        res = {**s, **d.resolved}
        print(f"OK     {len(d.items)} fiches, {stock} en stock  [{res['adapter']}]")
        kept[key(s)] = res
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("# Écrit par `python -m pipistrelle probe` : revendeurs qui répondent depuis ce réseau.\n\n")
        f.write("\n".join(_toml_block(s) for s in kept.values()))
    print(f"\n{ok} revendeur(s) OK, {fail} en échec. {len(kept)} source(s) dans {out_path}")
    print("Relance `python -m pipistrelle serve` pour les prendre en compte.")


def main():
    p = argparse.ArgumentParser(prog="pipistrelle")
    p.add_argument("-c", "--config", default=os.environ.get("PIPISTRELLE_CONFIG", "config.toml"))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="scanner + interface web").set_defaults(fn=cmd_serve)
    sub.add_parser("scan", help="un seul passage sur toutes les sources et fiches").set_defaults(fn=cmd_scan)
    sub.add_parser("list", help="afficher l'état connu").set_defaults(fn=cmd_list)
    c = sub.add_parser("check", help="tester une URL de page produit")
    c.add_argument("url")
    c.add_argument("--sku")
    c.add_argument("--fetch", choices=["flaresolverr"], default="")
    c.set_defaults(fn=cmd_check)
    d = sub.add_parser("discover", help="tester une source catalogue (Shopify / WooCommerce)")
    d.add_argument("url")
    d.add_argument("--adapter", choices=sorted(adapters.DISCOVERERS), default="shopify_collection")
    d.add_argument("--vendor", default="?")
    d.add_argument("--country", default="FR")
    d.add_argument("--currency", default="")
    d.add_argument("--fetch", choices=["flaresolverr"], default="")
    d.set_defaults(fn=cmd_discover)
    pr = sub.add_parser("probe", help="tester tous les revendeurs candidats et écrire sources.toml")
    pr.add_argument("--only", default="", help="ne tester que les revendeurs dont le nom contient ce texte")
    pr.add_argument("--candidates", default="")
    pr.add_argument("--fetch", choices=["flaresolverr"], default="")
    pr.set_defaults(fn=cmd_probe)
    args = p.parse_args()
    if not os.path.exists(args.config):
        if args.cmd != "serve" and args.cmd not in ("check", "discover", "probe"):
            sys.exit(f"Fichier de config introuvable: {args.config} (copier config.example.toml)")
        args.config = None   # serve démarre aussi sans config.toml : tout se règle dans l'interface
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    args.fn(args)


if __name__ == "__main__":
    main()
