#!/usr/bin/env python3
"""Sentinela: segue o eve.json do Suricata e envia os alertas para o Telegram."""

import json
import os
import sys
import time
import urllib.parse
import urllib.request

EVE_JSON = os.environ.get("EVE_JSON", "/var/log/suricata/eve.json")
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
SEVERIDADE_MAXIMA = int(os.environ.get("SEVERIDADE_MAXIMA", "2"))
JANELA_DEDUP_SEG = int(os.environ.get("JANELA_DEDUP_SEG", "900"))
MAX_MSG_POR_MIN = int(os.environ.get("MAX_MSG_POR_MIN", "10"))

API = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
EMOJI = {1: "🚨", 2: "⚠️", 3: "ℹ️"}


def esc(texto):
    return str(texto).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def enviar(texto):
    dados = urllib.parse.urlencode(
        {"chat_id": CHAT_ID, "text": texto, "parse_mode": "HTML"}
    ).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(API, data=dados), timeout=15)
        return True
    except Exception as e:
        print(f"erro ao enviar para o Telegram: {e}", file=sys.stderr)
        return False


def formatar(evento):
    alerta = evento.get("alert", {})
    sev = alerta.get("severity", 3)
    src = f"{evento.get('src_ip', '?')}:{evento.get('src_port', '')}".rstrip(":")
    dst = f"{evento.get('dest_ip', '?')}:{evento.get('dest_port', '')}".rstrip(":")
    horario = evento.get("timestamp", "")[:19].replace("T", " ")
    return "\n".join(
        [
            f"{EMOJI.get(sev, 'ℹ️')} <b>{esc(alerta.get('signature', 'alerta sem nome'))}</b>",
            f"Categoria: {esc(alerta.get('category') or '—')}",
            f"Origem: <code>{esc(src)}</code>",
            f"Destino: <code>{esc(dst)}</code>",
            f"Severidade: {sev} · Protocolo: {esc(evento.get('proto', '?'))}",
            f"Horário: {esc(horario)}",
        ]
    )


def seguir(caminho):
    """Segue o arquivo como `tail -F`, sobrevivendo a rotação e truncamento."""
    while not os.path.exists(caminho):
        print(f"aguardando {caminho} ser criado pelo Suricata...")
        time.sleep(5)
    arq = open(caminho, "r", errors="replace")
    arq.seek(0, os.SEEK_END)
    inode = os.fstat(arq.fileno()).st_ino
    while True:
        linha = arq.readline()
        if linha:
            yield linha
            continue
        time.sleep(1)
        try:
            st = os.stat(caminho)
            if st.st_ino != inode or st.st_size < arq.tell():
                arq.close()
                arq = open(caminho, "r", errors="replace")
                inode = os.fstat(arq.fileno()).st_ino
        except FileNotFoundError:
            pass


def main():
    if not TOKEN or not CHAT_ID:
        sys.exit("defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no .env")
    enviar("✅ Sentinela iniciado — monitorando os alertas do Suricata.")

    ultimo_envio = {}  # (signature_id, src_ip) -> instante da última mensagem enviada
    suprimidos = {}  # (signature_id, src_ip) -> repetições caladas pela janela de dedup
    minuto_atual = 0
    enviados_no_minuto = 0
    agrupados = 0

    for linha in seguir(EVE_JSON):
        try:
            evento = json.loads(linha)
        except ValueError:
            continue
        if evento.get("event_type") != "alert":
            continue
        alerta = evento.get("alert", {})
        if alerta.get("severity", 3) > SEVERIDADE_MAXIMA:
            continue

        agora = time.time()
        chave = (alerta.get("signature_id"), evento.get("src_ip"))
        if agora - ultimo_envio.get(chave, 0) < JANELA_DEDUP_SEG:
            suprimidos[chave] = suprimidos.get(chave, 0) + 1
            continue

        minuto = int(agora // 60)
        if minuto != minuto_atual:
            if agrupados:
                enviar(
                    f"⚠️ …e mais {agrupados} alertas agrupados no último minuto. "
                    "Detalhes no EveBox."
                )
            minuto_atual = minuto
            enviados_no_minuto = 0
            agrupados = 0
        if enviados_no_minuto >= MAX_MSG_POR_MIN:
            agrupados += 1
            continue

        texto = formatar(evento)
        repeticoes = suprimidos.pop(chave, 0)
        if repeticoes:
            texto += f"\n(repetido {repeticoes}× desde o último aviso)"
        if enviar(texto):
            ultimo_envio[chave] = agora
            enviados_no_minuto += 1


if __name__ == "__main__":
    main()
