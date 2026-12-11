<p align="center"><img src="pipistrelle/static/logo.png" alt="Pipistrelle" height="110"></p>

<p align="center"><b>Français</b> · <a href="README.en.md">English</a></p>

# Pipistrelle : stock des cartes de développement chez les revendeurs

Pipistrelle surveille le stock des cartes de développement (Raspberry Pi, Arduino, ESP32, Orange Pi, NVIDIA Jetson…)
chez les revendeurs, auto-hébergé, pour un usage personnel.

**Inspiré de [rpilocator](https://rpilocator.com)**, le site qui suivait le stock des Raspberry Pi chez les revendeurs,
fermé parce que les revendeurs bloquaient son robot. Pipistrelle reprend l'idée et l'étend aux autres cartes, mais
chacun le fait tourner chez soi, à un rythme poli pour les revendeurs. Il ne reprend pas de code de rpilocator ; sa
liste de revendeurs candidats (`pipistrelle/candidates.toml`) part de ceux que rpilocator suivait.

- **Vue publique** : familles de cartes, mur des modèles avec le meilleur prix converti, tableau filtrable (référence,
  carte, revendeur, stock, dernier stock vu, prix TTC, contrôle), son d'alerte, actualisation automatique, thème clair
  ou sombre.
- **Administration** (identifiant et mot de passe) : revendeurs et leur santé (24 derniers passages, score), assistant
  d'ajout qui diagnostique et répare l'accès, cartes suivies (familles, modèles, mots-clés, exclusions), réseau
  (proxys, VPN, FlareSolverr, identité du navigateur), alertes (12 canaux, règles, flux RSS), journal, réglages.
- **Accès réparé automatiquement** : sur un refus (403, 429, défi Cloudflare, page vide), Pipistrelle passe à l'accès
  suivant (direct → proxy → VPN → FlareSolverr), retient celui qui marche et revient en direct dès que possible.
- **Prix convertis** dans la devise choisie (taux quotidiens de la BCE, taux manuels en secours).

## Captures

<p align="center"><img src="captures/accueil-clair.png" alt="Accueil : cartes en stock par famille, meilleur prix converti" width="100%"></p>

<table>
<tr><td width="50%"><img src="captures/revendeurs.png" alt="Revendeurs"></td><td width="50%"><img src="captures/cartes.png" alt="Cartes suivies"></td></tr>
<tr><td align="center">Revendeurs : état, accès, 24 derniers passages, score</td><td align="center">Cartes suivies : familles, modèles, revendeurs</td></tr>
<tr><td width="50%"><img src="captures/reseau.png" alt="Réseau et accès"></td><td width="50%"><img src="captures/alertes.png" alt="Alertes"></td></tr>
<tr><td align="center">Réseau et accès : échelle direct, proxy, VPN, FlareSolverr</td><td align="center">Alertes : 12 canaux, règles, flux RSS</td></tr>
<tr><td width="50%"><img src="captures/accueil-sombre.png" alt="Accueil en thème sombre"></td><td width="50%" align="center"><img src="captures/telephone.png" alt="Accueil sur téléphone" width="45%"></td></tr>
<tr><td align="center">Thème sombre</td><td align="center">Sur téléphone</td></tr>
</table>

Instance de démonstration : 40 revendeurs relus sur leurs pages du 11/12/2026, prix et stocks de ce jour-là, avec les
mots d'exclusion conseillés.

## Installation avec Docker, en 5 minutes

Il faut Docker et Docker Compose (v2 ou plus récent).

```bash
git clone https://github.com/TheWorms/pipistrelle.git && cd pipistrelle
cp .env.example .env && chmod 600 .env
nano .env                          # au minimum : PIPISTRELLE_ADMIN_USER et PIPISTRELLE_ADMIN_PASSWORD
mkdir -p data                      # dossier des données, à l'utilisateur 1000 (celui du conteneur)
docker compose up -d --build
```

**Sans rien construire** : une image prête est publiée à chaque version sur `ghcr.io/theworms/pipistrelle`, pour PC
(amd64) et Raspberry Pi (arm64). Dans `.env`, décommenter `PIPISTRELLE_IMAGE=ghcr.io/theworms/pipistrelle:latest` (ou
viser une version précise, `:1.13.0`), puis lancer `docker compose pull pipistrelle && docker compose up -d` au lieu de
la dernière ligne.

Ouvrir `http://<serveur>:8080`. Au premier démarrage, Pipistrelle crée sa base dans `data/`, y importe `config.toml`
(revendeurs et réglages) et crée le compte d'administration à partir du `.env`. Ensuite, tout se règle dans l'interface :
`config.toml` n'est plus relu.

Services optionnels, par profil :

```bash
docker compose --profile vpn up -d                       # + Gluetun : échelon VPN
docker compose --profile vpn --profile cloudflare up -d  # + FlareSolverr : défis Cloudflare
```

Pipistrelle démarre et fonctionne sans eux : l'écran **Réseau et accès** indique simplement « Gluetun injoignable » ou
« FlareSolverr injoignable », et l'échelle saute ces échelons.

### Installer les services depuis l'interface

**Réglages → Services optionnels** montre l'état de FlareSolverr et du VPN, avec selon le cas « Installer »,
« Démarrer », « Arrêter » et « Désinstaller » (conteneur et image retirés, configuration gardée). Le VPN se configure
dans **Réseau et accès → VPN** (fournisseur, clé privée ou fichier `.conf`, pays). Par défaut (mode guidé), ces écrans
préparent les lignes du `.env` et la commande à lancer. Pour que les boutons lancent Docker eux-mêmes, autoriser une
fois le pilotage, sur l'hôte, dans le dossier de Pipistrelle :

```bash
./scripts/pilotage.sh activer     # retirer : ./scripts/pilotage.sh retirer ; état : ./scripts/pilotage.sh etat
```

Le script remplit `COMPOSE_FILE`, `PIPISTRELLE_PROJET` et `DOCKER_GID` dans `.env` (voir `.env.example`) et redémarre
la pile. **Attention :** le conteneur reçoit alors l'accès au démon Docker, l'équivalent d'un accès root à l'hôte ; à
réserver à une machine (ou un conteneur LXC) dédiée à Pipistrelle. Le `.env` doit appartenir à l'uid 1000.

### Derrière un proxy inverse (HTTPS)

Avec Caddy, nginx ou Traefik devant Pipistrelle, régler dans `.env` : `PIPISTRELLE_PUBLIC_URL` (adresse publique,
pour les liens des flux RSS), `PIPISTRELLE_PROXY_FIX=1` (nombre de proxys devant) et `PIPISTRELLE_TRUSTED_PROXY`
(adresse IP du proxy : seuls ses en-têtes `X-Forwarded-*` sont crus). Pour joindre en HTTPS un service du réseau local
signé par une autorité maison (ntfy, Gotify…), voir `PIPISTRELLE_CA_FILE`.

### Mettre à jour

```bash
git pull && docker compose up -d --build                         # image construite sur place
git pull && docker compose pull pipistrelle && docker compose up -d   # image prête (PIPISTRELLE_IMAGE)
```

La base se met à niveau toute seule au démarrage (migrations) ; faire une sauvegarde avant (voir plus bas).

## Premier ajout d'un revendeur

**Administration → Ajouter un revendeur**, puis 5 étapes :

1. **Adresse** : coller l'adresse d'une collection, d'une catégorie ou d'une page produit, et choisir les accès autorisés.
2. **Diagnostic** (en direct) : adresse joignable, robots.txt, protection anti-robot, plateforme (Shopify, WooCommerce,
   PrestaShop, JSON-LD, inconnue), cartes trouvées et kits écartés, prix et devise, stock, stabilité sur 3 lectures,
   coût d'un passage. Chaque réparation essayée s'affiche (« Direct : 403 → VPN : OK ») ; un score sur 100 et la
   méthode retenue concluent.
3. **Lecture** : nom, prix, devise, stock, référence et variantes sur 3 pages d'échantillon. Si un champ manque,
   Pipistrelle propose un sélecteur CSS cohérent sur les 3 pages ; on l'applique ou on saisit le sien. On ne continue
   pas tant qu'un champ obligatoire n'est pas lu partout. On peut ajouter une page catégorie ou produit à la main.
4. **Fiches** : cocher les produits à suivre, corriger le modèle ; produits « à classer » et kits écartés sur demande.
5. **Enregistrer** : nom, pays, devise, intervalle, accès, alertes, puis récapitulatif.

Repasser un revendeur dans l'assistant (bouton dans ses détails) le met à jour.

Le classement range chaque produit dans une famille et un modèle par mots-clés : le mot-clé le plus long l'emporte, un
mot d'exclusion écarte le produit. Deux nuances : « Developer Kit », « Development Kit » ou « DevKit » désignent la carte
elle-même (Jetson, ESP32, M5Stack) et ne déclenchent pas l'exclusion « kit » ; un mot exclu placé après le début du mot-clé
gagnant (« Grove AI HAT », « ESP32-PoE ») ne l'écarte pas ; en tête du mot-clé (une marque), il l'écarte toujours. Les mots d'exclusion de départ sont ceux de la maquette.

**Cartes suivies → Mots d'exclusion** : ajouter un mot (« SDCard », « tool », « addon »…) écarte les produits
dont le titre le contient, en mot entier, pluriel compris. Avant d'ajouter, l'écran montre les fiches que le mot
masquerait ; elles sont masquées tout de suite et reviennent si le mot est retiré (une fiche décochée à la main dans
l'assistant, elle, ne revient jamais d'office). Le bouton « Ajouter les mots conseillés » reprend
[pipistrelle/donnees/exclusions-conseillees.toml](pipistrelle/donnees/exclusions-conseillees.toml) (cartes SD, outils,
add-ons, boîtiers, alimentations, câbles… en français, anglais, italien, allemand, néerlandais, tchèque, polonais,
espagnol, suédois et japonais), avec le même aperçu avant de confirmer.

## Catalogue des cartes et revendeurs vérifiés

- [pipistrelle/donnees/catalogue-cartes.toml](pipistrelle/donnees/catalogue-cartes.toml) : 41 familles et 633 modèles (Raspberry Pi, Orange Pi,
  Banana Pi, Radxa, ODROID, Jetson, LattePanda, Firefly, NanoPi, Khadas, Pine64, BeagleBoard, Milk-V, Arduino, ESP32,
  M5Stack, Seeed, Adafruit, SparkFun, UP Board, Toradex…), avec leurs mots-clés. Fabriqué par
  `scripts/catalogue-cartes.py` (variantes d'écriture : tiret ou espace, « + » ou « plus », « 2W » ou « 2 W ») ; les
  codes déjà en place (PI5, CM4, OPI5, ROCK5…) sont gardés, les fiches existantes restent rangées. Un onglet de famille
  n'apparaît dans la vue publique que si elle a des fiches.
- `pipistrelle/donnees/revendeurs-conseilles*.toml` : 141 revendeurs de 36 pays, dont tous ceux que suivait rpilocator.
  Ceux dont une page réelle a été lue (cartes reconnues, prix, stock, robots.txt respecté) sont activés ; les autres
  sont importés désactivés, avec la raison : hors d'Europe, défi Cloudflare ou page rendue en JavaScript (à essayer par
  FlareSolverr), lecture à finir dans l'assistant. Un revendeur peut suivre plusieurs rayons (`urls`) ; ceux dont le rayon n'a pas de
  catalogue lisible sont lus par leur liste de produits (adaptateur `liste`).

Ces fichiers sont livrés avec Pipistrelle et **ajoutés d'office au démarrage, une seule fois** (journal : « Catalogue des
cartes ajouté », « Revendeurs vérifiés ajouté ») : un revendeur ou un modèle supprimé ensuite ne revient pas. Ils se
réimportent au besoin par Réglages → Sauvegarde → Importer… ; l'import ajoute ou met à jour, il ne retire rien.

