#!/usr/bin/env python3
"""Sentinela — vigia da rede.

Lê as varreduras produzidas pelo coletor nativo do macOS e alerta no Telegram
quando um aparelho desconhecido entra na rede ou quando a rede fica congestionada.
Também serve um painel web simples com o inventário.
"""

import base64
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SCAN = os.environ.get("SCAN_ARQUIVO", "/dados/scan.tsv")
ESTADO_DIR = os.environ.get("ESTADO_DIR", "/estado")
CONHECIDOS = os.path.join(ESTADO_DIR, "conhecidos.json")
APELIDOS = os.path.join(ESTADO_DIR, "apelidos.json")
SUGESTOES = os.environ.get("SUGESTOES_ARQUIVO", "/dados/sugestoes.tsv")

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
REDE = os.environ.get("REDE", "192.168.1")
LIMITE_GATEWAY = float(os.environ.get("LATENCIA_GATEWAY_MS", "50"))
LIMITE_INTERNET = float(os.environ.get("LATENCIA_INTERNET_MS", "200"))
METRICAS = ("gateway_ms", "gateway_avg_ms", "internet_ms", "internet_avg_ms")
LEITURAS_PARA_ALERTAR = int(os.environ.get("LEITURAS_PARA_ALERTAR", "3"))
INTERVALO = int(os.environ.get("INTERVALO_SEG", "30"))
PORTA_PAINEL = int(os.environ.get("PORTA_PAINEL", "8080"))

# O coletor grava tudo em UTC; a conversao acontece so na exibicao. Assim os
# dados ja gravados continuam validos e trocar de fuso e so mudar o TZ.
_TZ = os.environ.get("TZ", "America/Fortaleza")
try:
    FUSO = ZoneInfo(_TZ)
except Exception:  # imagem sem tzdata: melhor mostrar UTC do que quebrar
    FUSO, _TZ = timezone.utc, "UTC"
FUSO_NOME = _TZ.split("/")[-1].replace("_", " ")

API = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
_ultimo = {"scan": None, "alertas": []}

# O loop principal e o servidor web rodam em threads diferentes e os dois mexem
# no inventario (o loop registra aparelhos novos; o painel marca como vistos).
# Uma unica copia em memoria protegida por lock evita que um sobrescreva o outro.
TRAVA = threading.Lock()
_estado = {"inicializado": False, "dispositivos": {}, "congestao": {}}


def _svg_favicon(fundo, borda):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        f'<circle cx="16" cy="16" r="12" fill="{fundo}" '
        f'stroke="{borda}" stroke-width="6"/></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


FAVICON_OK = _svg_favicon("#0f1115", "#4ade80")
FAVICON_ALERTA = _svg_favicon("#ef4444", "#fca5a5")


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def agora():
    return datetime.now(timezone.utc)


def esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def hora_local(iso, segundos=False):
    """Formata um timestamp UTC do coletor no fuso configurado.

    Nao da para cortar a string: em Fortaleza (UTC-3) a virada de dia muda
    tambem a data — 02:53Z do dia 21 e 23:53 do dia 20.
    """
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso[:16].replace("T", " ")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(FUSO).strftime(
        "%Y-%m-%d %H:%M:%S" if segundos else "%Y-%m-%d %H:%M"
    )


def esc_attr(t):
    """Como esc(), mais as aspas — o texto vai dentro de um atributo HTML."""
    return esc(t).replace('"', "&quot;")


def enviar(texto):
    if not TOKEN or not CHAT_ID:
        print(f"[sem telegram] {texto}")
        return False
    dados = urllib.parse.urlencode(
        {"chat_id": CHAT_ID, "text": texto, "parse_mode": "HTML"}
    ).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(API, data=dados), timeout=15)
        return True
    except Exception as e:
        print(f"erro ao enviar para o Telegram: {e}", file=sys.stderr)
        return False


def normalizar_mac(mac):
    """O macOS imprime a tabela ARP sem o zero à esquerda (d:5e vira 0d:5e)."""
    partes = mac.lower().split(":")
    if len(partes) != 6:
        return None
    try:
        return ":".join(f"{int(p, 16):02x}" for p in partes)
    except ValueError:
        return None


def mac_privado(mac):
    """Bit 'localmente administrado': iPhone/Android com endereço WiFi privado."""
    return bool(int(mac.split(":")[0], 16) & 0x02)


