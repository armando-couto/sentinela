#!/usr/bin/env bash
# Descobre o seu chat id no Telegram e grava no .env.
#
# O script fica esperando: rode ele e MANDE UMA MENSAGEM para o seu bot que ele
# detecta na hora. O Telegram só cria "updates" depois que alguém fala com o bot,
# e descarta os nao lidos depois de 24h — por isso apertar START uma vez semanas
# atras nao basta, tem que mandar mensagem agora.
set -euo pipefail
cd "$(dirname "$0")/.."

ESPERA_SEG="${1:-90}"

[ -f .env ] || { echo "Crie o .env primeiro: cp .env.example .env"; exit 1; }
TOKEN="$(awk -F= '/^TELEGRAM_BOT_TOKEN=/{print $2}' .env)"
[ -n "$TOKEN" ] || { echo "Preencha TELEGRAM_BOT_TOKEN no .env"; exit 1; }

BOT="$(curl -s "https://api.telegram.org/bot${TOKEN}/getMe" |
    sed -n 's/.*"username":"\([^"]*\)".*/\1/p')"
[ -n "$BOT" ] || { echo "Token invalido — confira o TELEGRAM_BOT_TOKEN no .env"; exit 1; }

cat <<FIM

Bot encontrado: @${BOT}

  1. Abra este link no celular ou no Telegram Desktop:
       https://t.me/${BOT}
  2. Mande QUALQUER mensagem (ex.: "oi").
     Se aparecer o botao START, aperte — se nao aparecer, so digite.

Esperando a mensagem chegar (ate ${ESPERA_SEG}s)...
FIM

CHAT_ID=""
FIM_ESPERA=$(( $(date +%s) + ESPERA_SEG ))
while [ "$(date +%s)" -lt "$FIM_ESPERA" ]; do
    CHAT_ID="$(curl -s "https://api.telegram.org/bot${TOKEN}/getUpdates" |
        sed -n 's/.*"chat":{"id":\(-\{0,1\}[0-9]*\).*/\1/p' | head -1)"
    [ -n "$CHAT_ID" ] && break
    printf '.'
    sleep 3
done
echo

if [ -z "$CHAT_ID" ]; then
    cat <<FIM
Nenhuma mensagem chegou ao bot.

Confira se voce falou com o bot certo: tem que ser exatamente @${BOT}
(use o link https://t.me/${BOT} em vez de procurar pelo nome, para nao cair
num bot parecido de outra pessoa).

Depois rode de novo:  ./scripts/pegar-chat-id.sh
FIM
    exit 1
fi

# Backup antes de mexer no .env — ele guarda segredos e nao esta no git.
cp .env .env.bak

if grep -q '^TELEGRAM_CHAT_ID=' .env; then
    sed -i '' "s/^TELEGRAM_CHAT_ID=.*/TELEGRAM_CHAT_ID=${CHAT_ID}/" .env
else
    printf 'TELEGRAM_CHAT_ID=%s\n' "$CHAT_ID" >>.env
fi

echo "Chat id ${CHAT_ID} gravado no .env (copia anterior em .env.bak)."

# Confirma de ponta a ponta mandando uma mensagem de teste.
if curl -s --data-urlencode "chat_id=${CHAT_ID}" \
     --data-urlencode "text=✅ Sentinela conectado. Os alertas da rede chegam aqui." \
     "https://api.telegram.org/bot${TOKEN}/sendMessage" | grep -q '"ok":true'; then
    echo "Mensagem de teste enviada — confira o Telegram."
    echo "Agora rode:  docker compose up -d"
else
    echo "Chat id gravado, mas a mensagem de teste falhou. Rode de novo."
    exit 1
fi
