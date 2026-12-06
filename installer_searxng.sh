#!/usr/bin/env bash
# ARIA — installe SearXNG, le moteur de recherche local d'ARIA (Docker, sur ce deck seulement).
#   bash installer_searxng.sh
# Il écoute uniquement sur 127.0.0.1:8888 (pas sur le réseau) et redémarre avec le deck.
# Réglages : ~/.config/searxng/settings.yml ; clé secrète générée ici, jamais dans le dépôt git.
set -euo pipefail

DOSSIER="$HOME/.config/searxng"
mkdir -p "$DOSSIER"
chmod 700 "$DOSSIER"

if [ ! -f "$DOSSIER/secret.env" ]; then
    echo "SEARXNG_SECRET=$(openssl rand -hex 32)" > "$DOSSIER/secret.env"
    chmod 600 "$DOSSIER/secret.env"
fi

if [ ! -f "$DOSSIER/settings.yml" ]; then
    cat > "$DOSSIER/settings.yml" <<'FIN'
# SearXNG pour ARIA : moteur de recherche local, sur ce deck seulement (127.0.0.1:8888).
use_default_settings: true
general:
  instance_name: "ARIA"
search:
  safe_search: 0
  default_lang: "fr-FR"
  formats:
    - html
    - json        # ARIA lit les résultats en JSON
server:
  limiter: false   # usage local uniquement
  image_proxy: false
  method: "GET"
ui:
  default_locale: "fr"
FIN
fi

docker pull searxng/searxng:latest
docker rm -f searxng 2>/dev/null || true
docker run -d --name searxng --restart unless-stopped \
    -p 127.0.0.1:8888:8080 \
    -v "$DOSSIER/settings.yml:/etc/searxng/settings.yml:ro" \
    --env-file "$DOSSIER/secret.env" \
    -e SEARXNG_BASE_URL=http://127.0.0.1:8888/ \
    searxng/searxng:latest

echo "SearXNG démarre… test dans quelques secondes : http://127.0.0.1:8888"
