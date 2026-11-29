# Ligação automática do satélite ao player do Music Assistant

## Intenção
Um satélite novo tem que tocar e mover música sozinho depois do onboarding. Em 29/11 o MK2 não tinha `player` no
cadastro dos satélites: a voz inventava ids (`media_player.echo_da_sala`) ou usava o player do MK1.

## Premissas validadas (29/11, MA 2.10.14, HA 2026.11.3, sendspin-cli 0.3.0)
- O Sendspin sobe no boot (com placa de áudio) e o MA o descobre por mDNS, antes da adoção. Pode faltar: sem placa,
  MA fora, imagem sem o pacote. Nada disso pode falhar o onboarding.
- O id do aparelho no HA (`up…`) é aleatório (`uuid4`); o registro do HA não tem MAC.
- O `client_id` do Sendspin é o MAC da interface que ele escolher. O cliente MA dentro do HA
  (`entry.runtime_data.mass.players`) traz `output_protocols=[(MAC, "sendspin")]` e `device_info.identifiers`
  (provado com sonda nos dois satélites). `unique_id` da entidade = `player_id`.
- A identidade não é estável: o MK2, com cabo e Wi-Fi ativos, usa o MAC do cabo. Trocar de interface tende a criar
  outro player (inferido do código, não testado).
- O "Volume control" do player é configuração do MA; não encontramos como definir pelo HA.

## Abordagens
- **Pelo MAC (escolhida):** vale para qualquer imagem e para os satélites atuais; sobrevive a renomear. Custo: lê um
  detalhe interno da integração MA do HA (falha em silêncio, sem afetar o resto).
- Nome com o sat-id no Sendspin: usa só o registro público, mas só para cartões novos e quebra se renomearem no MA.
- `--id` fixo: estabiliza a identidade, mas recria os players do MK1/MK2 no MA.

## Comportamento (decisões do dono, 29/11)
1. Ao ligar um player novo, quando o satélite já tem área: `entity_id` vira `media_player.friday_<cômodo>`
   (`_2` se ocupado) e o aparelho `F.R.I.D.A.Y. <cômodo>`, se não houver nome dado pela pessoa. Um `entity_id` que já
   começa com `media_player.friday_`, ou de um aparelho a que a pessoa já deu nome, não é renomeado. O player vai para a área do satélite, é exposto ao Assist e
   gravado em `player`.
2. Mudou a área do satélite no HA, o player muda junto (também MK1/MK2). Nomes e `entity_id` não mudam depois.
3. `player` gravado ausente ou `unavailable` e há outro disponível com um MAC do satélite: troca sozinho. Player
   disponível nunca é substituído, e não é tocado (nem exposição, nem nome).

## Regras
- Enquanto o HA inicia, um `player` gravado nunca é trocado (o que ainda não carregou parece `unavailable`).
- Sem prazo no onboarding: tenta quando o satélite conecta, quando a área muda, quando nasce uma entidade do MA e a
  cada 10 min. Nunca é passo do provisionamento, nunca `step_failed`.
- Renomear o `entity_id` do player no HA atualiza `player` no cadastro.
- Notificação no HA: ao ligar (lembra o "Volume control") e, uma vez por execução do HA, quando um satélite sem
  `player` e com área não acha o seu.
- Agente antigo (sem `macs` no `provision_info`): nada acontece.
- A área só é seguida por um aparelho do MA com modelo `sendspin-cli` (um `player` apontado à mão para a TV não é
  movido).
- Imagem: `sendspin-cli.conf` sem `name` fixo (o player nasce com o hostname). Satélites atuais não mudam.

## Fora do escopo
Volume control no MA, grupo "Todo Lugar", EQ, `--id` fixo.