def mac_multicast(mac):
    return bool(int(mac.split(":")[0], 16) & 0x01)


# --------------------------------------------------------------------------- #
# Leitura da varredura e do estado
# --------------------------------------------------------------------------- #
def ler_scan():
    try:
        with open(SCAN) as f:
            linhas = f.read().splitlines()
    except FileNotFoundError:
        return None

    scan = {"dispositivos": {}}
    scan.update({m: None for m in METRICAS})
    for linha in linhas:
        campos = linha.split("\t")
        chave = campos[0]
        if chave == "timestamp" and len(campos) > 1:
            scan["timestamp"] = campos[1]
        elif chave in METRICAS and len(campos) > 1:
            try:
                scan[chave] = float(campos[1])
            except ValueError:
                scan[chave] = None  # host não respondeu ao ping
        elif chave == "arp" and len(campos) > 2:
            ip, mac = campos[1], normalizar_mac(campos[2])
            if not mac or not ip.startswith(REDE + "."):
                continue
            if mac_multicast(mac):  # descarta broadcast e multicast
                continue
            scan["dispositivos"][mac] = ip
    return scan if "timestamp" in scan else None


def ler_sugestoes():
    """Sugestoes de nome geradas por scripts/sugerir-nomes.sh (mDNS + OUI)."""
    sug = {}
    try:
        with open(SUGESTOES) as f:
            for linha in f:
                campos = linha.rstrip("\n").split("\t")
                if len(campos) >= 2 and (mac := normalizar_mac(campos[0])):
                    sug[mac] = campos[1]
    except FileNotFoundError:
        pass
    return sug


def carregar_json(caminho, padrao):
    try:
        with open(caminho) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return padrao


def salvar_estado(estado):
    tmp = CONHECIDOS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(estado, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONHECIDOS)


def nome_de(mac, estado):
    apelidos = carregar_json(APELIDOS, {})
    return apelidos.get(mac) or estado["dispositivos"].get(mac, {}).get("apelido") or ""


def aplicar_sugestoes():
    """Nomeia de uma vez todos os aparelhos que ainda nao tem nome.

    Nunca sobrescreve um nome existente: quem voce ja nomeou fica intocado.
    """
    sug = ler_sugestoes()
    apelidos = carregar_json(APELIDOS, {})
    aplicados = 0
    for mac, nome in sug.items():
        if not apelidos.get(mac):
            apelidos[mac] = " ".join(str(nome).split())[:60]
            aplicados += 1
    if aplicados:
        tmp = APELIDOS + ".tmp"
        with open(tmp, "w") as f:
            json.dump(apelidos, f, indent=2, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, APELIDOS)
    return aplicados


def marcar_vistos():
    """Apaga o destaque de 'novo' de todos os aparelhos."""
    with TRAVA:
        for reg in _estado["dispositivos"].values():
            reg.pop("novo", None)
        salvar_estado(_estado)


def salvar_apelido(mac, nome):
    """Grava o apelido de um aparelho; nome vazio remove o apelido.

    Escrito pelo painel. O arquivo continua sendo texto simples e editavel na
    mao — o painel so evita ter que abrir JSON no terminal.
    """
    mac = normalizar_mac(str(mac))
    if not mac:
        return False
    nome = " ".join(str(nome).split())[:60]
    apelidos = carregar_json(APELIDOS, {})
    if nome:
        apelidos[mac] = nome
    else:
        apelidos.pop(mac, None)
    tmp = APELIDOS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(apelidos, f, indent=2, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, APELIDOS)  # troca atomica
    # Dar nome a um aparelho ja e reconhece-lo: nao faz sentido seguir piscando
    # alerta para algo que voce acabou de identificar.
    with TRAVA:
        if (reg := _estado["dispositivos"].get(mac)) and reg.pop("novo", None):
            salvar_estado(_estado)
    return True


