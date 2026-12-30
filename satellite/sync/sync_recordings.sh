#!/bin/bash
# Envio noturno das gravações do satélite para a VM (02/11/2026): a Pi só grava; harvest, notas e prova rodam na VM.
# Push com chave própria do satélite, que na VM só pode ESCREVER na pasta dele (rrsync -wo em
# satsync@VM:/srv/wakeword-data/incoming/<sat_id>/). Sem --delete: a retenção mora na VM (30 dias de ambiente).
# Na Pi, o ambiente só fica até ser conferido na VM (06/12/2026).
# Leve de propósito (nice 19, ionice ocioso, banda limitada): nunca disputa CPU com a escuta.
# 08/11: só com o envio inteiro OK grava a marca `.sync_ok` (data e hora) na VM. É o contrato com a VM: quem
# processa as gravações lá (cache noturno das palavras) acorda com ela; a Pi não sabe quem consome.
# 09/11: na madrugada de 09/11 o rsync travou num fluxo TCP morto (6,6 de 9,6 MB de um WAV) e ficou 2 h parado até o
# TimeoutStartSec matar; sem marca, a VM não rodou nada (o contrato funcionou). Agora: keepalive no ssh, --timeout de
# I/O no rsync e até 3 tentativas por pasta; o --partial retoma o arquivo de onde parou.
# 18/11: a chave de host da VM fica fixada em ~/.ssh/known_hosts_satsync (entregue pelo HA no pareamento ou na
# reconexão, nunca aceita às cegas) e o ssh roda com StrictHostKeyChecking=yes. O ~/.ssh/known_hosts de antes (o
# satélite que já confiava na VM à mão) segue valendo como segunda fonte verificada, para a atualização não custar uma
# noite de envio até o HA fixar a chave; sem nenhum dos dois, nem tenta (rc 3).
# 29/12: um conjunto de vozes por microfone (program/mic_sets.py): o conjunto em uso é salvo em ~/mic_sets/<placa>.tar e
# sobe junto, para o outro satélite poder usá-lo quando o microfone mudar de Pi. O arquivo `mic` diz à VM com qual
# microfone as vozes daqui foram gravadas (sem ele, tudo era arquivado como Jabra).
# `sync_recordings.sh voices` (o agente, logo depois de uma troca de placa) sobe só as vozes, sem a marca do envio.
# Com o envio inteiro OK, toca ~/.friday_sync_ok (fora de gravacoes/, que o rsync levaria): o agente do satélite lê.
set -uo pipefail
# 09/11: o endereço da VM vem do endereco_friday do config.json (ou do house.json da imagem), nunca do código
HOST=$(python3 -c 'import json,urllib.parse
for p in ("/etc/friday-satelite/config.json", "/etc/friday-satelite/house.json"):
    try:
        u = json.load(open(p)).get("endereco_friday")
    except Exception:
        u = None
    if u:
        print(urllib.parse.urlparse(u).hostname); break')
VM=${SATSYNC_VM:-satsync@$HOST}
[ -n "${SATSYNC_VM:-}$HOST" ] || { echo "sem endereço da VM (endereco_friday)" >&2; exit 1; }
KEY=$HOME/.ssh/id_satsync
KNOWN=$HOME/.ssh/known_hosts_satsync
LEGACY=$HOME/.ssh/known_hosts
[ -s "$KNOWN" ] || [ -s "$LEGACY" ] || { echo "sem a chave de host da VM ($KNOWN): o HA a entrega quando o satélite conecta" >&2; exit 3; }
SSH="ssh -i $KEY -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
SSH="$SSH -o UserKnownHostsFile=$KNOWN -o GlobalKnownHostsFile=$LEGACY -o StrictHostKeyChecking=yes"
# 06/12/2026: os cartões encheram porque nada apagava o ambiente na Pi. Agora o original do ambiente sai da Pi assim
# que a cópia na VM for conferida por conteúdo (--checksum), sem prazo de retenção. A lista é fechada ANTES do envio e
# só leva arquivo parado há 10 min (o bloco em gravação tem 5). Ativações e vozes continuam na Pi.
AMB=$HOME/gravacoes/ambiente
ONLY=${1:-}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
PROGRAM=${FRIDAY_PROGRAM_DIR:-/opt/friday/current/program}
board=""
[ -f "$PROGRAM/mic_sets.py" ] && board=$(nice -n 19 python3 "$PROGRAM/mic_sets.py" export 2>/dev/null)
mkdir "$work/mic"
case "$board" in
  xvf3800) echo xvf3800 > "$work/mic/mic";;
  jabra) echo jabra-speak-410 > "$work/mic/mic";;
