#!/bin/bash
# Roda variantes de ablação em sequência no Kaggle (07/11/2026): push da rodada cheia, espera a vigia da VM acabar
# (laço de shell, sem modelo), --fetch (confere a marca) e passa para a próxima. Para na primeira falha.
# Uso: [MODEL=friday] ablation_chain.sh <dir_ablacao> v0 v1 ...   (padrão sexta_feira; cada <dir>/<v>/upload/params.json já pronto)
H=$(cd "$(dirname "$0")" && pwd); M=${MODEL:-sexta_feira}; K=wakeword-${M//_/-}; VM="$(cat /config/.friday/vm)"; B=${1:?dir}; shift
for v in "$@"; do
  echo "== $v push $(date '+%d/%m %T')"
  bash "$H/kaggle_run.sh" "$M" "$B/$v" > "$B/$v/run.out" 2>&1 || { echo "FALHA no push de $v"; tail -5 "$B/$v/run.out"; exit 1; }
  sleep 60
  # espera passiva pela vigia da VM (sem consultar o Kaggle daqui)
  ssh -o ServerAliveInterval=60 "$VM" "p=\$(systemctl show -p MainPID --value kaggle-watch-$K.service); [ \"\$p\" = 0 ] || tail --pid=\$p -f /dev/null; sudo cat /srv/friday/state/kaggle-watch/$K"
  bash "$H/kaggle_run.sh" "$M" "$B/$v" --fetch > "$B/$v/fetch.out" 2>&1 || { echo "FALHA no fetch de $v"; tail -5 "$B/$v/fetch.out"; exit 1; }
  echo "== $v ok $(date '+%d/%m %T'): $(ls "$B/$v/models/ckpts" 2>/dev/null | grep -c onnx) checkpoints"
done
echo "FIM $(date '+%d/%m %T')"
