#!/bin/bash
# Hook do vzdump no host Proxmox (11/12/2026). Instalação e porquê: hypervisor/README.md.
# Em 10/12 o host travou no meio do backup da VM 101 e deixou 19 GB de rodada abortada (.vma.dat e pasta .tmp) no
# disco de backup. O prune do vzdump só apaga arquivos completos, então esse resto ficou para sempre e, somado ao
# crescimento da VM, encheu o disco: o backup de 11/12 falhou. Aqui, no início de cada job, sai todo resto de rodada
# abortada com mais de 6 h (o job atual acabou de começar, então nada dele é tão velho).
# Proxmox chama: vzdump_hook.sh <fase> [modo vmid]; só a fase job-start age. Nunca falha o job (sai sempre 0).
phase=${1:-}
[ "$phase" = "job-start" ] || exit 0
dir=${VZDUMP_HOOK_DUMPDIR:-/mnt/backup/dump}
[ -d "$dir" ] || exit 0
find "$dir" -maxdepth 1 -name 'vzdump-*' \( -name '*.dat' -o -name '*.tmp' -o -name '*.part' \) -mmin +360 \
  -print 2>/dev/null | while IFS= read -r f; do
  rm -rf -- "$f" && echo "vzdump_hook: resto de rodada abortada removido: $f"
done
exit 0
