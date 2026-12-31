---
name: criar-lembrete
description: Use ao criar, listar ou cancelar um lembrete agendado do {DONO} (um aviso num horário, ou recorrente), com a entrega certa pelo Telegram e pelo satélite de casa.
---

# Criar, listar e cancelar lembretes

Lembrete é um job do agendador do OpenClaw. Esta skill cria o job sempre com a mesma entrega: o texto vai para o
Telegram do {DONO} e toca no satélite de casa onde o lembrete foi pedido. O job já vem com essa entrega pronta e não
depende desta conversa: um lembrete criado com a ferramenta de agendamento fica preso à conversa e para quando ela é
arquivada, depois de 30 dias.

Comando: `sh /srv/friday/home/.openclaw/workspace/friday/skills/criar-lembrete/criar.sh`

## Criar

Lembrete único, numa data e hora:

```bash
sh .../criar.sh create --name "Mamão" --at "2026-12-10T09:00:00" --message "Comprar mamão" --from sat-xxxxxx
```

Lembrete recorrente (cinco campos do cron, fuso de Brasília):

```bash
sh .../criar.sh create --name "Pagar luz" --cron "0 9 14-20 * *" --message "Pagar a conta de luz" --from telegram
```

Lembrete mensal que muda quando o dia não é útil (fim de semana ou feriado nacional):

```bash
sh .../criar.sh create --name "Nota fiscal" --business-day 20 --time 09:00 --message "Emitir a nota fiscal" --from telegram
```

- Sem mais nada, vale o dia útil anterior; `--move next` é o dia útil seguinte. `--months 1,7` limita os meses.

Lembrete que precisa de algo feito na hora, como uma pesquisa:

```bash
sh .../criar.sh create --name "Ração" --cron "0 10 1 * *" --message "Comprar a ração" --work "Pesquisar o preço da ração de 15 kg e dizer a loja mais barata" --from telegram
```

- Sem `--work`, o texto de `--message` toca palavra por palavra e nenhum modelo roda na hora: nada pode falhar.
- Com `--work`, você roda na hora marcada e o texto entregue é a sua resposta final. Se essa execução falhar, o que
  toca é o `--message`; por isso ele é uma frase completa também nesse caso.
- `--from` diz onde o lembrete foi pedido, e é nesse satélite que ele toca. Um pedido feito por voz chega com o prefixo
  `[pedido vindo do satélite de voz sat-…]`, e o valor é esse id. O valor é `telegram` quando o pedido não veio de um
  satélite; o lembrete toca então no primeiro satélite do cadastro.
- `--message` é o texto que será entregue, na língua do lembrete e no tom com que o {DONO} o ouvirá.
- `--at` sem fuso é horário de Brasília; com fuso (`-03:00`) é respeitado. Lembrete único se apaga depois de disparar.
- `--cron`, `--at` e `--business-day` são excludentes: informe um só.
- A saída começa com `created <id>`. O id serve para cancelar o lembrete.
- Em caso de recusa (mensagem vazia, horário que já passou, mais de um ou nenhum dos horários, `--from` ausente ou
  inválido) a saída é `error: ...` e nada é criado.

Ferramentas extras: com `--work`, o job já pode ler, buscar na web e consultar a memória. Para dar outra ferramenta a um
lembrete, use `--tools-extra exec` (um ou mais nomes). Enviar mensagens e falar pela voz não são permitidos num
lembrete: a entrega já é feita pelo agendador.

`--thinking` (por exemplo `low`) só quando o lembrete exigir raciocínio mais longo.

## Listar

```bash
sh .../criar.sh list
```

Uma linha por lembrete: `<id>`, próximo disparo em UTC (ou `-`) e o nome. Aparecem também os lembretes criados pela voz.

## Cancelar

```bash
sh .../criar.sh cancel <id>
```

O id vem de `create` ou de `list`. A saída é `removed <id>`.

## Fatos

- Lembrete não é timer. Timer de contagem ("daqui a 10 minutos") mora no satélite e a voz cuida dele.
- Um job com `--work` não tem ferramenta de envio: o que chega é o texto final da resposta dele.
- Para avisar agora, sem agendar, use a skill `falar-em-casa`.