# --------------------------------------------------------------------------- #
# Lógica de alerta
# --------------------------------------------------------------------------- #
def processar(scan, estado):
    alertas = []
    visto_em = scan["timestamp"]
    conhecidos = estado["dispositivos"]
    novos = []

    for mac, ip in scan["dispositivos"].items():
        registro = conhecidos.get(mac)
        if registro is None:
            conhecidos[mac] = {
                "primeiro_visto": visto_em,
                "ultimo_visto": visto_em,
                "ip": ip,
                "privado": mac_privado(mac),
                "apelido": "",
            }
            novos.append(mac)
        else:
            registro["ultimo_visto"] = visto_em
            registro["ip"] = ip

    if not estado.get("inicializado"):
        # Primeira execução: tudo que já está na rede vira a linha de base, senão
        # o usuário receberia uma dúzia de alertas de aparelhos que são dele.
        estado["inicializado"] = True
        alertas.append(
            f"📋 <b>Inventário inicial</b>\n{len(novos)} aparelhos já na rede foram "
            "registrados como conhecidos.\nDê nomes a eles no painel para que "
            "qualquer aparelho novo fique óbvio."
        )
    else:
        for mac in novos:
            conhecidos[mac]["novo"] = True  # acende o alerta na aba do navegador
            privado = " (endereço WiFi privado)" if mac_privado(mac) else ""
            alertas.append(
                "🔔 <b>Aparelho novo na sua rede</b>\n"
                f"MAC: <code>{esc(mac)}</code>{esc(privado)}\n"
                f"IP: <code>{esc(scan['dispositivos'][mac])}</code>\n"
                f"Visto em: {esc(hora_local(visto_em, True))}\n"
                "Se não for seu, troque a senha do WiFi."
            )

    alertas += avaliar_congestionamento(scan, estado)
    return alertas


def avaliar_congestionamento(scan, estado):
    """Só alerta depois de N leituras ruins seguidas, para ignorar picos isolados."""
    alertas = []
    for chave, limite, rotulo in (
        ("gateway_ms", LIMITE_GATEWAY, "WiFi/rede local"),
        ("internet_ms", LIMITE_INTERNET, "link da internet"),
    ):
        valor = scan.get(chave)
        contador = estado["congestao"].get(chave, 0)
        se_alertou = estado["congestao"].get(chave + "_alertado", False)

        if valor is not None and valor > limite:
            contador += 1
            if contador >= LEITURAS_PARA_ALERTAR and not se_alertou:
                alertas.append(
                    f"⚠️ <b>Rede congestionada</b> ({esc(rotulo)})\n"
                    f"Latência mínima em {valor:.0f} ms, acima do limite de "
                    f"{limite:.0f} ms, há {contador} leituras seguidas.\n"
                    f"{len(scan['dispositivos'])} aparelhos ativos agora. "
                    "Veja o painel para saber quem está na rede."
                )
                se_alertou = True
        else:
            if se_alertou:
                alertas.append(f"✅ Latência do {esc(rotulo)} voltou ao normal.")
            contador = 0
            se_alertou = False

        estado["congestao"][chave] = contador
        estado["congestao"][chave + "_alertado"] = se_alertou
    return alertas


def verificar_coletor(scan, estado):
    """O coletor roda no macOS e pode parar (Mac dormindo, launchd removido)."""
    parado = estado.get("coletor_parado", False)
    try:
        visto = datetime.fromisoformat(scan["timestamp"].replace("Z", "+00:00"))
    except (ValueError, KeyError):
        return []
    atrasado = agora() - visto > timedelta(minutes=10)
    if atrasado and not parado:
        estado["coletor_parado"] = True
        return [
            "🛑 <b>Coletor parado</b>\nA última varredura foi às "
            f"{esc(hora_local(scan['timestamp'], True))}. "
            "O Mac pode estar dormindo ou fora da rede."
        ]
    if not atrasado and parado:
        estado["coletor_parado"] = False
        return ["✅ Coletor voltou a funcionar."]
    return []


