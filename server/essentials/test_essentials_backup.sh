#!/bin/sh
# Cópia do essencial da F.R.I.D.A.Y. para o backup do Drive (spec 2026-10-18 §9; plano Task 12).
# Árvore falsa com segredos marcados SEGREDO_*: nenhum pode aparecer no .tar.zst, nem nos bytes dos SQLite.
# sh test_essentials_backup.sh   (precisa de sqlite3, jq, zstd; roda na VM)
AQUI=$(cd "$(dirname "$0")" && pwd); f=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
R=$T/root; O=$R/home/.openclaw; B=$T/backup
ok() { echo "ok $1"; }; erro() { echo "ERRO $1"; f=1; }

mkdir -p "$O/workspace/friday" "$O/state" "$O/agents/friday/agent" "$O/credentials" "$O/cache" "$O/tmp" "$O/logs" \
         "$O/media" "$R/secrets" "$R/cache" "$R/state" "$B"
echo "# fatos da casa" > "$O/workspace/friday/AGENTS.md"
cat > "$O/openclaw.json" <<'EOF'
{"gateway":{"auth":{"token":"SEGREDO_GW"}},"channels":{"telegram":{"botToken":"SEGREDO_TG"}},
 "hooks":{"token":"SEGREDO_HOOKSTOKENVALUE"},"cron":{"enabled":true,"webhookToken":"SEGREDO_CRON"},
 "models":{"providers":{"google":{"apiKey":"SEGREDO_APIKEY"}}},"agents":{"defaults":{"model":"keepme"}}}
EOF
sqlite3 "$O/state/openclaw.sqlite" "create table cron_jobs(id text); insert into cron_jobs values('job1');
  create table device_auth_tokens(device_id text, token text); insert into device_auth_tokens values('d1','SEGREDO_DEV');
  create table device_identities(identity_key text, private_key_pem text); insert into device_identities values('i','SEGREDO_PEM');
  create table mcp_oauth_stores(store_key text, store_json text); insert into mcp_oauth_stores values('k','SEGREDO_OAUTH');
  create table audit_identity_keys(key_id text, key text); insert into audit_identity_keys values('a','SEGREDO_AUDIT');
  create table config_revision_keys(id int, hmac_key text); insert into config_revision_keys values(1,'SEGREDO_HMAC');
  create table secret_store_entries(scope_kind text, name text, value text);
  insert into secret_store_entries values('global','TELEGRAM_BOT_TOKEN','SEGREDO_TELEGRAMBOTVALUE');"
# OpenClaw 2026.11.6 (28/11): as credenciais do cliente passaram para um banco novo, com uma coluna que não existia
mkdir -p "$O/client"
sqlite3 "$O/client/credentials.sqlite" "create table native_exec_socket_credentials(socket_key text, socket_path text, socket_token text);
  insert into native_exec_socket_credentials values('k','/tmp/s.sock','SEGREDO_SOCKET');"
sqlite3 "$O/agents/friday/agent/openclaw-agent.sqlite" "create table chunks(text text); insert into chunks values('lembranca');"
# o banco real do agente tem tabela virtual vec0 (sqlite-vec), módulo que o sqlite3 da VM não tem, ANTES do
# auth_profile_store (19/10: a listagem das tabelas parava no erro e o auth_profile_store ia junto sem apagar)
sqlite3 -cmd ".dbconfig defensive off" "$O/agents/friday/agent/openclaw-agent.sqlite" "pragma writable_schema=on;
  insert into sqlite_master values('table','vecs','vecs',0,'CREATE VIRTUAL TABLE vecs USING vec0(embedding float[4])');" >/dev/null
sqlite3 "$O/agents/friday/agent/openclaw-agent.sqlite" \
  "create table auth_profile_store(store_key text, store_json text); insert into auth_profile_store values('p','SEGREDO_PROFILE');"
