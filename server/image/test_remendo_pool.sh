#!/usr/bin/env bash
# Teste do remendo do pool de threads do OpenClaw (remendo_pool.sh), num dist/ falso com os trechos da 2026.9.6.
#   bash /opt/friday/image/test_remendo_pool.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
R="$DIR/remendo_pool.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
falhou=0
ok() { echo "ok   - $1"; }
erro() { echo "FALHA - $1"; falhou=1; }

novo_dist() {
  mkdir -p "$1"
  cat > "$1/worker-task-pool-Abc123xY.mjs" <<'EOF'
	createWorker(slot) {
		if ((this.options.idleTimeoutMs ?? 6e4) > 0) {
			const pressure = channel("openclaw.memory.critical");
		}
	}
	idle(slot) {
		const idleMs = this.options.idleTimeoutMs ?? 6e4;
		if (idleMs > 0) {
		}
	}
EOF
  chmod 644 "$1/worker-task-pool-Abc123xY.mjs"
}

D="$TMP/d1"; novo_dist "$D"; F="$D/worker-task-pool-Abc123xY.mjs"; ORIG="$(cat "$F")"

# 1. aplicar troca só o temporizador de ociosidade.
saida="$(bash "$R" "$D" aplicar)"; rc=$?
if [ $rc -eq 0 ] && grep -qF 'const idleMs = this.options.idleTimeoutMs ?? 0;' "$F" \
   && ! grep -qF 'const idleMs = this.options.idleTimeoutMs ?? 6e4;' "$F"; then ok "aplicar troca o temporizador"; else erro "aplicar não trocou o temporizador (rc=$rc: $saida)"; fi
# 2. a inscrição no aviso de memória crítica fica intacta.
grep -qF '(this.options.idleTimeoutMs ?? 6e4) > 0' "$F" && ok "inscrição no aviso de memória intacta" || erro "inscrição alterada"
# 3. o original fica guardado.
[ "$(cat "$F.orig")" = "$ORIG" ] && ok "original guardado em .orig" || erro "original não guardado"
# 4. permissão preservada.
[ "$(stat -c %a "$F")" = 644 ] && ok "permissão preservada" || erro "permissão mudou para $(stat -c %a "$F")"
# 5. aplicar de novo é idempotente.
antes="$(cat "$F")"; bash "$R" "$D" aplicar > /dev/null && [ "$(cat "$F")" = "$antes" ] && ok "aplicar é idempotente" || erro "aplicar de novo mudou o arquivo"
# 6. reverter restaura o original.
bash "$R" "$D" reverter > /dev/null && [ "$(cat "$F")" = "$ORIG" ] && ok "reverter restaura" || erro "reverter não restaurou"
# 7. reverter num arquivo original, sem .orig, não faz nada e sai com 0.
D2="$TMP/d2"; novo_dist "$D2"
bash "$R" "$D2" reverter > /dev/null && [ ! -e "$D2/worker-task-pool-Abc123xY.mjs.orig" ] && ok "reverter sem .orig = nada a fazer" || erro "reverter sem .orig falhou"
# 8. assinatura diferente (OpenClaw atualizado): código != 0 e arquivo intacto.
D3="$TMP/d3"; novo_dist "$D3"; F3="$D3/worker-task-pool-Abc123xY.mjs"; sed -i 's/idleTimeoutMs ?? 6e4;/idleTimeoutMs ?? 3e4;/' "$F3"; antes="$(cat "$F3")"
saida="$(bash "$R" "$D3" aplicar)"; rc=$?
[ $rc -ne 0 ] && [ "$(cat "$F3")" = "$antes" ] && [ ! -e "$F3.orig" ] && echo "$saida" | grep -q "assinatura" \
  && ok "assinatura diferente: recusa sem mexer" || erro "assinatura diferente: rc=$rc, saída '$saida'"
