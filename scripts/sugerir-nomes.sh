#!/usr/bin/env bash
# Sugere nomes para os aparelhos da rede, cruzando duas fontes:
#
#   1. mDNS/Bonjour — muitos aparelhos anunciam o proprio nome na rede
#      ("[LG] webOS TV", "EPSON L120 Series"). E a melhor fonte, porque e o
#      nome que o fabricante ou voce ja deu ao aparelho.
#   2. Base OUI do IEEE — os 3 primeiros bytes do MAC identificam o fabricante.
#      Cobre o resto, principalmente IoT barato que nao fala mDNS.
#
# Roda NATIVO no macOS: mDNS e ARP nao existem dentro de um container.
# A consulta e toda local — nenhum MAC seu sai da sua rede.
set -uo pipefail
cd "$(dirname "$0")/.."

OUI="dados/oui.csv"
SAIDA="dados/rede/sugestoes.tsv"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p dados/rede

# --- base OUI, renovada quando passa de 30 dias -----------------------------
if [ ! -s "$OUI" ] || [ -n "$(find "$OUI" -mtime +30 2>/dev/null)" ]; then
    echo "Baixando a base de fabricantes do IEEE (3,8 MB)..."
    if curl -s --max-time 120 -o "$TMP/oui.csv" https://standards-oui.ieee.org/oui/oui.csv &&
       [ -s "$TMP/oui.csv" ]; then
        mv "$TMP/oui.csv" "$OUI"
    else
        echo "  Nao consegui baixar; seguindo so com o mDNS."
    fi
fi

# --- mDNS -------------------------------------------------------------------
# dns-sd nao tem timeout proprio: roda ate ser morto. Por isso o wrapper.
dnssd() {
    local seg="$1"; shift
    dns-sd "$@" >"$TMP/out" 2>&1 &
    local pid=$!
    sleep "$seg"
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    cat "$TMP/out"
}

instancias() {  # extrai o nome da instancia das linhas de "Add" do dns-sd
    awk 'NR>4 && NF>=7 { s=$7; for(i=8;i<=NF;i++) s=s" "$i; print s }' | sort -u
}

echo "Procurando aparelhos que se anunciam na rede (leva ~1 min)..."
: >"$TMP/mdns.tsv"

dnssd 6 -B _services._dns-sd._udp local. |
    awk 'NR>4 && NF>=7 {print $7"."$6}' | sed 's/\.local\.$//' | sort -u >"$TMP/tipos"

while read -r tipo; do
    [ -z "$tipo" ] && continue
    dnssd 4 -B "$tipo" local. | instancias >"$TMP/inst"
    while read -r inst; do
        [ -z "$inst" ] && continue
        host="$(dnssd 3 -L "$inst" "$tipo" local. |
            grep -o 'can be reached at [^ :]*' | head -1 | awk '{print $NF}')"
        [ -z "$host" ] && continue
        ip="$(ping -c1 -W1000 -t2 "$host" 2>/dev/null |
            head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
        [ -z "$ip" ] && continue
        mac="$(arp -an | awk -v alvo="($ip)" '$2==alvo {print $4; exit}')"
        [ -z "$mac" ] || [ "$mac" = "(incomplete)" ] && continue
        printf '%s\t%s\n' "$mac" "$inst" >>"$TMP/mdns.tsv"
        echo "  $inst"
    done <"$TMP/inst"
done <"$TMP/tipos"

# --- cruzamento e escrita ---------------------------------------------------
OUI="$OUI" MDNS="$TMP/mdns.tsv" SAIDA="$SAIDA" python3 - <<'PY'
import csv, json, os, re

oui_path, mdns_path, saida = os.environ["OUI"], os.environ["MDNS"], os.environ["SAIDA"]

def normalizar(mac):
    partes = mac.lower().split(":")
    if len(partes) != 6:
        return None
    try:
        return ":".join(f"{int(p, 16):02x}" for p in partes)
    except ValueError:
        return None

fabricantes = {}
if os.path.exists(oui_path):
    with open(oui_path, newline="", encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            fabricantes[r["Assignment"].upper()] = r["Organization Name"].strip()

# mDNS tem prioridade: e um nome de verdade, nao so o fabricante.
mdns = {}
with open(mdns_path) as f:
    for linha in f:
        campos = linha.rstrip("\n").split("\t")
        if len(campos) == 2 and (m := normalizar(campos[0])):
            mdns.setdefault(m, campos[1])

try:
    conhecidos = json.load(open("dados/vigia/conhecidos.json"))["dispositivos"]
except (OSError, ValueError, KeyError):
    conhecidos = {}

def limpar(nome):
    """Nomes de mDNS vem cheios de ruido tecnico; deixa legivel."""
    nome = re.sub(r"\s*@.*$", "", nome)          # "EPSON @ Mac mini" -> "EPSON"
    nome = re.sub(r"^[0-9A-Fa-f]{12}@", "", nome)  # prefixo de MAC do AirPlay
    nome = nome.split("&")[0]                     # "HIKVISION&iC3LOW&..." -> "HIKVISION"
    return " ".join(nome.split())[:60]

linhas = []
for mac in sorted(set(conhecidos) | set(mdns)):
    if nome := mdns.get(mac):
        linhas.append((mac, limpar(nome), "mdns"))
        continue
    fab = fabricantes.get(mac.replace(":", "").upper()[:6])
    if fab:
        # So o fabricante ja orienta: "Tuya Smart" e quase sempre tomada/lampada.
        linhas.append((mac, re.sub(r"[,.]?\s*(Inc|Ltd|Co|Corporation|Corp|Technologies|Systems|Electronics)\b\.?", "", fab).strip(" ,.")[:60], "oui"))

with open(saida, "w") as f:
    for mac, nome, fonte in linhas:
        f.write(f"{mac}\t{nome}\t{fonte}\n")

por_fonte = {}
for _, _, fonte in linhas:
    por_fonte[fonte] = por_fonte.get(fonte, 0) + 1
print(f"\n{len(linhas)} sugestoes gravadas "
      f"({por_fonte.get('mdns', 0)} por mDNS, {por_fonte.get('oui', 0)} por fabricante).")
print("Abra o painel: as sugestoes aparecem ao lado dos aparelhos sem nome.")
PY