sqlite3 "$O/agents/friday/agent/openclaw-agent.sqlite.reindex-lock.sqlite" "create table l(x int);"
echo SEGREDO_AUTHFILE > "$O/agents/friday/agent/auth-profiles.json"
echo SEGREDO_CREDDIR > "$O/credentials/x"
for d in cache tmp logs media; do echo "lixo" > "$O/$d/x"; done
echo SEGREDO_GEMINIKEYVALUE > "$R/secrets/gemini_api_key"; echo lixo > "$R/cache/y"
echo SEGREDO_CANALTOKENVALUE > "$R/state/canal_casa.token"
# 23/10: o registro de habilidades ensinadas à voz é a única coisa de state/ que entra; a senha e o resto ficam fora
mkdir -p "$R/state/skills"; echo '{"skills": []}' > "$R/state/skills/skills.json"
mkdir -p "$R/state/voice-decisions"; echo '{"process":"profile_growth"}' > "$R/state/voice-decisions/decisions.ndjson"
echo '{}' > "$R/state/voice-decisions/watchdog.json"
# 18/12: dos rótulos de voz entra só o labels.ndjson (o resto da pasta, se houver, fica fora)
mkdir -p "$R/state/labels"; echo '{"clip":"abc","who":"owner"}' > "$R/state/labels/labels.ndjson"; echo lixo > "$R/state/labels/outro.tmp"
echo '{"notify_new_skill": false}' > "$R/state/skills/config.json"
printf -- '-----BEGIN KEY-----\nSEGREDO_SSHKEYLINEVALUE\n-----END KEY-----\n' > "$R/secrets/haos_ssh"
# segredos que vazaram por VALOR em colunas comuns (19/10, banco real): retrato da config resolvida e ferramentas lidas
# numa sessão; mais as tabelas de busca (fts5 com texto próprio e fts5 apontando para outra tabela)
sqlite3 "$O/state/openclaw.sqlite" "create table config_machine_state(state_key text, value_json text);
  insert into config_machine_state values('m','{\"env\":\"SEGREDO_GEMINIKEYVALUE\",\"h\":\"SEGREDO_HOOKSTOKENVALUE\"}');"
sqlite3 "$O/agents/friday/agent/openclaw-agent.sqlite" "create table transcript_events(id int, event_json text);
  insert into transcript_events values(1,'{\"out\":\"SEGREDO_CANALTOKENVALUE e SEGREDO_SSHKEYLINEVALUE\"}');
  insert into transcript_events values(2,'{\"out\":\"bot SEGREDO_TELEGRAMBOTVALUE\"}');
  create virtual table session_transcript_fts using fts5(text, session_id unindexed);
  insert into session_transcript_fts values('a chave SEGREDO_GEMINIKEYVALUE foi lida','s1');
  create table standing_intents(intent_key integer primary key, trigger_keywords text);
  insert into standing_intents values(1,'aviso SEGREDO_CANALTOKENVALUE');
  create virtual table standing_intents_fts using fts5(trigger_keywords, content='standing_intents', content_rowid='intent_key');
  insert into standing_intents_fts(standing_intents_fts) values('rebuild');"
# 30/12: credentials inside blobs, plain and compressed (real database: event_zstd held the Gemini key). One table has no rowid.
python3 - "$O/agents/friday/agent/openclaw-agent.sqlite" <<'EOF'
import sqlite3, sys, zstandard
z = zstandard.ZstdCompressor()
c = sqlite3.connect(sys.argv[1])
c.execute("create table compressed_events(id int, event_zstd blob)")
c.execute("create table cache_entries(k text primary key, blob blob) without rowid")
c.executemany("insert into compressed_events values(?, ?)",
              [(1, z.compress(b'{"out":"key SEGREDO_GEMINIKEYVALUE read"}')), (2, z.compress(b'{"out":"untouched"}')), (3, b"\x00\x01vector")])
