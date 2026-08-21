#!/usr/bin/env bash
git pull

set -euo pipefail

echo "1/3 - Derrubando containers, volumes, imagens e orphans..."
docker compose down --volumes --rmi all --remove-orphans

echo "2/3 - Destravando keychain..."
security -v unlock-keychain ~/Library/Keychains/login.keychain-db

echo "3/3 - Subindo stack em prod..."
docker compose --profile prod up --build -d

echo "Pronto."
