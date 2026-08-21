#!/usr/bin/env bash
# Atualiza e sobe o Sentinela por completo: repositorio, coletor nativo e stack.
#
# O Sentinela tem duas metades e as duas precisam subir:
#   1. o coletor, que roda NATIVO no macOS via launchd (de dentro de um
#      container a interface de rede do Mac nao existe);
#   2. o vigia, que roda no Docker, le as varreduras e serve o painel.
# Rodar so o 'docker compose up' deixa o painel eternamente em "aguardando".
set -euo pipefail
cd "$(dirname "$0")"

TOTAL=6

echo "1/$TOTAL - Atualizando o repositorio..."
# --autostash porque o seu ~/.gitconfig tem branch.autosetuprebase=always, e
# rebase com alteracoes locais aborta. Ele guarda, rebaseia e devolve as suas
# alteracoes automaticamente.
git pull --autostash

echo "2/$TOTAL - Destravando o keychain..."
# O Docker consulta o chaveiro antes de puxar imagem, mesmo sendo imagem publica.
# Numa sessao SSH sem interacao isso falha, entao avisamos em vez de abortar.
if [ -t 0 ]; then
    security -v unlock-keychain ~/Library/Keychains/login.keychain-db ||
        echo "    AVISO: chaveiro nao destravado; o build pode falhar."
else
    # Sem TTY o 'security' imprime meio prompt e desiste, o que so confunde.
    echo "    Sessao sem terminal interativo — pulando."
    echo "    Se o build falhar com 'error getting credentials', rode este script"
    echo "    a partir de um terminal de verdade."
fi

echo "3/$TOTAL - Conferindo a configuracao..."
if [ ! -f .env ]; then
    cp .env.example .env
    echo "    .env criado a partir do exemplo. Preencha o TELEGRAM_BOT_TOKEN e"
    echo "    rode ./scripts/pegar-chat-id.sh antes de continuar."
    exit 1
fi

FAIXA="$(route get 1.1.1.1 2>/dev/null |
    awk '/gateway:/{split($2,a,"."); print a[1]"."a[2]"."a[3]}')"
REDE_ENV="$(awk -F= '/^REDE=/{print $2}' .env | tr -d '[:space:]')"
REDE_ENV="${REDE_ENV:-192.168.1}"

if [ -z "$FAIXA" ]; then
    echo "    AVISO: nao consegui detectar a rede. Usando REDE=$REDE_ENV do .env."
    FAIXA="$REDE_ENV"
elif [ "$FAIXA" != "$REDE_ENV" ]; then
    echo "    ATENCAO: esta maquina esta em ${FAIXA}.0/24, mas o .env diz REDE=$REDE_ENV."
    echo "    Com a faixa errada o painel mostra ZERO aparelhos. Para corrigir:"
    echo "      sed -i '' 's/^REDE=.*/REDE=${FAIXA}/' .env  &&  ./atualiza_projetos.sh"
    echo "    Seguindo assim mesmo em 5s (Ctrl+C para abortar)..."
    sleep 5
else
    echo "    Rede ${FAIXA}.0/24 confere com o .env."
fi

echo "4/$TOTAL - Instalando/atualizando o coletor nativo..."
./coletor/instalar.sh "$FAIXA"

echo "5/$TOTAL - Recriando a stack..."
# Sem --rmi all de proposito: o --build ja reconstroi o vigia quando o codigo
# muda, e apagar as imagens forcaria rebaixar a imagem base a cada execucao.
# Os dados ficam em bind mounts (./dados), entao o inventario sobrevive.
docker compose down --remove-orphans
docker compose up --build -d

echo "6/$TOTAL - Conferindo o resultado..."
IP="$(ipconfig getifaddr "$(route get 1.1.1.1 | awk '/interface:/{print $2}')" 2>/dev/null || echo localhost)"
APARELHOS="$(grep -c "^arp	${FAIXA}\." dados/rede/scan.tsv 2>/dev/null || echo 0)"
CHAT_ID="$(awk -F= '/^TELEGRAM_CHAT_ID=/{print $2}' .env | tr -d '[:space:]')"

echo
echo "  Painel:     http://${IP}:8080"
echo "  Aparelhos:  ${APARELHOS} em ${FAIXA}.0/24"
if [ -z "$CHAT_ID" ]; then
    echo "  Telegram:   NAO configurado — os alertas ficam so no log."
    echo "              Rode ./scripts/pegar-chat-id.sh para ativar."
else
    echo "  Telegram:   configurado (chat ${CHAT_ID})"
fi
echo
echo "Pronto."