s = z.compressobj()  # a stream: its header does not have the size of the content
c.execute("insert into cache_entries values('s', ?)", (z.compress(b"first frame ") + s.compress(b"SEGREDO_CANALTOKENVALUE") + s.flush(),))
c.execute("insert into cache_entries values('p', ?)", (b"\x00SEGREDO_TELEGRAMBOTVALUE\x00",))
c.commit()
EOF
# v0.5.0: estado do portão de voz (perfis, limiares, marcador) e a cópia do CAM++; os .onnx ficam fora
SG=$R/state/speaker-gate; SB=$R/state/speaker-gate-backup-campp-20261215
mkdir -p "$SG/enroll/sat-aaaaaa" "$SG/thresholds" "$SB/enroll/sat-aaaaaa" "$SB/thresholds"
echo '{"vector":[1]}' > "$SG/enroll/sat-aaaaaa/ana.json"; echo '{"threshold":0.25}' > "$SG/thresholds/sat-aaaaaa.json"
mkdir -p "$SG/learned/sat-aaaaaa"; echo '{"voices":{}}' > "$SG/learned/sat-aaaaaa/voices.json"
mkdir -p "$SG/calibration/sat-aaaaaa"; echo '{"vectors":[[1]]}' > "$SG/calibration/sat-aaaaaa/20261215-090000.json"
echo '{"model":"ecapa"}' > "$SG/model.json"; echo onnx > "$SG/ecapa_voxceleb.onnx"; echo '{}' > "$SG/notices.json"
echo '{"vector":[2]}' > "$SB/enroll/sat-aaaaaa/ana.json"; echo '{"threshold":0.47}' > "$SB/thresholds/sat-aaaaaa.json"
echo onnx > "$SB/campplus_16k.onnx"
# System OTA (23/12): o estado, os registros dos conjuntos e as listas de pacotes entram; as sobras de escrita, não
SO=$R/state/system-ota
mkdir -p "$SO/sets" "$SO/snapshots"
echo '{}' > "$SO/state.json"; echo '{}' > "$SO/events.ndjson"; echo '{}' > "$SO/sets/2027.01.06.1.json"
echo gz > "$SO/snapshots/sat-aaaaaa.gz"; echo meio > "$SO/state.json.tmp"; echo meio > "$SO/snapshots/sat-aaaaaa.gz.tmp"
# as partes do estágio 2 (Python dos satélites e servidor) guardam o mesmo, cada uma na sua pasta
for l in python server; do
  mkdir -p "$SO/lanes/$l/sets" "$SO/lanes/$l/snapshots"
  echo '{}' > "$SO/lanes/$l/state.json"; echo '{}' > "$SO/lanes/$l/events.ndjson"
  echo '{}' > "$SO/lanes/$l/sets/2027.01.07.json"; echo gz > "$SO/lanes/$l/snapshots/sat-aaaaaa.gz"
  echo meio > "$SO/lanes/$l/state.json.tmp"
done
for d in 20261001 20261002 20261003; do echo velho > "$B/friday-essentials-$d.tar.zst"; done

# roda <ponto> [tipo]: o tipo padrão é o do / (no teste o "/" faz o papel do Samba montado)
RAIZ_FS=$(findmnt -n -o FSTYPE /)
roda() { FRIDAY_ROOT=$R FRIDAY_BACKUP_DIR=$B FRIDAY_BACKUP_DATE=20261019 FRIDAY_SHARE_MOUNT=$1 FRIDAY_SHARE_FSTYPE=${2:-$RAIZ_FS} \
           sh "$AQUI/essentials_backup.sh" >"$T/saida" 2>&1; }

# revisão final de 19/10: `mountpoint -q /share` passava só com a camada automática (autofs) e o Samba fora; a guarda
# exige o tipo de verdade (cifs). Aqui: um ponto montado, mas de outro tipo, também é "Samba fora".
roda / cifs-de-mentira; rc=$?
[ $rc -ne 0 ] && [ "$(ls "$B" | wc -l)" -eq 3 ] && ok "montagem sem o Samba de verdade: sai com $rc sem mexer" \
  || erro "montagem de outro tipo aceita como Samba (rc=$rc)"

# /share fora do ar: sai com erro e não mexe em nada
roda "$T/nao-montado"; rc=$?
[ $rc -ne 0 ] && ok "sem /share montado sai com $rc" || erro "sem /share montado saiu com 0"
[ "$(ls "$B" | wc -l)" -eq 3 ] && [ ! -e "$B/friday-essentials-20261019.tar.zst" ] && ok "sem /share nada foi criado nem apagado" \
  || erro "sem /share mexeu no destino: $(ls "$B")"