esac
srcs="gravacoes vozes"
[ "$ONLY" = voices ] && srcs="vozes"
[ -d "$HOME/mic_sets" ] && srcs="$srcs mic_sets"
find "$AMB" -maxdepth 1 -type f -name 'ambiente_*.wav' -mmin +10 -printf '%f\n' 2>/dev/null | sort > "$work/ready"
ok=0
for src in $srcs; do
  # a set only gets its name on the VM when it is complete: another satellite may ask for it
  partial=--partial; [ "$src" = mic_sets ] && partial=--no-partial
  for tentativa in 1 2 3; do
    nice -n 19 ionice -c3 rsync -a $partial --timeout=120 --bwlimit=4000 --exclude '_cache/' --exclude '.new/' --exclude '.lock' --exclude '*.tmp' --exclude '*.stamp' --exclude '*.part' --exclude '*.refused' -e "$SSH" \
      "$HOME/$src/" "$VM:$src/"
    r=$?
    [ "$r" = 0 ] && break
    echo "sync_recordings $src tentativa $tentativa rc=$r $(date -Is)"
    sleep 60
  done
  [ "$r" = 0 ] || ok=$r
done
# folder to folder, as the mark below: a file sent alone over an existing one fails in the VM's rrsync (09/11)
if [ "$ok" = 0 ] && [ -f "$work/mic/mic" ]; then rsync -rt -e "$SSH" "$work/mic/" "$VM:./" || ok=$?; fi
if [ "$ONLY" = voices ]; then echo "sync_recordings voices rc=$ok $(date -Is)"; exit $ok; fi
if [ "$ok" = 0 ] && [ -s "$work/ready" ]; then
  # Ensaio (-n) com --checksum: a VM compara o conteúdo e devolve o que ainda enviaria. O que NÃO volta está idêntico lá.
  # A chave da VM é só de escrita (rrsync -wo): a Pi não lê nada de volta.
  if nice -n 19 ionice -c3 rsync -an --checksum --timeout=600 --files-from="$work/ready" --out-format='%n' -e "$SSH" \
      "$AMB/" "$VM:gravacoes/ambiente/" > "$work/differs"; then
    sort "$work/differs" | comm -23 "$work/ready" - > "$work/verified"
    while IFS= read -r f; do rm -f -- "$AMB/$f"; done < "$work/verified"
    echo "sync_recordings ambiente: $(wc -l < "$work/verified") de $(wc -l < "$work/ready") conferidos na VM e apagados"
  else
    ok=$?
    echo "sync_recordings: conferência na VM falhou rc=$ok, nada apagado"
  fi
fi
if [ "$ok" = 0 ]; then
  # Em forma de pasta: arquivo->arquivo sobre uma marca que já existe falha no `rrsync -no-del` da VM
  # ("delete_file: unlink(4) failed", rc 23, 09/11); a pasta substitui por renomeação e passa.
  m=$(mktemp -d); date -Is > "$m/.sync_ok"
  rsync -rt -e "$SSH" "$m/" "$VM:./" || ok=$?
  rm -rf "$m"
fi
[ "$ok" = 0 ] && touch "$HOME/.friday_sync_ok"
echo "sync_recordings rc=$ok $(date -Is)"
exit $ok
