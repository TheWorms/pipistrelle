# Journal des versions

Une section par version publiée : `## <version> — <libellé court>`, puis ce qui change.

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