# --------------------------------------------------------------------------- #
# Painel web
# --------------------------------------------------------------------------- #
PAGINA = """<!doctype html><html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITULO__</title><link rel="icon" href="__FAVICON__"><style>
:root{color-scheme:light dark}
body{font-family:-apple-system,system-ui,sans-serif;margin:0;padding:2rem;
background:#0f1115;color:#e6e8ee}
h1{font-size:1.4rem;margin:0 0 .25rem}
.sub{color:#8b93a7;font-size:.85rem;margin-bottom:1.5rem}
.cards{display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1.5rem}
.card{background:#181b22;border:1px solid #262b36;border-radius:10px;
padding:1rem 1.25rem;min-width:150px}
.card .v{font-size:1.6rem;font-weight:600}
.card .l{color:#8b93a7;font-size:.75rem;text-transform:uppercase;letter-spacing:.05em}
.card .s{color:#8b93a7;font-size:.7rem;margin-top:.15rem}
.ok{color:#4ade80}.alto{color:#fbbf24}.ruim{color:#f87171}
table{width:100%;border-collapse:collapse;font-size:.9rem}
th{text-align:left;color:#8b93a7;font-weight:500;font-size:.75rem;
text-transform:uppercase;letter-spacing:.05em;padding:.5rem .75rem;
border-bottom:1px solid #262b36}
td{padding:.6rem .75rem;border-bottom:1px solid #1d212a}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.85em}
.tag{font-size:.7rem;padding:.15rem .45rem;border-radius:4px;
background:#262b36;color:#8b93a7}
input.nome{background:transparent;border:1px solid transparent;border-radius:6px;
color:#e6e8ee;font:inherit;padding:.25rem .4rem;width:13rem;transition:border-color .15s}
input.nome:hover{border-color:#262b36}
input.nome:focus{border-color:#4a5568;background:#181b22;outline:none}
input.nome::placeholder{color:#fbbf24}
input.nome.tem-sug::placeholder{color:#8ab4f8;font-style:italic}
input.nome.salvo{border-color:#4ade80}
input.nome.falhou{border-color:#f87171}
button.aplicar{font:inherit;font-size:.8rem;background:#1e2530;
border:1px solid #3a4657;color:#8ab4f8;border-radius:8px;padding:.45rem .8rem;
cursor:pointer;margin-bottom:1rem}
button.aplicar:hover{background:#26303d}
button.aplicar:disabled{opacity:.5;cursor:default}
button.aplicar.alerta{border-color:#ef4444;color:#fca5a5;background:#2a1618}
button.aplicar.alerta:hover{background:#3a1d20}
tr.novo{background:#2a1618}
tr.novo td:first-child{box-shadow:inset 3px 0 0 #ef4444}
.tag.novo{background:#ef4444;color:#fff;font-weight:600}
th[data-ord]{cursor:pointer;user-select:none}
th[data-ord]:hover{color:#e6e8ee}
th.asc::after{content:" ↑";color:#8ab4f8}
th.desc::after{content:" ↓";color:#8ab4f8}
.rodape{margin-top:2rem;color:#8b93a7;font-size:.8rem;line-height:1.6}
</style></head><body>
<h1>Sentinela</h1><div class="sub">Rede __REDE__.0/24 · última varredura __QUANDO__</div>
<div class="cards">__CARDS__</div>
__AVISO__
__APLICAR__
<table><thead><tr><th data-ord="nome">Aparelho</th><th data-ord="ip">IP</th>
<th data-ord="texto">MAC</th><th data-ord="texto">Primeiro visto</th>
<th data-ord="texto">Último visto</th></tr></thead><tbody>__LINHAS__</tbody></table>
<div class="rodape">__RODAPE__</div>
<script>
(function () {
  function salvar(inp) {
    inp.classList.remove('salvo', 'falhou');
    fetch('/apelido', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mac: inp.dataset.mac, nome: inp.value })
    })
      .then(function (r) { return r.json(); })
      .then(function (d) { marcar(inp, d.ok ? 'salvo' : 'falhou'); })
      .catch(function () { marcar(inp, 'falhou'); });
  }
  function marcar(inp, classe) {
    inp.classList.add(classe);
    setTimeout(function () { inp.classList.remove(classe); }, 1500);
  }
  document.addEventListener('change', function (e) {
    if (e.target.classList.contains('nome')) salvar(e.target);
  });
  var vistos = document.getElementById('vistos');
  if (vistos) {
    vistos.addEventListener('click', function () {
      vistos.disabled = true;
      fetch('/marcar-vistos', { method: 'POST' })
        .then(function () { location.reload(); })
        .catch(function () { vistos.disabled = false; });
    });
  }

  var botao = document.getElementById('aplicar');
  if (botao) {
    botao.addEventListener('click', function () {
      botao.disabled = true;
      botao.textContent = 'Aplicando...';
      fetch('/aplicar-sugestoes', { method: 'POST' })
        .then(function (r) { return r.json(); })
        .then(function () { location.reload(); })
        .catch(function () {
          botao.disabled = false;
          botao.textContent = 'Falhou — tentar de novo';
        });
    });
  }
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && e.target.classList.contains('nome')) e.target.blur();
  });
  // --- ordenacao por coluna ------------------------------------------------
  var CHAVE = 'sentinela.ordem';

  function valor(tr, tipo, idx) {
    var td = tr.children[idx];
    if (!td) return '';
    if (tipo === 'nome') {
      var inp = td.querySelector('input.nome');
      // Lemos o value do campo, nao o texto da celula: o nome mora num input.
      // Sem nome vai para o fim, senao a lista comeca com dezenas de vazios.
      return (inp ? inp.value.trim().toLowerCase() : '') || '\uffff';
    }
    var txt = td.textContent.trim();
    if (tipo === 'ip') {
      var p = txt.split('.');
      // Zero a esquerda para o texto ordenar como numero: sem isso .107 vem
      // antes de .9.
      if (p.length !== 4) return '\uffff';
      return p.map(function (n) { return ('00' + n).slice(-3); }).join('.');
    }
    return txt.toLowerCase();
  }

  function marcar(idx, dir) {
    document.querySelectorAll('thead th').forEach(function (th) {
      th.classList.remove('asc', 'desc');
    });
    var th = document.querySelectorAll('thead th')[idx];
    if (th) th.classList.add(dir === 1 ? 'asc' : 'desc');
  }

  function ordenar(idx, tipo, dir) {
    var tb = document.querySelector('tbody');
    if (!tb) return;
    Array.prototype.slice.call(tb.children)
      .sort(function (a, b) {
        var va = valor(a, tipo, idx), vb = valor(b, tipo, idx);
        return va < vb ? -dir : va > vb ? dir : 0;
      })
      .forEach(function (tr) { tb.appendChild(tr); });
    marcar(idx, dir);
  }

  function guardada() {
    try { return JSON.parse(localStorage.getItem(CHAVE)); } catch (e) { return null; }
  }

  document.querySelectorAll('th[data-ord]').forEach(function (th) {
    th.addEventListener('click', function () {
      var idx = Array.prototype.indexOf.call(th.parentNode.children, th);
      var atual = guardada();
      var dir = (atual && atual.idx === idx && atual.dir === 1) ? -1 : 1;
      var ordem = { idx: idx, tipo: th.dataset.ord, dir: dir };
      try { localStorage.setItem(CHAVE, JSON.stringify(ordem)); } catch (e) {}
      ordenar(idx, ordem.tipo, dir);
    });
  });

  // Reaplica a ordem escolhida depois da recarga automatica, senao ela se
  // perderia a cada 30 segundos.
  var inicial = guardada();
  if (inicial) ordenar(inicial.idx, inicial.tipo, inicial.dir);

  // Recarrega sozinho, mas nunca enquanto voce esta digitando um nome.
  setInterval(function () {
    var a = document.activeElement;
    if (a && a.classList && a.classList.contains('nome')) return;
    location.reload();
  }, 30000);
})();
</script>
</body></html>"""


