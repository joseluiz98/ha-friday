# Host Proxmox (`hypervisor`)

O host não tem deploy automático: o que está aqui é instalado à mão e conferido. Origem: incidente de 10–11/12/2026.

## O que aconteceu

1. O host travou às ~03:34 de 10/12, no meio do backup da VM 101, e reiniciou às 08:10.
2. O `fsck` do HDD `recordings` (recuperação do journal) terminou às 08:11:15, mas a VM 101 e o `virtiofsd`
   subiram às 08:11:12. O `nofail` do fstab tira a ordem de boot, então o virtiofs passou a exportar a pasta
   vazia **debaixo** do ponto de montagem. Os satélites não acharam `incoming/<sat>` e o envio noturno de
   gravações e vozes falhou (rrsync `FileNotFoundError` em `lock_or_die`). Já tinha acontecido no boot de 06/12.
3. O backup abortado deixou 19 GB (`.vma.dat` + `.tmp`) que o prune nunca apaga. Com a VM em 20 GB por
   arquivo (estudo de 12 GB no `$HOME`), o disco de backup (114 GB) encheu e o backup de 11/12 falhou.

## O que está instalado

| Onde | O quê | Por quê |
|---|---|---|
| `/etc/fstab` (backup `fstab.bak.20261211_guests_order`) | `x-systemd.before=pve-guests.service` nas linhas de `/mnt/media` e `/mnt/recordings` | Os guests só sobem depois da montagem (ou da falha dela). Sem `Requires`: HDD morto não impede a F.R.I.D.A.Y. de subir |
| `chattr +i` em `/mnt/recordings`, `/mnt/media`, `/mnt/backup` (a pasta de baixo, no disco raiz) | Se o HDD não montar, nada consegue gravar lá; o erro aparece em vez de dados irem para o lugar errado | |
| `/mnt/recordings/.friday-recordings-volume` (no HDD) | Sentinela: o agente do servidor publica `binary_sensor.friday_server_recordings_volume_missing` se a VM não o enxergar | Pega a pasta errada qualquer que seja a causa |
| `/usr/local/bin/friday-vzdump-hook.sh` = `vzdump_hook.sh`, ligado por `script:` em `/etc/vzdump.conf` (backup `vzdump.conf.bak.20261211_hook`) | No `job-start`, remove restos de rodada abortada com mais de 6 h | |

O agente também publica `binary_sensor.friday_server_backup_space_short`: liga quando o espaço livre não cabe mais
uma rodada (soma do último arquivo de cada guest + 10%), porque o vzdump grava o novo antes de podar o velho.

## Conferir

```bash
systemctl show pve-guests -p After | tr ' ' '\n' | grep mnt-        # mnt-media.mount e mnt-recordings.mount
mkdir -p /tmp/rv && mount --bind / /tmp/rv && lsattr -d /tmp/rv/mnt/*; umount /tmp/rv
pvesh get /nodes/hypervisor/qemu/101/feature --feature snapshot      # hasFeature: 1
bash hypervisor/test_vzdump_hook.sh                                  # OK
```

Mexer na pasta de baixo exige o bind de `/` (`chattr -i` antes, `+i` depois) e, para `recordings`, a VM 101
**parada a frio** (`qm shutdown` + `qm start`): o `virtiofsd` segura a pasta que abriu no início.
