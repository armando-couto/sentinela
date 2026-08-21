#!/usr/bin/env bash
# Instala o coletor como agente do launchd, para rodar a cada 2 minutos.
set -euo pipefail

PROJETO="$(cd "$(dirname "$0")/.." && pwd)"
REDE="${1:-192.168.1}"
LABEL="com.sentinela.coletor"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

mkdir -p "$HOME/Library/LaunchAgents" "$PROJETO/dados/rede"
chmod +x "$PROJETO/coletor/scan.sh"

cat >"$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$PROJETO/coletor/scan.sh</string>
    </array>
    <key>EnvironmentVariables</key>
    <dict>
        <key>SENTINELA_REDE</key>
        <string>$REDE</string>
        <key>SENTINELA_SAIDA</key>
        <string>$PROJETO/dados/rede/scan.tsv</string>
    </dict>
    <key>StartInterval</key>
    <integer>120</integer>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardErrorPath</key>
    <string>$PROJETO/dados/rede/coletor.log</string>
</dict>
</plist>
PLISTEOF

# O dominio gui/ exige sessao grafica ativa. Num Mac mini acessado so por SSH
# ele nao existe, entao caimos para o dominio user/, que funciona sem console.
# bootout antes de bootstrap para que reinstalar sempre funcione.
DOMINIO="gui/$(id -u)"
launchctl bootout "$DOMINIO/$LABEL" 2>/dev/null || true
if ! launchctl bootstrap "$DOMINIO" "$PLIST" 2>/dev/null; then
    DOMINIO="user/$(id -u)"
    launchctl bootout "$DOMINIO/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMINIO" "$PLIST"
fi
launchctl kickstart -k "$DOMINIO/$LABEL"
echo "Agente carregado no dominio $DOMINIO."

echo "Coletor instalado para a rede ${REDE}.0/24."
echo "Aguardando a primeira varredura (leva uns 20s)..."
for _ in $(seq 1 20); do
    [ -s "$PROJETO/dados/rede/scan.tsv" ] && break
    sleep 2
done

if [ -s "$PROJETO/dados/rede/scan.tsv" ]; then
    # Conta só a sua faixa: a tabela ARP também traz multicast e as bridges do Docker.
    ENCONTRADOS=$(grep -c "^arp	${REDE}\." "$PROJETO/dados/rede/scan.tsv" || true)
    echo "OK — $ENCONTRADOS aparelhos encontrados em ${REDE}.0/24."
else
    echo "A varredura ainda não gerou resultado. Veja $PROJETO/dados/rede/coletor.log"
    exit 1
fi
