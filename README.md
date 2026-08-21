# Sentinela — monitoramento e alerta de intrusão para rede doméstica

Stack em Docker que vigia a rede e avisa no Telegram quando algo estranho acontece:

| Serviço | O que faz | Acesso |
|---|---|---|
| **Suricata** | IDS: detecta força bruta, port scan, exploits, malware se comunicando | grava alertas em `dados/suricata/logs/eve.json` |
| **EveBox** | Painel web dos alertas do Suricata | `http://IP-DO-SERVIDOR:5636` |
| **ntopng** | Tráfego em tempo real por dispositivo — mostra quem está sobrecarregando a rede | `http://IP-DO-SERVIDOR:3000` |
| **alerta-telegram** | Lê o `eve.json` e envia os alertas relevantes para o seu Telegram | — |

Feito para rodar **num servidor/mini-PC Linux** ligado à rede que você quer vigiar.
Docker no macOS/Windows roda dentro de VM e não enxerga o tráfego da rede local.

## Instalação

### 1. Copie o projeto para o servidor

```bash
scp -r sentinela usuario@IP-DO-SERVIDOR:~/
```

### 2. Descubra a interface de rede do servidor

No servidor:

```bash
ip route get 1.1.1.1
```

O nome depois de `dev` é a interface (ex.: `eth0`, `enp3s0`, `wlan0`).

### 3. Crie o bot do Telegram

1. No Telegram, fale com o **@BotFather** → `/newbot` → guarde o **token**.
2. Envie qualquer mensagem para o seu bot novo.
3. Abra `https://api.telegram.org/bot<SEU_TOKEN>/getUpdates` no navegador e copie o
   `"chat":{"id":...}` — esse número é o **chat id**.

### 4. Configure e suba

No servidor, dentro da pasta do projeto:

```bash
cp .env.example .env
```

Edite o `.env` com a interface, o token e o chat id. Depois:

```bash
docker compose up -d --build
```

Você deve receber no Telegram: *"✅ Sentinela iniciado"*.

### 5. Baixe as regras de detecção (primeira vez)

A imagem do Suricata não vem com as regras mais recentes. Rode:

```bash
./scripts/atualizar-regras.sh
```

Repita semanalmente — ou deixe no cron do servidor (`crontab -e`):

```
0 4 * * 1 cd $HOME/sentinela && ./scripts/atualizar-regras.sh >> dados/atualizacao.log 2>&1
```

## Testando se está funcionando

No próprio servidor, dispare um alerta de teste inofensivo:

```bash
curl http://testmynids.org/uid/index.html
```

Em alguns segundos deve chegar no Telegram o alerta
**"GPL ATTACK_RESPONSE id check returned root"** — e ele também aparece no EveBox.

No ntopng, o primeiro login é `admin` / `admin` (ele obriga a trocar a senha).

## O que ele enxerga (importante)

Numa rede com switch comum, cada máquina só vê o próprio tráfego. Sem espelhamento
no roteador, o Sentinela detecta:

- qualquer ataque **contra o servidor** (força bruta SSH, varreduras, exploits);
- varreduras de rede que tocam o servidor (a maioria dos scans varre a rede toda);
- tráfego broadcast/multicast e descoberta de dispositivos;
- todo o tráfego de serviços que rodam no servidor (inclusive expostos à internet).

Para enxergar **100 % da rede** (cada celular, TV, etc.), o próximo passo é:

1. **Port mirroring**: se o seu roteador/switch suportar, espelhe a porta WAN/LAN
   para a porta onde o servidor está ligado — Suricata e ntopng passam a ver tudo
   sem mudar nada na stack.
2. **Gateway inteligente**: trocar o roteador da operadora por um com
   OpenWrt/OPNsense e espelhar (ou rodar o IDS) direto no gateway.

## Segurança da própria stack

- O EveBox está **sem autenticação** e o ntopng com senha simples: são painéis para
  uso dentro da rede local. **Não abra as portas 5636 e 3000 para a internet**
  (não faça port-forward delas no roteador).
- Se você expõe serviços à internet (SSH, web), um bom complemento é o
  **CrowdSec**, que além de detectar força bruta **bloqueia** o IP atacante.

## Manutenção

O `eve.json` cresce sem limite. Crie `/etc/logrotate.d/sentinela` no servidor:

```
/home/SEU_USUARIO/sentinela/dados/suricata/logs/eve.json {
    weekly
    rotate 3
    copytruncate
    compress
    missingok
}
```

(EveBox e o alertador já lidam com o truncamento do arquivo.)

## Ajustes do alerta no Telegram (no `.env`)

- `SEVERIDADE_MAXIMA`: `1` só o crítico, `2` (padrão) crítico + médio, `3` tudo.
- `JANELA_DEDUP_SEG`: o mesmo alerta do mesmo IP não repete dentro dessa janela.
- `MAX_MSG_POR_MIN`: acima disso os alertas viram um resumo agrupado.