AGUARDANDO = """<!doctype html><html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="15"><title>Sentinela</title><style>
body{font-family:-apple-system,system-ui,sans-serif;background:#0f1115;color:#e6e8ee;
margin:0;padding:2rem;line-height:1.6}
h1{font-size:1.4rem;margin:0 0 .5rem}
p{color:#8b93a7;max-width:46rem}
pre{background:#181b22;border:1px solid #262b36;border-radius:8px;padding:1rem;
overflow-x:auto;color:#e6e8ee;font-size:.85rem}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
b{color:#e6e8ee}
</style></head><body>
<h1>Aguardando a primeira varredura</h1>
<p>O container est&aacute; no ar, mas ainda n&atilde;o existe nenhuma varredura para
mostrar. O <b>coletor roda fora do Docker</b>, direto no macOS &mdash; de dentro de
um container a interface de rede do Mac n&atilde;o existe. Se voc&ecirc; s&oacute;
rodou <code>docker compose up</code>, falta instalar o coletor:</p>
<pre>cd ~/sentinela
./coletor/instalar.sh $(route get 1.1.1.1 | awk '/gateway:/{split($2,a,"."); print a[1]"."a[2]"."a[3]}')</pre>
<p>O comando acima detecta a faixa da sua rede sozinho. Para conferir se o agente
ficou registrado:</p>
<pre>launchctl list | grep sentinela</pre>
<p>Esta p&aacute;gina recarrega sozinha a cada 15 segundos.</p>
</body></html>"""


