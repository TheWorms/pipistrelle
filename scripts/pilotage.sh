#!/usr/bin/env bash
# pilotage.sh : autorise ou retire l'installation des services optionnels (FlareSolverr, VPN) depuis l'interface
# de Pipistrelle (Réglages > Services optionnels). À lancer sur l'hôte Docker, dans le dossier de Pipistrelle :
#
#   ./scripts/pilotage.sh activer      remplit .env (COMPOSE_FILE, PIPISTRELLE_PROJET, DOCKER_GID) puis redémarre
#   ./scripts/pilotage.sh retirer      retire COMPOSE_FILE du .env puis redémarre (retour au mode guidé)
#   ./scripts/pilotage.sh etat         dit si le pilotage est autorisé
#
# Le pilotage donne au conteneur l'accès au démon Docker : c'est l'équivalent d'un accès root à l'hôte.
# À réserver à un hôte (ou un conteneur LXC) dédié à Pipistrelle. --oui : pas de question.
set -euo pipefail
cd "$(dirname "$0")/.."
SOCKET="${PIPISTRELLE_DOCKER_SOCKET:-/var/run/docker.sock}"

[ -f docker-compose.yml ] && [ -f docker-compose.pilotage.yml ] \
  || { echo "ÉCHEC : à lancer depuis un dossier de Pipistrelle (docker-compose.pilotage.yml absent)"; exit 1; }
[ -f .env ] || { echo "ÉCHEC : .env absent : cp .env.example .env, le régler, puis relancer"; exit 1; }

valeur() { case "$1" in *[!A-Za-z0-9._:/@+,=-]*|'') printf "'%s'" "$1" ;; *) printf '%s' "$1" ;; esac; }
# Le nouveau .env est écrit à côté de l'ancien puis prend sa place d'un coup : un disque plein ne le vide plus.
poser() { chmod --reference=.env "$1" 2>/dev/null; mv -f "$1" .env || { rm -f "$1"; echo "ÉCHEC : .env non modifié"; exit 1; }; }
regler() {   # regler CLÉ VALEUR : remplace la ligne de la clé dans .env, ou l'ajoute
  local tmp; tmp=$(mktemp .env.XXXXXX) || { echo "ÉCHEC : .env non modifié (disque plein ?)"; exit 1; }
  if CLE_ENV="$1" VAL_ENV="$(valeur "$2")" awk 'BEGIN{c=ENVIRON["CLE_ENV"]; v=ENVIRON["VAL_ENV"]; f=0}
       index($0, c"=")==1 {print c"="v; f=1; next} {print} END{if(!f) print c"="v}' .env > "$tmp" && [ -s "$tmp" ]; then
    poser "$tmp"
  else rm -f "$tmp"; echo "ÉCHEC : .env non modifié (disque plein ?)"; exit 1; fi
}
retirer() {
  local tmp r; tmp=$(mktemp .env.XXXXXX) || { echo "ÉCHEC : .env non modifié (disque plein ?)"; exit 1; }
  grep -v "^$1=" .env > "$tmp"; r=$?
  if [ $r -le 1 ]; then poser "$tmp"; else rm -f "$tmp"; echo "ÉCHEC : .env non modifié (disque plein ?)"; exit 1; fi
}
relancer() { echo "Redémarrage complet de la pile…"; docker compose down && docker compose up -d && docker compose ps; }
actif() { grep -q '^COMPOSE_FILE=.*docker-compose\.pilotage\.yml' .env; }

case "${1:-}" in
  activer)
    gid=$(stat -c %g "$SOCKET" 2>/dev/null || getent group docker 2>/dev/null | cut -d: -f3 || true)
    [ -n "$gid" ] || { echo "ÉCHEC : groupe du démon Docker introuvable ($SOCKET absent ?)"; exit 1; }
    if [ "${2:-}" != "--oui" ]; then
      echo "Le conteneur Pipistrelle aura accès au démon Docker de cet hôte : l'équivalent d'un accès root."
      read -rp "Continuer ? (o/N) " r
      case "$r" in o|O|oui) ;; *) echo "Rien n'a été modifié."; exit 0 ;; esac
    fi
    regler COMPOSE_FILE docker-compose.yml:docker-compose.pilotage.yml
    regler PIPISTRELLE_PROJET "$PWD"
    regler DOCKER_GID "$gid"
    [ "$(stat -c %u .env)" = 1000 ] \
      || echo "ATTENTION : .env n'appartient pas à l'uid 1000 (celui du conteneur) : l'interface ne pourra pas l'écrire (sudo chown 1000 .env)"
    echo "Pilotage autorisé (dossier $PWD, groupe Docker $gid)."
    relancer ;;
  retirer)
    retirer COMPOSE_FILE
    echo "Pilotage retiré : l'interface repasse en mode guidé."
    relancer ;;
  etat)
    if actif; then echo "Pilotage autorisé ($(grep '^PIPISTRELLE_PROJET=' .env | cut -d= -f2-), groupe $(grep '^DOCKER_GID=' .env | cut -d= -f2-))"
    else echo "Pilotage non autorisé : mode guidé"; fi ;;
  *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
