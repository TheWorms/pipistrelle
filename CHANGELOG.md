# Journal des versions

Une section par version publiée : `## <version> — <libellé court>`, puis ce qui change.

## 1.13.0 — revendeurs de rpilocator

- Les 18 revendeurs que suivait rpilocator et qui manquaient encore sont livrés (`revendeurs-conseilles-8.toml`) :
  Pi-Shop.ch et Reichelt activés (rayons lus en direct) ; les autres importés désactivés, avec la raison (hors
  d'Europe, défi Cloudflare ou rayon rendu en JavaScript à essayer par FlareSolverr, lecture à finir dans l'assistant).
  Avec les 18 déjà présents, Pipistrelle connaît désormais tous les revendeurs de rpilocator : 141 revendeurs, 36 pays.
- Catalogue : « Raspberry Pi Zero 2W » et « Raspberry Pi Zero 2 » sont des Pi Zero 2 W (et non des Pi Zero).
- Pays : Mexique.

## 1.12.5 — fix classement

- Classement : plus d'erreur interne quand le dernier mot d'un mot-clé commence par un chiffre et que le titre le
  prolonge par des lettres (« Raspberry Pi 4Bxyz ») ; l'erreur faisait échouer tout le passage du revendeur.

## 1.12.4 — captures d'écran et classement plus juste

- Captures d'écran dans les deux README (accueil clair et sombre, téléphone, revendeurs, cartes suivies, réseau,
  alertes), prises sur une instance de démonstration.
- Classement : un mot-clé ne coupe plus un mot ni un nombre. « Raspberry Pi Pico without Headers » n'est plus un
  Pico W, « VENTUNO Q » plus un UNO Q, « Raspberry Pi 40 pin GPIO » plus un Pi 4, « ESP32-C61 » plus un ESP32-C6 ;
  « Modell », « Modèle » et « Modelo » se lisent « Model » (« Raspberry Pi 3 Modell A+ » est un Pi 3 A+).
- Mots d'exclusion conseillés : boîtiers, alimentations et adaptateurs en finnois, lituanien et portugais.
- Liste des revendeurs : un nom long ne fait plus passer la petite flèche à la ligne.

## 1.12.3 — image Docker automatique et README en anglais

- Image Docker prête, construite par GitHub à chaque version pour PC (amd64) et Raspberry Pi (arm64) :
  `ghcr.io/theworms/pipistrelle` ; à choisir par `PIPISTRELLE_IMAGE` dans `.env`. La construction sur place reste
  le choix par défaut.
- README en anglais (`README.en.md`), lien entre les deux langues en tête de chaque version.

## 1.12.2 — première version publique

- Surveillance du stock des cartes de développement (Raspberry Pi, Orange Pi, Radxa, Jetson, ESP32, Arduino…) chez
  123 revendeurs de 34 pays, livrés avec Pipistrelle et ajoutés au premier démarrage (ceux hors d'Europe désactivés).
- Catalogue de 41 familles et 633 modèles, classement par mots-clés et mots d'exclusion conseillés en dix langues.
- Lecture des catalogues Shopify et WooCommerce, des pages produit (JSON-LD, sélecteurs CSS) et des listes de
  produits des boutiques PrestaShop, Wix et autres ; prix convertis dans la devise choisie (taux de la BCE).
- Accès réparé automatiquement (direct, proxy, VPN Gluetun, FlareSolverr), respect de robots.txt et pauses entre
  deux requêtes d'un même site.
- Alertes sur 12 canaux (Apprise) et flux RSS filtrés ; vue publique et administration protégée.
- Inspiré de rpilocator.