## Réseau : proxy, VPN, FlareSolverr

- **Barre du haut** : trois pastilles, l'état du scanner, la sortie (VPN ou directe, avec le drapeau et l'IP de sortie
  pour l'administrateur connecté) et le temps avant le prochain passage.
- **Proxys** (écran Réseau) : HTTP, HTTPS ou SOCKS5, avec identifiants ; testés à l'ajout (latence, IP de sortie) ;
  rotation au refus, à chaque passage ou fixe par revendeur.
- **VPN** : profil `vpn`, conteneur [Gluetun](https://github.com/qdm12/gluetun) avec son proxy HTTP (port 8888).
  Dans `.env` : `VPN_SERVICE_PROVIDER`, `VPN_TYPE`, `WIREGUARD_PRIVATE_KEY`, `SERVER_COUNTRIES` (ProtonVPN en WireGuard,
  sortie France, par défaut) et `PIPISTRELLE_GLUETUN_API_KEY` (clé du serveur de contrôle, générée par
  `docker run --rm qmcgaw/gluetun genkey`), qui sert à afficher l'IP de sortie et au bouton « Changer de serveur ».
  Après toute modification de Gluetun : `docker compose down && docker compose --profile vpn up -d`, jamais un simple
  `restart`. ProtonVPN et les autres fournisseurs connus : la clé privée suffit. Autre VPN WireGuard (fournisseur
  `custom`) : importer son fichier `.conf` dans Réseau et accès → VPN, qui remplit adresse, clé publique et point
  d'accès. Avec « Tout le scanner passe par le VPN », aucune requête vers un revendeur ne part avec ton IP (FlareSolverr
  compris) ; seuls les taux de la BCE et l'envoi des alertes sortent en direct.
