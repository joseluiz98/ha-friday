#!/bin/bash
# Teste do vzdump_hook.sh: só a fase job-start age, só restos velhos saem, arquivos completos ficam.
set -u
here=$(cd "$(dirname "$0")" && pwd)
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
fail() { echo "FALHOU: $*"; exit 1; }
old=$(date -d "@$(( $(date +%s) - 86400 ))" +%Y%m%d%H%M)
touch -t "$old" "$d/vzdump-qemu-101-2026_12_10-03_30_00.vma.dat"
mkdir "$d/vzdump-qemu-101-2026_12_10-03_30_00.tmp"; touch -t "$old" "$d/vzdump-qemu-101-2026_12_10-03_30_00.tmp"
touch -t "$old" "$d/vzdump-qemu-101-2026_12_09-03_30_06.vma.zst" "$d/vzdump-qemu-101-2026_12_09-03_30_06.log"
touch "$d/vzdump-qemu-101-2026_12_11-03_30_00.vma.dat"  # rodada atual: recente, fica
VZDUMP_HOOK_DUMPDIR=$d bash "$here/vzdump_hook.sh" backup-start snapshot 101 >/dev/null
[ -e "$d/vzdump-qemu-101-2026_12_10-03_30_00.vma.dat" ] || fail "agiu fora do job-start"
out=$(VZDUMP_HOOK_DUMPDIR=$d bash "$here/vzdump_hook.sh" job-start) || fail "saída != 0"
[ ! -e "$d/vzdump-qemu-101-2026_12_10-03_30_00.vma.dat" ] || fail ".vma.dat velho ficou"
[ ! -e "$d/vzdump-qemu-101-2026_12_10-03_30_00.tmp" ] || fail ".tmp velho ficou"
[ -e "$d/vzdump-qemu-101-2026_12_09-03_30_06.vma.zst" ] || fail "apagou backup completo"
[ -e "$d/vzdump-qemu-101-2026_12_09-03_30_06.log" ] || fail "apagou log"
[ -e "$d/vzdump-qemu-101-2026_12_11-03_30_00.vma.dat" ] || fail "apagou a rodada atual"
case "$out" in *"2026_12_10-03_30_00.vma.dat"*) ;; *) fail "não registrou o que removeu";; esac
VZDUMP_HOOK_DUMPDIR=$d/nao-existe bash "$here/vzdump_hook.sh" job-start || fail "pasta ausente deve sair 0"
echo OK
