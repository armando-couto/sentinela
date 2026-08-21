#!/usr/bin/env bash
# Baixa as regras ET Open mais recentes e manda o Suricata recarregar sem reiniciar.
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose exec -T --user suricata suricata suricata-update -f
docker compose kill -s USR2 suricata

echo "Regras atualizadas e recarregadas."
