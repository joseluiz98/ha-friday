# Names and removals before 1.0.0

**Status:** open (24/12/2026). Each item needs an owner decision. This list is a proposal, not a decision.

## Why now

- From 1.0.0 on, a removed or renamed entity, service, event or setting makes the next version 2.0.0 ([releasing.md](../releasing.md#which-number-to-bump)).
- Before 1.0.0, the same change costs only a new `0.MINOR`.
- From v0.5.1 to 24/12, nothing was removed or renamed (`scripts/public_surface.py`).
- No automation, script, dashboard or package of the house uses the names of group 1 (search of 24/12).

Proposal: do the accepted items of group 1 in one release, `0.6.0`, before the week of the [final test](../final-test-1.0.0.md).
Do not mix them with the next release. That one already changes the base of the server container.

## 1. Change before 1.0.0

| # | Today | Proposal | Reason | Decision |
|---|---|---|---|---|
| N1 | Setting `wakeword_<name>_sensitivity` (`friday.set_setting`) | `wakeword_<name>_threshold` | The name says the opposite. A higher value makes the satellite **less** easy to wake. The screen already says "threshold". | |
| N2 | Answers of `friday.announce` in Portuguese: `vou_tocar`, `na_fila`, `calado`, `expirado`, `reenviando`, `sem_suporte`, `sem_satelite`, `erro` | `playing`, `queued`, `do_not_disturb`, `expired`, `retrying`, `not_supported`, `unknown_satellite`, `error` | An automation can read these answers. All other names of the integration are in English. The integration can translate them. Then the satellites, the gateway and the brain keep their own words. | |
| N3 | Switch `beam_lock` on the page of the MK2 | Remove the entity. Keep the setting in "Advanced". | With two-beam listening on (the default), it has no effect. MK2, 17/12 to 24/12: none of the 174 conversations used it. | |
| N4 | Number `xvf_sys_delay` on the page of the MK2 | Remove the entity. Keep the setting in "Advanced". | It is an engineering value. A wrong value makes the echo cancellation worse. | |
| N5 | Sensor `memory_views_mode` on the server | Remove | It showed the arm of a test that ended on 11/11. The value is always `on`. | |
| N6 | Setting `volume_sons` on the satellites | Remove, with a migration that deletes the key | The program never used it. | |

## 2. Decide the rule before 1.0.0

### R1. The Portuguese names of the Pi settings

About half of the settings in `config.json` have Portuguese names (`limiar_palavra`, `mudo`, `espera_resposta_s`).
A person does not write them. Home Assistant uses its own English names.
A migration can rename them with no step for the owner, and [releasing.md](../releasing.md#the-public-api) then says "not breaking".
But `scripts/public_surface.py` reads them as public. After 1.0.0 it would ask for 2.0.0.

Proposal: keep the names. Change the script: a Pi setting that a numbered migration renames or deletes is not a breaking change.

Limit: after a rollback, an older program does not know a new name. It uses the default value.

### R2. The Portuguese names of the voice tools

13 of the 27 voice tools have Portuguese names: `aprendizagem_de_voz`, `cancelar_timer`, `comecar_aprendizagem_de_voz`,
`consultar_timers`, `criar_timer`, `definir_comodo`, `encerrar_conversa`, `instalar_atualizacao`,
`mandar_resposta_pelo_telegram`, `nao_perturbe`, `parar_timers`, `perguntar_ao_cerebro` and `volume_do_satelite`.
A new name can change which tool the model selects. Each change needs a paid measurement.

Proposal: keep the names, and do not measure for 1.0.0.
A tool that no taught routine uses can change later with no breaking change.
For the others, the release can also change the stored routines. Before a change, run `scripts/what_she_knows.sh` with the name of the tool.

### R3. Satellites paired by hand

The office satellite (MK1) was paired by hand, before the spoken code. The agent has a second way in for it: the local password.
To remove this way after 1.0.0 is a breaking change, because the owner must pair that satellite again.

Proposal: keep the second way in all `1.x` versions. It is one short function, and a new pairing of the MK1 gives no gain now.

## 3. Keep

| Name | Why it stays |
|---|---|
| The satellite id in each entity id | A satellite can move to another room. An id with the room would then be wrong. |
| `brl` in the cost and budget names | The owner reads all costs in BRL. The names do not say Gemini, so they stay correct with Claude. |
| `voice_enabled`, `voice_gate`, `continuous_speech_limit`, `reset_home` | The screen shows other words, but the ids are not wrong. |
| Event `friday_change` | The logbook uses it to say who made a change. |
| Settings `eco_portao_db`, `close_mic_awaiting_reply` and `xvf_conversa_canal0` | The two satellites have the default, but the program still reads them. |
| Service `set_alpha_promotion` and switch `ota_alpha_promotion_allowed` | The service can select a tag. The switch cannot. |

## 4. Names on the screen

These are not breaking changes. The entity id comes from the key, not from the name on the screen. They can come at any time.
Part C of the [final test](../final-test-1.0.0.md) can add more.

| # | Today | Proposal | Reason |
|---|---|---|---|
| S1 | "Gemini cost ...", "Gemini monthly budget" | "Model cost ...", "Monthly model budget" | The values include Claude ([costs.md](../how-it-works/costs.md)). |
| S2 | "Alpha promotion" (sensor and switch) | "Alpha promotion time" and "Allow alpha promotion" | Two entities of one device have the same name. |

## Test (required before the items ship)

- Pass: `scripts/public_surface.py` accepts the new version, and the notes name each item in `Breaking changes`.
- Pass: after the update of one alpha satellite, its settings have the same values as before.
- Pass: the removed entities leave the registry, and Home Assistant has no new repair notice.
- Fail: a setting goes back to its default, or an entity stays as "unavailable".

## History

- 24/12: first list, from the code of `master` and the registry of the house.