roda /; rc=$?
[ $rc -eq 0 ] && ok "execução normal sai com 0" || { erro "execução normal saiu com $rc"; cat "$T/saida"; }
A=$B/friday-essentials-20261019.tar.zst
[ -s "$A" ] && ok "gerou $(basename "$A")" || erro "não gerou $A"
[ "$(ls "$B")" = "$(printf 'friday-essentials-20261002.tar.zst\nfriday-essentials-20261003.tar.zst\nfriday-essentials-20261019.tar.zst')" ] \
  && ok "guarda só os 3 mais novos" || erro "retenção: $(ls "$B" | tr '\n' ' ')"
[ -z "$(ls -a "$B" | grep -v -E '^\.\.?$|^friday-essentials-[0-9]{8}\.tar\.zst$')" ] && ok "sem sobras no destino" || erro "sobras: $(ls -a "$B")"

X=$T/x; mkdir "$X"; zstd -dc "$A" | tar -xf - -C "$X" || erro "tar.zst ilegível"
XO=$X/home/.openclaw
[ -f "$XO/workspace/friday/AGENTS.md" ] && ok "workspace incluído" || erro "workspace ausente"
[ "$(jq -r .agents.defaults.model "$XO/openclaw.json")" = keepme ] && ok "openclaw.json incluído" || erro "openclaw.json ausente ou estragado"
for p in .gateway.auth.token .channels.telegram.botToken .hooks.token .cron.webhookToken .models.providers.google.apiKey; do
  [ "$(jq -r "$p" "$XO/openclaw.json")" = REDACTED ] && ok "$p = REDACTED" || erro "$p não foi apagado"
done
[ "$(sqlite3 "$XO/state/openclaw.sqlite" 'select id from cron_jobs')" = job1 ] && ok "banco geral incluído (cron_jobs)" || erro "banco geral ausente"
[ "$(sqlite3 "$XO/agents/friday/agent/openclaw-agent.sqlite" 'select text from chunks')" = lembranca ] && ok "banco do agente incluído" \
  || erro "banco do agente ausente"
# cofre do OpenClaw (revisão final de 19/10): o botToken do Telegram é uma SecretRef para esta tabela
[ "$(sqlite3 "$XO/state/openclaw.sqlite" 'select count(*) from secret_store_entries')" = 0 ] && ok "cofre de segredos esvaziado" \
  || erro "secret_store_entries não foi esvaziada"
[ "$(sqlite3 "$XO/state/openclaw.sqlite" 'select count(*) from device_auth_tokens')" = 0 ] && ok "tabelas de segredo esvaziadas" \
  || erro "device_auth_tokens não foi esvaziada"
[ -f "$X/state/skills/skills.json" ] && ok "registro de habilidades no backup" || erro "state/skills/skills.json ausente do backup"
[ "$(find "$X/state" -type f ! -path '*/speaker-gate*' ! -path '*/system-ota/*' | wc -l)" -eq 3 ] && ok "de state/ só o registro de habilidades, o de decisões de voz, os rótulos e o portão de voz" || erro "state/ com mais que o registro: $(find "$X/state" -type f)"
# test_essentials_backup_includes_system_ota
for p in state.json events.ndjson sets/2027.01.06.1.json snapshots/sat-aaaaaa.gz; do
  [ -f "$X/state/system-ota/$p" ] && ok "System OTA: $p" || erro "backup sem system-ota/$p"
done
for l in python server; do
  for p in state.json events.ndjson sets/2027.01.07.json snapshots/sat-aaaaaa.gz; do
    [ -f "$X/state/system-ota/lanes/$l/$p" ] && ok "System OTA: lanes/$l/$p" || erro "backup sem system-ota/lanes/$l/$p"
  done
