#!/bin/bash
# Cadeia transcrever → pontuar → relatar, NA VM como root, com 2 CPUs (06/12/2026).
# Uso: scan_missed.sh <codigo> <gravacoes> <saida> <modelos> <sat_id> [AAAAMMDD]   (do dia em diante; padrão: tudo)
set -euo pipefail
CODE=$1; GRAV=$2; OUT=$3; MOD=$4; SAT=$5 SINCE=${6:-}
mkdir -p "$OUT"
run() { img=$1; shift; docker run --rm -e ORT_DISABLE_TELEMETRY=1 --cpus 2 --cpu-shares 256 --memory 6656m --memory-swap 6656m -e PYTHONDONTWRITEBYTECODE=1 -v "$CODE":/code:ro \
  -v "$GRAV":/g:ro -v "$OUT":/o -v "$MOD":/m:ro -v /var/cache/friday-asr:/models --entrypoint python "$img" /code/scan_missed.py "$@"; }
# Cada queda (memória) perde só a janela em andamento; queda fora de uma janela é problema de verdade e para.
transcrever() { until run friday-asr:1 transcribe /g /o ${SINCE:+--since "$SINCE"}; do [ -f "$OUT/em_andamento.json" ] || return 1; done; }
transcrever
if [ ! -f "$OUT/segunda_passada" ]; then  # as puladas ganham uma segunda chance, uma só
  sed -i '/"falhas": -1,/d' "$OUT/transcricoes.ndjson"
  touch "$OUT/segunda_passada"
fi
transcrever
run wakeword-trainer:1 score /g /o /m
run wakeword-trainer:1 report /g /o "$SAT"