# 9. dois arquivos de pool na raiz: recusa.
D4="$TMP/d4"; novo_dist "$D4"; cp "$D4/worker-task-pool-Abc123xY.mjs" "$D4/worker-task-pool-Xyz999ab.mjs"
bash "$R" "$D4" aplicar > /dev/null; rc=$?
[ $rc -ne 0 ] && grep -qF '?? 6e4;' "$D4/worker-task-pool-Abc123xY.mjs" && ok "dois pools: recusa" || erro "dois pools: aplicou (rc=$rc)"
# 10. ação inválida e dist inexistente: código != 0.
bash "$R" "$D" apagar > /dev/null; [ $? -ne 0 ] && ok "ação inválida recusada" || erro "ação inválida aceita"
bash "$R" "$TMP/nao-existe" aplicar > /dev/null; [ $? -ne 0 ] && ok "dist inexistente recusado" || erro "dist inexistente aceito"

# ---- 2026.9.9 (spec 2026-10-12 D10): o pool foi reescrito; o temporizador virou `options.idleTimeoutMs ?? 6e4`
# (sem `this.`) e ganhou uma janela quente de 5 min. A inscrição no aviso de memória ficou igual.
novo_dist_299() {
  mkdir -p "$1"
  cat > "$1/worker-task-pool-BQlnRNqZ.mjs" <<'EOF2'
		idle(slot) {
			const idleMs = options.idleTimeoutMs ?? 6e4;
			if (idleMs <= 0) return;
		},
	createWorker(slot) {
		if ((this.options.idleTimeoutMs ?? 6e4) > 0) {
			const pressure = channel("openclaw.memory.critical");
EOF2
  chmod 644 "$1/worker-task-pool-BQlnRNqZ.mjs"
}
# 11. aplicar na 2026.9.9 troca o temporizador novo e mantém a inscrição.
D5="$TMP/d5"; novo_dist_299 "$D5"; F5="$D5/worker-task-pool-BQlnRNqZ.mjs"; ORIG5="$(cat "$F5")"
saida="$(bash "$R" "$D5" aplicar)"; rc=$?
if [ $rc -eq 0 ] && grep -qF 'const idleMs = options.idleTimeoutMs ?? 0;' "$F5" \
   && grep -qF '(this.options.idleTimeoutMs ?? 6e4) > 0' "$F5"; then ok "2026.9.9: aplicar troca o temporizador novo"; else erro "2026.9.9: aplicar falhou (rc=$rc: $saida)"; fi
# 12. 2026.9.9: idempotente e reversível.
antes="$(cat "$F5")"; bash "$R" "$D5" aplicar > /dev/null && [ "$(cat "$F5")" = "$antes" ] && ok "2026.9.9: aplicar é idempotente" || erro "2026.9.9: aplicar de novo mudou o arquivo"
bash "$R" "$D5" reverter > /dev/null && [ "$(cat "$F5")" = "$ORIG5" ] && ok "2026.9.9: reverter restaura" || erro "2026.9.9: reverter não restaurou"
# 13. as duas formas no mesmo arquivo: ambíguo, recusa sem mexer.
D6="$TMP/d6"; novo_dist_299 "$D6"; F6="$D6/worker-task-pool-BQlnRNqZ.mjs"
printf '\t\tconst idleMs = this.options.idleTimeoutMs ?? 6e4;\n' >> "$F6"; antes="$(cat "$F6")"
bash "$R" "$D6" aplicar > /dev/null; rc=$?
[ $rc -ne 0 ] && [ "$(cat "$F6")" = "$antes" ] && ok "duas formas no mesmo arquivo: recusa" || erro "duas formas: rc=$rc"
# ---- 2026.11.3: o pool foi para src-*.mjs, com slots de rajada (burst) no mesmo temporizador.
novo_dist_2611() {
  mkdir -p "$1"
  cat > "$1/src-NEpyeLp1.mjs" <<'EOF3'
	function idle(slot, elapsedIdleMs = 0) {
		const idleMs = (burst ? options.burstIdleTimeoutMs : options.idleTimeoutMs) ?? 6e4;
		if (idleMs <= 0) return;
	}
		if ((this.options.idleTimeoutMs ?? 6e4) > 0) {
EOF3
  printf 'export { WorkerTaskPool };\n' > "$1/worker-task-pool-CvM7d10Q.mjs"
  printf 'const livePools = new Set();\n' > "$1/worker-task-pool-registry-D6q0YAmu.mjs"
}
# 15. 2026.11.3: com 3 worker-task-pool-*.mjs, acha o src-*.mjs; só o temporizador normal vira ?? 0.
D8="$TMP/d8"; novo_dist_2611 "$D8"; F8="$D8/src-NEpyeLp1.mjs"; ORIG8="$(cat "$F8")"
saida="$(bash "$R" "$D8" aplicar)"; rc=$?
if [ $rc -eq 0 ] && grep -qF 'const idleMs = burst ? options.burstIdleTimeoutMs ?? 6e4 : options.idleTimeoutMs ?? 0;' "$F8" \
   && grep -qF '(this.options.idleTimeoutMs ?? 6e4) > 0' "$F8"; then ok "2026.11.3: remenda só o temporizador normal"; else erro "2026.11.3: falhou (rc=$rc: $saida)"; fi
antes="$(cat "$F8")"; bash "$R" "$D8" aplicar > /dev/null && [ "$(cat "$F8")" = "$antes" ] && ok "2026.11.3: idempotente" || erro "2026.11.3: aplicar de novo mudou"
bash "$R" "$D8" reverter > /dev/null && [ "$(cat "$F8")" = "$ORIG8" ] && ok "2026.11.3: reverter restaura" || erro "2026.11.3: reverter falhou"
# 17. 2026.11.3: cópia do pool em pacote autônomo sem hash no nome fica intacta.
D9="$TMP/d9"; novo_dist_2611 "$D9"; cp "$D9/src-NEpyeLp1.mjs" "$D9/managed-handoff-runtime.mjs"; B9="$(cat "$D9/managed-handoff-runtime.mjs")"
bash "$R" "$D9" aplicar > /dev/null && [ "$(cat "$D9/managed-handoff-runtime.mjs")" = "$B9" ] && grep -qF 'options.idleTimeoutMs ?? 0;' "$D9/src-NEpyeLp1.mjs" \
  && ok "2026.11.3: pacote autônomo sem hash fica intacto" || erro "2026.11.3: mexeu no pacote autônomo"
# 16. o JS remendado escolhe certo: normal = 0 (nunca fecha), rajada sem valor = 60 s.
if command -v node > /dev/null; then
  r="$(node -e 'const options={}; let burst=false; const a=burst ? options.burstIdleTimeoutMs ?? 6e4 : options.idleTimeoutMs ?? 0; burst=true; const b=burst ? options.burstIdleTimeoutMs ?? 6e4 : options.idleTimeoutMs ?? 0; console.log(a, b)')"
  [ "$r" = "0 60000" ] && ok "2026.11.3: precedência do JS remendado" || erro "2026.11.3: JS deu '$r'"
fi

# ---- 2026.11.6: o pool do src-*.mjs veio minificado (`const i = (r ? t.…)`).
novo_dist_2616() {
  mkdir -p "$1"
  cat > "$1/src-Dkfkl2Oz.mjs" <<'EOF4'
	function idle(e, n = 0) {
		const r = isBurstSlot(e);
		const i = (r ? t.burstIdleTimeoutMs : t.idleTimeoutMs) ?? 6e4;
		if (i <= 0) return;
	}
		if ((this.options.idleTimeoutMs ?? 6e4) > 0) {
EOF4
  printf '\t\tconst idleMs = (burst ? options.burstIdleTimeoutMs : options.idleTimeoutMs) ?? 6e4;\n' > "$1/managed-handoff-runtime.mjs"
}
D10="$TMP/d10"; novo_dist_2616 "$D10"; F10="$D10/src-Dkfkl2Oz.mjs"; ORIG10="$(cat "$F10")"; B10="$(cat "$D10/managed-handoff-runtime.mjs")"
saida="$(bash "$R" "$D10" aplicar)"; rc=$?
if [ $rc -eq 0 ] && grep -qF 'const i = r ? t.burstIdleTimeoutMs ?? 6e4 : t.idleTimeoutMs ?? 0;' "$F10" \
   && grep -qF '(this.options.idleTimeoutMs ?? 6e4) > 0' "$F10" && [ "$(cat "$D10/managed-handoff-runtime.mjs")" = "$B10" ]; then ok "2026.11.6: remenda só o temporizador normal"; else erro "2026.11.6: falhou (rc=$rc: $saida)"; fi
antes="$(cat "$F10")"; bash "$R" "$D10" aplicar > /dev/null && [ "$(cat "$F10")" = "$antes" ] && ok "2026.11.6: idempotente" || erro "2026.11.6: aplicar de novo mudou"
bash "$R" "$D10" reverter > /dev/null && [ "$(cat "$F10")" = "$ORIG10" ] && ok "2026.11.6: reverter restaura" || erro "2026.11.6: reverter falhou"

# ---- 2026.11.35: the whole src-*.mjs is minified, with no spaces and many statements in one line.
novo_dist_261135() {
  mkdir -p "$1"
  cat > "$1/src-D4Y-r8_m.mjs" <<'EOF5'
function idle(e,n=0){const r=isBurstSlot(e);const i=(r?t.burstIdleTimeoutMs:t.idleTimeoutMs)??6e4;e.idleSince??=_()-n;if(i<=0)return;}
createWorker(e){if((this.options.idleTimeoutMs??6e4)>0){memoryPressure.unsubscribe(this)}}
EOF5
  printf 'const i=(r?t.burstIdleTimeoutMs:t.idleTimeoutMs)??6e4;\n' > "$1/managed-handoff-runtime.mjs"
}
D11="$TMP/d11"; novo_dist_261135 "$D11"; F11="$D11/src-D4Y-r8_m.mjs"; ORIG11="$(cat "$F11")"; B11="$(cat "$D11/managed-handoff-runtime.mjs")"
saida="$(bash "$R" "$D11" aplicar)"; rc=$?
if [ $rc -eq 0 ] && grep -qF 'const i=r?t.burstIdleTimeoutMs??6e4:t.idleTimeoutMs??0;e.idleSince' "$F11" \
   && grep -qF '(this.options.idleTimeoutMs??6e4)>0' "$F11" && [ "$(cat "$D11/managed-handoff-runtime.mjs")" = "$B11" ]; then ok "2026.11.35: patches only the normal timer"; else erro "2026.11.35: failed (rc=$rc: $saida)"; fi
antes="$(cat "$F11")"; bash "$R" "$D11" aplicar > /dev/null && [ "$(cat "$F11")" = "$antes" ] && ok "2026.11.35: idempotent" || erro "2026.11.35: the second run changed the file"
bash "$R" "$D11" reverter > /dev/null && [ "$(cat "$F11")" = "$ORIG11" ] && ok "2026.11.35: revert restores" || erro "2026.11.35: revert failed"

# 14. arquivo real da 2026.9.9, se informado (OC_DIST_REAL=<pasta dist do pacote>): aplica e reverte numa cópia.
if [ -n "${OC_DIST_REAL:-}" ]; then
  D7="$TMP/d7"; mkdir -p "$D7"; cp "$OC_DIST_REAL"/*.mjs "$D7/"
  bash "$R" "$D7" aplicar > /dev/null; F7="$(ls "$D7"/*.orig | sed 's/\.orig$//')"; ORIG7="$(cat "$F7.orig")"
  [ "$(ls "$D7"/*.orig | wc -l)" = 1 ] && [ "$(grep -cE 'idleTimeoutMs ?\?\? ?0;' "$F7")" = 1 ] \
    && bash "$R" "$D7" reverter > /dev/null && [ "$(cat "$F7")" = "$ORIG7" ] \
    && ok "arquivo real ($(basename "$F7")): aplica e reverte" || erro "arquivo real: falhou"
fi

exit $falhou
