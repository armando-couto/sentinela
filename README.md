# Sentinela — vigia de rede WiFi para macOS

Avisa no Telegram quando **um aparelho desconhecido entra na sua rede** e quando
**a rede fica congestionada**, com um painel web do inventário de aparelhos.

![modo](https://img.shields.io/badge/modo-Mac%20%2B%20WiFi-blue)

## Por que não é um IDS tradicional

A primeira versão deste projeto usava Suricata + ntopng farejando pacotes. **Isso
não funciona num Mac por WiFi**, por dois motivos independentes que foram
verificados nesta máquina:

1. **Docker no Mac não enxerga a sua rede.** O Docker Desktop roda os containers
   dentro de uma VM Linux com NAT. Um container com `network_mode: host` vê a
   interface da VM (`eth0`, 192.168.65.x), não o WiFi do Mac (`en0`, 192.168.1.x).
   O Suricata farejaria o tráfego dos próprios containers.
2. **WiFi não é como cabo.** Em modo normal a placa só recebe o que é endereçado
   a ela. Ver o tráfego dos outros exigiria *monitor mode*, que desconecta o Mac
   da rede enquanto roda, entrega pacotes cifrados (WPA2/WPA3) e escuta um canal
   por vez. O utilitário `airport` que fazia isso foi removido do macOS.

Então o Sentinela troca monitoramento **passivo** (farejar pacotes) por
monitoramento **ativo** (varrer a rede). O que muda na prática:

| Detecta | Não detecta |
|---|---|
| Aparelho novo/desconhecido na rede | Exploit ou malware dentro do pacote |
| Rede congestionada (WiFi e link da operadora) | Consumo de banda por aparelho |
| Coletor parado / Mac fora da rede | Ataque contra outro aparelho da rede |

Para IDS de verdade, veja [a seção do Raspberry Pi](#quando-quiser-ids-de-verdade).

## Como funciona

```
   macOS (nativo, launchd, a cada 2 min)          Docker
   ┌──────────────────────────────┐        ┌──────────────────────┐
   │ coletor/scan.sh              │        │ vigia                │
   │  · mede latência (antes!)    │ ─────► │  · compara com o     │
   │  · varre 192.168.1.0/24      │  TSV   │    inventário        │
   │  · lê a tabela ARP           │        │  · alerta no Telegram│
   └──────────────────────────────┘        │  · painel :8080      │
                                            └──────────────────────┘
```

O coletor **precisa** ser nativo — é a única parte que enxerga o WiFi. Ele é
propositalmente pequeno (uns 40 linhas de bash) para ser fácil de auditar, já que
roda fora do container.

**Por que varrer em vez de só ler o ARP:** a tabela ARP passiva do Mac tinha 13
aparelhos; depois da varredura, 40. Aparelhos que ignoram ping ainda precisam
responder ao ARP, então a varredura revela quase tudo que está na rede.

## Instalação

### 1. Bot do Telegram

1. Fale com o **@BotFather** → `/newbot` → guarde o **token**.
2. `cp .env.example .env` e preencha o `TELEGRAM_BOT_TOKEN`.
3. Rode o atalho e, com ele esperando, mande uma mensagem para o seu bot:

```bash
./scripts/pegar-chat-id.sh
```

Ele mostra o link direto do seu bot, aguarda a mensagem chegar, grava o chat id
no `.env` (com backup em `.env.bak`) e manda uma mensagem de teste para confirmar.

> **Se o `getUpdates` devolve `{"ok":true,"result":[]}`:** é porque nenhuma
> mensagem chegou ao bot. Duas pegadinhas comuns:
> - **Apertar START uma vez, semanas atrás, não vale.** O Telegram descarta
>   updates não lidos depois de 24 h, e o botão START só aparece na primeira vez.
>   Mande uma mensagem de texto **agora**.
> - **Procurar o bot pelo nome pode abrir o bot de outra pessoa.** Use o link
>   direto `https://t.me/<usuario-do-seu-bot>`, que o script imprime para você.

### 2. Confira a rede e o fuso

Os horários do painel e dos alertas usam o `TZ` do `.env`, já em
`America/Fortaleza`. O coletor grava sempre em UTC e a conversão acontece só na
exibição, então trocar de fuso não invalida o histórico já coletado.

O `REDE=192.168.1` no `.env` já está certo para esta rede. Se mudar de rede,
descubra a faixa com `route get 1.1.1.1`.

### 3. Instale o coletor nativo

```bash
./coletor/instalar.sh 192.168.1
```

Isso cria um agente do launchd que roda a varredura a cada 2 minutos, inclusive
depois de reiniciar o Mac. O script espera a primeira varredura e mostra quantos
aparelhos achou.

### 4. Suba o vigia

```bash
docker compose up -d --build
```

Você recebe no Telegram o **inventário inicial** — todos os aparelhos que já
estão na rede entram como conhecidos, senão você tomaria dezenas de alertas de
aparelhos que são seus. Dali em diante, só o que for **novo** gera alerta.

Painel: **http://localhost:8080**

### 5. Dê nome aos aparelhos

Esse é o passo que faz o sistema valer a pena: aparelho sem nome no painel é
aparelho que você não sabe o que é.

**Clique num cabeçalho da tabela para ordenar** por aquela coluna; clicar de
novo inverte. A ordem escolhida fica guardada e sobrevive à recarga automática
do painel. O IP é ordenado como número, então `.9` vem antes de `.107`, e os
aparelhos sem nome vão para o fim quando você ordena por nome.

**Clique no nome direto no painel e digite.** Ele salva sozinho quando você sai
do campo ou aperta Enter, e a borda pisca verde confirmando. Para tirar um nome,
apague o texto e saia do campo.

Os nomes ficam em `dados/vigia/apelidos.json`, que continua sendo um arquivo
comum — dá para editar na mão se preferir:

```json
{
  "b0:19:21:28:45:54": "Roteador Archer AX73",
  "e8:68:e7:5f:4d:ce": "iPhone do Armando"
}
```

#### Sugestões automáticas de nome

Com dezenas de aparelhos de IoT, descobrir o que é cada MAC na mão é inviável.
Rode:

```bash
./scripts/sugerir-nomes.sh
```

Leva cerca de um minuto e cruza duas fontes:

- **mDNS/Bonjour** — muitos aparelhos anunciam o próprio nome na rede. É a melhor
  fonte, porque vem do aparelho: nesta rede ele achou a TV
  (`[LG] webOS TV UQ8050PSB`), a impressora (`EPSON L120 Series`), três
  `SpotifyConnect` e um `HIKVISION`.
- **Base OUI do IEEE** — os 3 primeiros bytes do MAC identificam o fabricante.
  Cobre o resto, principalmente IoT barato que não fala mDNS.

No painel, a sugestão aparece **dentro do campo vazio**, em azul itálico — é um
palpite, ainda não um nome salvo. Um botão acima da tabela aceita **todas de uma
vez**; aparelhos que você já nomeou nunca são sobrescritos. O nome continua
editável, então `Tuya Smart` vira `Lâmpada da sala` quando você descobrir qual é
qual.

A consulta é **toda local** — a base do IEEE é baixada uma vez para
`dados/oui.csv` (3,8 MB, renovada a cada 30 dias) e nenhum MAC seu sai da rede.

Rode de novo quando adicionar aparelhos. Para os que continuarem genéricos,
desligue o aparelho na tomada e veja qual sai do painel na próxima varredura.

**O que esta rede tem hoje**, pelo fabricante: 16 Tuya Smart (tomadas e lâmpadas),
7 Intelbras (câmeras/alarme), 4 Amazon (Echo), 3 Espressif (ESP32/ESP8266,
tipicamente Sonoff ou projetos DIY), além da TV LG, do Nintendo, da impressora e
do roteador. Os 4 restantes usam MAC privado — são celulares.

## Alerta na aba do navegador

Quando um aparelho desconhecido entra na rede, o painel avisa sem você precisar
estar olhando para ele:

- o **favicon fica vermelho** e o título da aba vira `🔴 (2) Sentinela`, então dá
  para deixar a aba aberta ao fundo e perceber pelo canto do olho;
- a linha do aparelho fica destacada em vermelho com a etiqueta **NOVO**;
- aparece um botão no topo com a contagem.

Para apagar o alerta, use o botão **marcar como visto** — ou simplesmente **dê um
nome ao aparelho**, que já conta como reconhecê-lo.

Só conta como novo o que apareceu **depois** do inventário inicial: os aparelhos
que já estavam na rede quando você instalou nunca disparam o alerta.

Com muitos aparelhos, ordene por **Primeiro visto** (decrescente) para trazer o
recém-chegado para o topo da tabela.

## Ajuste dos alertas

Os limites no `.env` são comparados contra a latência **mínima**, não a média. Foi
uma decisão medida: nesta rede em repouso, o mínimo do gateway ficou estável entre
2,9 e 4,1 ms enquanto a média pulou de 5 a 19 ms por causa de power-save do WiFi.
Alertar pela média daria alarme falso o tempo todo.

| Variável | Padrão | Piso medido nesta rede |
|---|---|---|
| `LATENCIA_GATEWAY_MS` | 50 | ~3 ms |
| `LATENCIA_INTERNET_MS` | 200 | ~58 ms |
| `LEITURAS_PARA_ALERTAR` | 3 | ≈ 6 min de rede ruim de verdade |

> **Atenção:** o `.env` que já está nesta máquina tem os valores antigos
> (`80` e `250`), copiados antes da calibração. Eles funcionam, só são menos
> sensíveis. Para usar os calibrados:
> ```bash
> sed -i '' -e 's/^LATENCIA_GATEWAY_MS=.*/LATENCIA_GATEWAY_MS=50/' -e 's/^LATENCIA_INTERNET_MS=.*/LATENCIA_INTERNET_MS=200/' .env && docker compose up -d
> ```

## Verificando que está funcionando

Simule um aparelho desconhecido injetando um MAC falso na varredura:

```bash
sed "s/^timestamp\t.*/timestamp\t$(date -u +%Y-%m-%dT%H:%M:%SZ)/" dados/rede/scan.tsv > /tmp/s.tsv && printf 'arp\t192.168.1.66\t00:11:22:33:44:55\n' >> /tmp/s.tsv && cp /tmp/s.tsv dados/rede/scan.tsv
```

Em até 30 segundos chega o alerta **"Aparelho novo na sua rede"**. Para desfazer,
apague o MAC falso de `dados/vigia/conhecidos.json` e espere a próxima varredura.

Estado do coletor:

```bash
launchctl list | grep sentinela
```

## Problemas comuns

### `error getting credentials` / `keychain cannot be accessed`

```
failed to solve: error getting credentials - err: exit status 1,
out: `keychain cannot be accessed because the current session does not allow user interaction`
```

Acontece ao rodar `docker compose up` por SSH num Mac. As imagens usadas aqui são
**públicas** e não precisam de credencial, mas o Docker consulta o chaveiro antes
de puxar e, sem sessão gráfica, não consegue destravá-lo.

Solução que não mexe em credencial nenhuma (vale para a sessão atual):

```bash
security -v unlock-keychain ~/Library/Keychains/login.keychain-db
```

Se a máquina **não** puxa imagens privadas, dá para resolver de vez removendo o
helper de credencial — mas aí será preciso refazer `docker login` nos registries
privados (ECR, por exemplo):

```bash
cp ~/.docker/config.json ~/.docker/config.json.bak && python3 -c "
import json, pathlib
p = pathlib.Path.home() / '.docker/config.json'
c = json.loads(p.read_text())
c.pop('credsStore', None)
c.get('auths', {}).pop('https://index.docker.io/v1/', None)
p.write_text(json.dumps(c, indent=2))
print('credsStore removido; backup em config.json.bak')"
```

### O coletor não inicia numa máquina acessada por SSH

O launchd tem domínios diferentes: `gui/` exige sessão gráfica ativa e `user/`
funciona sem console. O `instalar.sh` tenta o `gui/` e cai para o `user/`
automaticamente — ele imprime qual domínio usou. Para conferir depois:

```bash
launchctl print "user/$(id -u)/com.sentinela.coletor" | head -20
```

### Instalando em outra máquina

O `REDE` do `.env` precisa bater com a rede daquela máquina. Confira com:

```bash
route get 1.1.1.1 | grep -E "interface|gateway"
```

Se o gateway for `192.168.1.1`, `REDE=192.168.1` está certo. E lembre que o
inventário (`dados/vigia/conhecidos.json`) é por máquina: a primeira execução
numa máquina nova refaz a linha de base do zero.

## Limitações que você deve saber

- **MacBook dorme.** Com o Mac suspenso ou fora de casa, o coletor para e você
  recebe um alerta de "coletor parado" após 10 minutos. É um vigia de quando você
  está em casa, não um sensor 24/7.
- **MAC privado.** iPhones e Androids usam endereço aleatório por rede. Eles são
  estáveis enquanto o aparelho não rotacionar, mas quando rotacionam aparecem como
  aparelho novo. O painel marca esses casos com a etiqueta *MAC privado*.
- **A varredura é ativa.** O Sentinela pinga a faixa inteira a cada 2 minutos.
  É tráfego pequeno, mas aparece em qualquer IDS que exista na rede.

## Quando quiser IDS de verdade

Um Raspberry Pi (ou mini-PC) **ligado por cabo** no Archer AX73 roda a stack
completa, que já está pronta em `docker-compose.pi.yml`: Suricata (detecção de
força bruta, exploits, malware), EveBox (painel de alertas) e ntopng (banda por
aparelho).

```bash
docker compose -f docker-compose.pi.yml up -d --build
./scripts/atualizar-regras.sh
```

Detalhe importante: o Archer AX73 **não tem espelhamento de porta** na firmware
TP-Link. Mesmo por cabo, o Pi veria o tráfego dele mesmo e o broadcast, não o
tráfego dos outros aparelhos. Para cobertura total seria preciso trocar o roteador
por um com OpenWrt/OPNsense, ou colocar o Pi entre o modem e o roteador.

Por isso o vigia ativo continua útil mesmo depois: ele responde "quem está na
minha rede", que é a pergunta que o IDS não responde sozinho.

## Desinstalar

```bash
docker compose down
./coletor/desinstalar.sh
```

Os dados em `dados/` não são apagados.
