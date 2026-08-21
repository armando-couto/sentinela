#!/usr/bin/env bash
# Descobre o seu chat id no Telegram e grava no .env.
#
# Antes de rodar: abra o Telegram, procure o SEU bot e mande qualquer mensagem
# (ou aperte START). O Telegram só cria "updates" depois que alguém fala com o
# bot — sem isso o getUpdates devolve uma lista vazia.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { echo "Crie o .env primeiro: cp .env.example .env"; exit 1; }
TOKEN="$(awk -F= '/^TELEGRAM_BOT_TOKEN=/{print $2}' .env)"
[ -n "$TOKEN" ] || { echo "Preencha TELEGRAM_BOT_TOKEN no .env"; exit 1; }

BOT="$(curl -s "https://api.telegram.org/bot${TOKEN}/getMe" |
    sed -n 's/.*"username":"\([^"]*\)".*/\1/p')"
[ -n "$BOT" ] || { echo "Token inválido — confira o TELEGRAM_BOT_TOKEN no .env"; exit 1; }

RESPOSTA="$(curl -s "https://api.telegram.org/bot${TOKEN}/getUpdates")"
CHAT_ID="$(printf '%s' "$RESPOSTA" |
    sed -n 's/.*"chat":{"id":\(-\{0,1\}[0-9]*\).*/\1/p' | head -1)"

if [ -z "$CHAT_ID" ]; then
    cat <<FIM
Nenhuma mensagem chegou ao bot ainda.

No Telegram, procure por  @${BOT}  , abra a conversa, aperte START
(ou mande qualquer mensagem) e rode este script de novo.
FIM
    exit 1
fi

# Backup antes de mexer no .env — ele guarda segredos e não está no git.
cp .env .env.bak

if grep -q '^TELEGRAM_CHAT_ID=' .env; then
    sed -i '' "s/^TELEGRAM_CHAT_ID=.*/TELEGRAM_CHAT_ID=${CHAT_ID}/" .env
else
    printf 'TELEGRAM_CHAT_ID=%s\n' "$CHAT_ID" >>.env
fi

echo "Chat id ${CHAT_ID} gravado no .env (bot @${BOT}); cópia anterior em .env.bak"
echo "Agora rode:  docker compose up -d"