def render():
    scan = _ultimo["scan"]
    if not scan:
        # Sem scan.tsv o container nao tem o que mostrar. O erro quase sempre e
        # o coletor nativo nao ter sido instalado, entao explicamos o que fazer
        # em vez de so dizer "aguardando".
        return AGUARDANDO

    with TRAVA:  # copia para montar a pagina sem segurar o lock durante o render
        estado = {"dispositivos": {m: dict(r)
                                   for m, r in _estado["dispositivos"].items()}}
    apelidos = carregar_json(APELIDOS, {})
    sugestoes = ler_sugestoes()
    ativos = scan["dispositivos"]

    def card(rotulo, valor, media, limite):
        """O número grande é o mínimo, que é a métrica estável; a média fica de
        apoio porque no WiFi ela oscila mesmo com a rede parada."""
        if valor is None:
            return (f'<div class="card"><div class="l">{rotulo}</div>'
                    f'<div class="v ruim">—</div>'
                    f'<div class="s">sem resposta</div></div>')
        classe = "ok" if valor <= limite else ("alto" if valor <= limite * 2 else "ruim")
        apoio = f"média {media:.0f} ms" if media is not None else "&nbsp;"
        return (f'<div class="card"><div class="l">{rotulo}</div>'
                f'<div class="v {classe}">{valor:.0f}'
                f'<span style="font-size:.9rem"> ms</span></div>'
                f'<div class="s">{apoio}</div></div>')

    cards = "".join([
        f'<div class="card"><div class="l">Aparelhos ativos</div>'
        f'<div class="v">{len(ativos)}</div>'
        f'<div class="s">na rede agora</div></div>',
        card("Gateway (mín.)", scan.get("gateway_ms"),
             scan.get("gateway_avg_ms"), LIMITE_GATEWAY),
        card("Internet (mín.)", scan.get("internet_ms"),
             scan.get("internet_avg_ms"), LIMITE_INTERNET),
        f'<div class="card"><div class="l">Já conhecidos</div>'
        f'<div class="v">{len(estado["dispositivos"])}</div></div>',
    ])

    linhas = []
    registros = sorted(
        estado["dispositivos"].items(),
        key=lambda kv: (kv[0] not in ativos, kv[1].get("ultimo_visto", "")),
    )
    for mac, r in registros:
        nome = apelidos.get(mac) or r.get("apelido") or ""
        # Aparelho sem nome mostra a sugestao como texto do campo vazio. Fica
        # em azul italico para deixar claro que e um palpite, nao um nome dado.
        sugestao = "" if nome else sugestoes.get(mac, "")
        rotulo = (
            f'<input class="nome{" tem-sug" if sugestao else ""}" '
            f'data-mac="{esc_attr(mac)}" value="{esc_attr(nome)}" '
            f'placeholder="{esc_attr(sugestao or "sem nome")}" '
            f'maxlength="60" spellcheck="false">'
        )
        tags = []
        if r.get("novo"):
            tags.append('<span class="tag novo">NOVO</span>')
        if mac in ativos:
            tags.append('<span class="tag" style="color:#4ade80">ativo</span>')
        if r.get("privado"):
            tags.append('<span class="tag">MAC privado</span>')
        linhas.append(
            ('<tr class="novo">' if r.get("novo") else "<tr>")
            + f"<td>{rotulo} {' '.join(tags)}</td>"
            f"<td><code>{esc(ativos.get(mac, r.get('ip', '—')))}</code></td>"
            f"<td><code>{esc(mac)}</code></td>"
            f"<td>{esc(hora_local(r.get('primeiro_visto', '')))}</td>"
            f"<td>{esc(hora_local(r.get('ultimo_visto', '')))}</td></tr>"
        )

    # Quantos aparelhos ainda sem nome tem uma sugestao esperando.
    # Conta exatamente o que aplicar_sugestoes() vai fazer, inclusive sugestoes
    # de aparelhos ainda fora do inventario (mDNS acha impressora dormindo, que
    # nao aparece na tabela ARP) — senao o botao prometeria um numero e faria outro.
    pendentes = sum(1 for m in sugestoes if not apelidos.get(m))
    # Aparelhos que apareceram depois da linha de base e que voce ainda nao viu.
    novos = sum(1 for r in estado["dispositivos"].values() if r.get("novo"))
    titulo = f"\U0001F534 ({novos}) Sentinela" if novos else "Sentinela"
    favicon = FAVICON_ALERTA if novos else FAVICON_OK
    plural = "" if novos == 1 else "s"
    aviso = (
        f'<button class="aplicar alerta" id="vistos">\U0001F534 {novos} '
        f'aparelho{plural} novo{plural} na rede — marcar como visto{plural}</button>'
    ) if novos else ""

    aplicar = (
        f'<button class="aplicar" id="aplicar">Aplicar {pendentes} '
        f'{"sugestão" if pendentes == 1 else "sugestões"} aos aparelhos sem nome'
        f'</button>'
    ) if pendentes else ""

    rodape = (
        "Clique num cabeçalho da tabela para ordenar por aquela coluna. "
        "Clique no nome de um aparelho para renomeá-lo: salva sozinho ao sair "
        "do campo ou apertar Enter, e a borda pisca verde confirmando. Deixe em "
        "branco para voltar a “sem nome”. O texto azul em itálico é uma "
        "sugestão, ainda não salva: use o botão acima da tabela para aceitar "
        "todas de uma vez. Para gerá-las, rode "
        "<code>./scripts/sugerir-nomes.sh</code>. "
        "Aparelhos com <b>MAC privado</b> usam endereço aleatório do iOS/Android — "
        "eles podem reaparecer como novos se o aparelho rotacionar o endereço."
    )

    return (PAGINA
            .replace("__REDE__", esc(REDE))
            .replace("__QUANDO__",
                     esc(f'{hora_local(scan["timestamp"], True)} ({FUSO_NOME})'))
            .replace("__AVISO__", aviso)
            .replace("__TITULO__", titulo)
            .replace("__FAVICON__", favicon)
            .replace("__APLICAR__", aplicar)
            .replace("__CARDS__", cards)
            .replace("__LINHAS__", "".join(linhas))
            .replace("__RODAPE__", rodape))


