#!/bin/bash
# Sentinela — coletor nativo do macOS.
#
# Roda FORA do Docker de propósito: o Docker Desktop no Mac executa os containers
# dentro de uma VM Linux com NAT, cujo "host" é a VM e não o macOS. De dentro de
# um container a interface do WiFi (en0) simplesmente não existe, então só um
# processo nativo consegue varrer a rede local e ler a tabela ARP.
set -uo pipefail

REDE="${SENTINELA_REDE:-192.168.1}"
GATEWAY="${SENTINELA_GATEWAY:-${REDE}.1}"
DESTINO="${SENTINELA_SAIDA:?defina SENTINELA_SAIDA com o caminho do scan.tsv}"

mkdir -p "$(dirname "$DESTINO")"
TMP="$(mktemp "${TMPDIR:-/tmp}/sentinela.XXXXXX")"
trap 'rm -f "$TMP"' EXIT

# Latência é o nosso termômetro de congestionamento: sem farejar pacotes não dá
# para medir a banda de cada aparelho, mas uma rede saturada faz o ping subir.
# O gateway mostra disputa no WiFi/LAN; o destino externo mostra o link da operadora.
# Devolve "mínimo<TAB>média" em ms. Quem manda no alerta é o MÍNIMO: no WiFi a
# média oscila muito mesmo com a rede parada, por causa de power-save e
# retransmissão em pacotes isolados. Medido nesta rede em repouso, o mínimo
# ficou entre 2,9 e 4,1 ms enquanto a média pulou de 5 a 19 ms nas mesmas
# condições — alertar pela média seria alarme falso garantido. Quando a rede
# satura de verdade, a fila sobe para todos os pacotes e o mínimo sobe junto.
medir_ms() {
    ping -c5 -W1000 -t8 "$1" 2>/dev/null |
        awk -F'= ' '/round-trip|rtt/ { split($2, v, "/"); print v[1] "\t" v[2]; exit }'
}

# Medir ANTES da varredura. Disparar 254 pings de uma vez congestiona o próprio
# WiFi: medido nesta rede, 4,8 ms ociosos viravam 33 ms logo após a varredura,
# o que produziria alarme falso de congestionamento a cada leitura.
GATEWAY_RTT="$(medir_ms "$GATEWAY")"
INTERNET_RTT="$(medir_ms 1.1.1.1)"

# Varre a faixa inteira para forçar a resolução ARP de cada endereço. Aparelhos
# que ignoram ping ainda precisam responder ao ARP para receber o pacote, então a
# tabela ARP fica bem mais completa do que a lista de quem respondeu ao ping.
for i in $(seq 1 254); do
    ping -c1 -W300 -t1 "${REDE}.${i}" >/dev/null 2>&1 &
done
wait

{
    printf 'versao\t1\n'
    printf 'timestamp\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'rede\t%s\n' "$REDE"
    printf 'gateway_ms\t%s\n' "$(printf '%s' "$GATEWAY_RTT" | cut -f1)"
    printf 'gateway_avg_ms\t%s\n' "$(printf '%s' "$GATEWAY_RTT" | cut -f2)"
    printf 'internet_ms\t%s\n' "$(printf '%s' "$INTERNET_RTT" | cut -f1)"
    printf 'internet_avg_ms\t%s\n' "$(printf '%s' "$INTERNET_RTT" | cut -f2)"
    arp -an | awk '$4 != "(incomplete)" {
        ip = $2; gsub(/[()]/, "", ip)
        print "arp\t" ip "\t" $4
    }'
} >"$TMP"

# Troca atômica: o vigia nunca lê um arquivo pela metade.
mv -f "$TMP" "$DESTINO"
trap - EXIT