done
[ -z "$(find "$X/state/system-ota" -name '*.tmp' 2>/dev/null)" ] && ok "fora: sobras de escrita do System OTA" || erro "arquivo .tmp no backup"
# test_essentials_backup_includes_voice_decisions
[ -f "$X/state/voice-decisions/decisions.ndjson" ] && ok "registro de decisões de voz no backup" || erro "decisions.ndjson ausente do backup"
[ ! -e "$X/state/voice-decisions/watchdog.json" ] && ok "fora: estado da vigia" || erro "watchdog.json incluído"
# test_essentials_backup_includes_voice_labels
[ -f "$X/state/labels/labels.ndjson" ] && ok "rótulos de voz no backup" || erro "labels.ndjson ausente do backup"
[ ! -e "$X/state/labels/outro.tmp" ] && ok "fora: o resto da pasta de rótulos" || erro "arquivo extra da pasta de rótulos incluído"
# test_essentials_backup_includes_speaker_gate_state
for p in speaker-gate/enroll/sat-aaaaaa/ana.json speaker-gate/thresholds/sat-aaaaaa.json speaker-gate/model.json \
         speaker-gate/calibration/sat-aaaaaa/20261215-090000.json speaker-gate/learned/sat-aaaaaa/voices.json \
         speaker-gate-backup-campp-20261215/enroll/sat-aaaaaa/ana.json speaker-gate-backup-campp-20261215/thresholds/sat-aaaaaa.json; do
  [ -f "$X/state/$p" ] && ok "portão de voz: $p" || erro "portão de voz sem $p"
done
[ -z "$(find "$X/state" -name '*.onnx')" ] && ok "modelos .onnx fora" || erro "modelo .onnx no backup"
[ ! -e "$X/state/speaker-gate/notices.json" ] && ok "fora: avisos do portão" || erro "notices.json incluído"
for p in secrets cache state/canal_casa.token home/.openclaw/credentials home/.openclaw/cache home/.openclaw/tmp home/.openclaw/logs \
         home/.openclaw/media home/.openclaw/agents/friday/agent/auth-profiles.json; do
  [ ! -e "$X/$p" ] && ok "fora: $p" || erro "incluído por engano: $p"
done
XA=$XO/agents/friday/agent/openclaw-agent.sqlite
[ "$(sqlite3 "$XA" "select count(*) from transcript_events where event_json like '%REDACTED%'")" = 2 ] \
  && ok "transcrição mantida com o segredo trocado" || erro "transcript_events sem REDACTED"
[ "$(sqlite3 "$XO/state/openclaw.sqlite" "select count(*) from config_machine_state where value_json like '%REDACTED%'")" = 1 ] \
  && ok "retrato da config mantido com o segredo trocado" || erro "config_machine_state sem REDACTED"
[ "$(sqlite3 "$XA" "select count(*) from session_transcript_fts where session_transcript_fts match 'redacted AND lida'")" = 1 ] \
  && ok "busca textual acha o texto trocado" || erro "session_transcript_fts não acha o texto trocado"
for ft in session_transcript_fts standing_intents_fts; do
  sqlite3 -bail "$XA" "insert into $ft($ft) values('integrity-check')" 2>/dev/null && ok "$ft íntegro" || erro "$ft inconsistente"
done
blobs=$(python3 - "$XA" <<'EOF'
import sqlite3, sys, zstandard
c = sqlite3.connect(sys.argv[1])
un = lambda b: zstandard.ZstdDecompressor().stream_reader(b, read_across_frames=True).read() if b[:4] == b"\x28\xb5\x2f\xfd" else b
print([un(b) for (b,) in c.execute("select event_zstd from compressed_events order by id")] + [un(b) for (b,) in c.execute("select blob from cache_entries order by k desc")])
EOF
)
[ "$blobs" = "[b'{\"out\":\"key REDACTED read\"}', b'{\"out\":\"untouched\"}', b'\\x00\\x01vector', b'first frame REDACTED', b'\\x00REDACTED\\x00']" ] \
  && ok "credentials gone from the blobs, the rest is equal" || erro "blobs: $blobs"
achados=$(grep -r -a -o 'SEGREDO_[A-Z]*' "$X" | sort -u | tr '\n' ' ')
[ -z "$achados" ] && ok "nenhum SEGREDO_* nos bytes do backup" || erro "segredos no backup: $achados"
# a credential in a place that no rule cleans: no copy goes out
cp "$A" "$T/before"; echo "note SEGREDO_GEMINIKEYVALUE" > "$O/workspace/friday/note.md"
roda /; rc=$?
[ $rc -eq 3 ] && cmp -s "$A" "$T/before" && ok "a credential left: exit 3 and nothing copied" || erro "a credential left: rc=$rc"
rm "$O/workspace/friday/note.md"
[ "$(stat -c %a "$A")" = 600 ] && ok "arquivo 600" || erro "permissão $(stat -c %a "$A")"
exit $f
