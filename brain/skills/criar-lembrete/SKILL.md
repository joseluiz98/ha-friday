---
name: criar-lembrete
description: Use ao criar, listar ou cancelar um lembrete agendado do {DONO} (um aviso num horário, ou recorrente), com a entrega certa pelo Telegram e pelo satélite de casa.
---

# Criar, listar e cancelar lembretes

Lembrete é um job do agendador do OpenClaw. Esta skill cria o job sempre com a mesma entrega: o texto final da
resposta vai para o Telegram do {DONO} e toca no satélite de casa onde o lembrete foi pedido. O job já vem com essa
entrega pronta.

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

- `--from` diz onde o lembrete foi pedido, e é nesse satélite que ele toca. Um pedido feito por voz chega com o prefixo
  `[pedido vindo do satélite de voz sat-…]`, e o valor é esse id. O valor é `telegram` quando o pedido não veio de um
  satélite; o lembrete toca então no primeiro satélite do cadastro.
- `--message` é o texto que será entregue, na língua do lembrete e no tom com que o {DONO} o lerá.
- `--at` sem fuso é horário de Brasília; com fuso (`-03:00`) é respeitado. Lembrete único se apaga depois de disparar.
- `--cron` e `--at` são excludentes: informe um só.
- A saída é `created <id>`. O id serve para cancelar o lembrete.
- Em caso de recusa (mensagem vazia, horário que já passou, os dois ou nenhum dos horários, `--from` ausente ou
  inválido) a saída é `error: ...` e nada é criado.

Ferramentas extras: o job já pode ler, buscar na web e consultar a memória. Para dar outra ferramenta a um
lembrete, use `--tools-extra exec` (um ou mais nomes). Enviar mensagens e falar pela voz não são permitidos num
lembrete: a entrega já é feita pelo agendador.

`--thinking` (por exemplo `low`) só quando o lembrete exigir raciocínio mais longo.

## Listar

```bash
sh .../criar.sh list
```

Uma linha por lembrete: `<id>`, próximo disparo em UTC (ou `-`) e o nome. Só aparecem os lembretes criados por
esta skill.

## Cancelar

```bash
sh .../criar.sh cancel <id>
```

O id vem de `create` ou de `list`. A saída é `removed <id>`.

## Fatos

- Lembrete não é timer. Timer de contagem ("daqui a 10 minutos") mora no satélite e a voz cuida dele.
- O aviso que sai no Telegram e no satélite é o texto final da resposta do job; o job não tem ferramenta de envio.
- Para avisar agora, sem agendar, use a skill `falar-em-casa`.
