#!/usr/bin/env bash
# Construit et démarre la stack en y injectant l'identité du build.
#
# La version seule ne suffit pas à savoir ce qui tourne : entre deux releases,
# plusieurs images portent la même. On y ajoute donc le commit et l'horodatage,
# visibles ensuite dans /health (avec la clé API) et dans l'en-tête de
# l'application.
#
#   ./build.sh              # build + up -d
#   ./build.sh orchestrator # limité à un service
set -euo pipefail

cd "$(dirname "$0")"

# Les PDF vierges (orchestrator/forms/) ne sont pas versionnés : une image
# construite sans eux n'expose pas les formulaires concernés, sans autre signe
# (07.12 : 0 formulaire, /health « ok »). On refuse de construire l'orchestrateur
# s'il en manque un.
if [ $# -eq 0 ] || [[ " $* " == *" orchestrator "* ]]; then
  missing=()
  for template in orchestrator/template/Form_*.json; do
    form=$(basename "$template" .json)
    [ -s "orchestrator/forms/${form}.pdf" ] || missing+=("$form")
  done
  if [ ${#missing[@]} -gt 0 ]; then
    echo "PDF vierge manquant dans orchestrator/forms/ pour ${#missing[@]} formulaire(s) : ${missing[*]:0:5}…" >&2
    echo "Les récupérer : cd orchestrator && python -m tools.gen_catalog --list tools/catalog_fr.txt --write" >&2
    exit 1
  fi
fi

APP_VERSION=$(cat ../VERSION)
# --dirty : une image construite depuis un arbre modifié n'est reproductible
# depuis aucun commit, et doit le dire.
APP_COMMIT=$(git describe --always --dirty --abbrev=7 2>/dev/null || echo "")
APP_BUILT_AT=$(date -u +%Y-%m-%dT%H:%MZ)
export APP_VERSION APP_COMMIT APP_BUILT_AT

echo "Build ${APP_VERSION}+${APP_COMMIT:-inconnu} (${APP_BUILT_AT})"
docker compose build "$@"
docker compose up -d "$@"