class Painel(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        corpo = render().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_POST(self):
        if self.path == "/marcar-vistos":
            marcar_vistos()
            corpo = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
            return
        if self.path == "/aplicar-sugestoes":
            corpo = json.dumps({"ok": True, "aplicados": aplicar_sugestoes()}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
            return
        if self.path != "/apelido":
            self.send_error(404)
            return
        try:
            tam = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            tam = 0
        if not 0 < tam <= 4096:
            self.send_error(400)
            return
        try:
            dados = json.loads(self.rfile.read(tam))
            ok = salvar_apelido(dados.get("mac", ""), dados.get("nome", ""))
        except (ValueError, OSError, AttributeError):
            ok = False
        corpo = json.dumps({"ok": ok}).encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *args):
        pass  # não poluir o log do container com cada refresh do painel


def servir_painel():
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("0.0.0.0", PORTA_PAINEL), Painel) as httpd:
        httpd.serve_forever()


# --------------------------------------------------------------------------- #
def main():
    os.makedirs(ESTADO_DIR, exist_ok=True)
    threading.Thread(target=servir_painel, daemon=True).start()
    print(f"painel em http://localhost:{PORTA_PAINEL}")

    _estado.update(carregar_json(CONHECIDOS, _estado))
    _estado.setdefault("congestao", {})
    _estado.setdefault("dispositivos", {})
    ultimo_timestamp = None

    while True:
        scan = ler_scan()
        if scan:
            _ultimo["scan"] = scan
            if scan["timestamp"] != ultimo_timestamp:
                ultimo_timestamp = scan["timestamp"]
                # Coleta os alertas com o lock e envia fora dele: enviar() faz
                # rede e prenderia o painel por ate 15s por mensagem.
                with TRAVA:
                    alertas = (processar(scan, _estado)
                               + verificar_coletor(scan, _estado))
                    salvar_estado(_estado)
                for alerta in alertas:
                    enviar(alerta)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()