- **FlareSolverr** : profil `cloudflare`. Plus lent et gourmand (Chromium) : réservé aux revendeurs derrière un défi,
  à mettre **en dernier** dans l'échelle. Il peut lui-même sortir par le VPN (écran Réseau). Chaque session garde un
  navigateur Chrome ouvert, avec ses fichiers sur le disque du conteneur : Pipistrelle en garde 3 au plus et ferme
  celles qui dorment depuis 30 min ; avec le pilotage, il recrée le conteneur quand il dépasse 2 Go (une session
  par revendeur peut remplir un disque de 16 Go).
- **Identité** : rotation de navigateurs cohérents (Chrome, Firefox, Safari), langue, cookies par revendeur, pause
  aléatoire de 3 à 6 s entre deux requêtes d'un même site, ralentissement après un 429, respect de robots.txt. Le
  bouton « Copier mon navigateur » reprend le User-Agent et les langues du navigateur de l'administrateur.

## Alertes et flux RSS

- **Canaux** (écran Alertes) : Telegram, Discord, Matrix, Slack, Mastodon, Bluesky, ntfy, Gotify, Pushover, courriel
  SMTP, webhook JSON, Home Assistant, par la bibliothèque [Apprise](https://github.com/caronc/apprise). Chaque canal a
  son interrupteur et son bouton « Envoyer un test ». Les jetons et mots de passe ne repartent jamais vers le navigateur.
- **Quand prévenir** : modèles, pays, prix maximum (dans la devise d'affichage), évènements (retour en stock, nouveau
  produit déjà en stock, baisse de prix de plus de 5 %, revendeur en échec depuis 1 h, accès réparé automatiquement),
  heures de silence avec exceptions, regroupement par revendeur sur 10 minutes.
- **Flux RSS** nommés, chacun avec ses filtres : `/flux/<nom>.xml` (le flux `tout` existe d'office). L'ancienne
  adresse `/feed/` reste disponible.

## Blocs de l'accueil

Réglages → Affichage → « Cartes mises en avant sur l'accueil » : les blocs au-dessus du tableau (un par modèle, avec
le meilleur prix) peuvent être masqués ; montrer les cartes en stock et en rupture, en stock seulement ou en rupture
seulement ; les ranger dans l'ordre du catalogue, par prix croissant ou décroissant, par nombre de fiches en stock, par
pays (France d'abord) ou par nom ; ne compter que les revendeurs d'un pays ; les regrouper ou non par famille ; en
limiter le nombre. Le tableau garde tous les produits.

## Journal

Le journal (Administration → Journal) garde tout par défaut. Le menu « Garder 30 / 90 / 180 jours » supprime les
lignes plus anciennes, ainsi que les passages des revendeurs de la même ancienneté : tout de suite, puis quatre fois
par jour.

## Sauvegarde et restauration

Toutes les données sont dans `data/` : la base `pipistrelle.db` (SQLite en mode WAL) et `secret_key` (clé des
sessions). Sauvegarde à chaud, sans arrêter le service :

```bash
docker compose exec pipistrelle python -c "import sqlite3; s = sqlite3.connect('/app/data/pipistrelle.db'); d = sqlite3.connect('/app/data/sauvegarde.db'); s.backup(d); d.close()"
tar czf pipistrelle-$(date +%F).tar.gz data/sauvegarde.db data/secret_key && rm data/sauvegarde.db
```

Restauration : `docker compose down`, remettre `pipistrelle.db` et `secret_key` dans `data/`, `docker compose up -d`.
La configuration seule (sans l'historique ni les secrets) s'exporte aussi en TOML : Réglages → Sauvegarde.

## Limites connues

- Le blocage des robots par les revendeurs est ce qui a arrêté rpilocator : Pipistrelle espace ses requêtes et répare
  l'accès, mais un site peut toujours tout refuser. Ne pas descendre sous 2 minutes d'intervalle.
- Pas de rendu JavaScript : un site dont les produits n'apparaissent qu'après exécution de JavaScript n'est pas lisible.
- Les mots d'exclusion de départ (ceux de la maquette) laissent passer des accessoires « pour Raspberry Pi » : importer
  `pipistrelle/donnees/exclusions-conseillees.toml`.
- Sans pilotage autorisé, les réglages de Gluetun (fournisseur, clé, pays) se recopient à la main dans `.env` : l'écran
  Réseau et accès prépare les lignes.
- Les flux RSS restent lisibles sans connexion, même quand la vue publique est protégée (un lecteur RSS ne se connecte
  pas).

## Développement

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q                                  # aucun essai ne dépend d'Internet
PIPISTRELLE_SCANNER=0 python -m pipistrelle serve    # interface sur http://localhost:8080, scanner en pause
```

Commandes en ligne : `python -m pipistrelle scan` (un passage), `list`, `check <url>` (une page produit),
`discover <url>` (un catalogue), `probe` (les revendeurs candidats de `pipistrelle/candidates.toml`).

Variables d'environnement : voir `.env.example`. Polices Inter et Inter Tight servies localement (licence SIL OFL,
`pipistrelle/static/polices/OFL-Inter.txt`).

## Licence

Code sous licence MIT (voir `LICENSE`). Polices Inter et Inter Tight sous licence SIL OFL. Projet inspiré de
[rpilocator](https://rpilocator.com), sans lien avec lui.
