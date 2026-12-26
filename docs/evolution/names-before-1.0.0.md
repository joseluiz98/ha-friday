# Names and removals before 1.0.0

**Status:** decided (owner, 26/12/2026). Not in the code yet. Planned for `0.6.0`.

The rule of the owner (26/12): **names are always in English.** The project moves to it step by step.
The breaking release before 1.0.0 is the moment to do it for all public names.

## Why now

- From 1.0.0 on, a removed or renamed entity, service, event or setting makes the next version 2.0.0 ([releasing.md](../releasing.md#which-number-to-bump)).
- Before 1.0.0, the same change costs only a new `0.MINOR`.
- From v0.5.1 to 24/12, nothing was removed or renamed (`scripts/public_surface.py`).
- No automation, script, dashboard or package of the house uses the names of group 1 (search of 24/12).

All items go into one release, `0.6.0`, before the week of the [final test](../final-test-1.0.0.md).
It comes after v0.5.2 and after the pull requests that are open in the same files.

## 1. Entities, settings and answers

| # | Today | Change | Reason |
|---|---|---|---|
| N1 | Setting `wakeword_<name>_sensitivity` (`friday.set_setting`) | `wakeword_<name>_threshold` | The name says the opposite. A higher value makes the satellite **less** easy to wake. The screen already says "threshold". |
| N2 | Answers of `friday.announce`: `vou_tocar`, `na_fila`, `calado`, `expirado`, `reenviando`, `sem_suporte`, `sem_satelite`, `erro` | `playing`, `queued`, `do_not_disturb`, `expired`, `retrying`, `not_supported`, `unknown_satellite`, `error` | An automation can read these answers. The change is at the source: satellite, gateway, Home Assistant and the brain skill that reads them. |
| N3 | Switch `beam_lock` on the page of the MK2 | Remove the entity. Keep the setting in "Advanced". | With two-beam listening on (the default), it has no effect. MK2, 17/12 to 24/12: none of the 174 conversations used it. |
| N4 | Number `xvf_sys_delay` on the page of the MK2 | Remove the entity. Keep the setting in "Advanced". | It is an engineering value. A wrong value makes the echo cancellation worse. |
| N5 | Sensor `memory_views_mode` on the server | Remove | It showed the arm of a test that ended on 11/11. The value is always `on`. |
| N6 | Setting `volume_sons` on the satellites | Remove, with a migration that deletes the key | The program never used it. |

For N2, the gateway accepts the old answers too, until no satellite runs a release before `0.6.0`.

## 2. Settings of the satellite (`config.json`)

The Portuguese names change. A numbered migration does it, so the owner has no step. Names that are in English already stay.
The table is the proposal for the plan. The plan can correct a word, not the rule.

| Today | New name |
|---|---|
| `espera_inicial_s`, `espera_resposta_s`, `cerebro_fim_s` | `initial_wait_s`, `reply_wait_s`, `brain_end_wait_s` |
| `continuacao_s` | `follow_up_window_s` |
| `limiar_palavra`, `limiar_palavra_manual` | `wake_threshold`, `wake_threshold_manual` |
| `limiar_voz_palavra`, `janela_voz_palavra` | `wake_voice_threshold`, `wake_voice_window` |
| `verificador`, `limiar_verificador` | `verifier`, `verifier_threshold` |
| `modo_friday`, `palavras_extras` | `friday_mode`, `extra_wake_words` |
| `nome`, `arquivo`, `limiar`, `limiar_manual`, `modo` (in each extra word) | `name`, `file`, `threshold`, `threshold_manual`, `mode` |
| Values `ativa`, `sombra`, `desligada` | `active`, `shadow`, `off` |
| `volume_alertas` | `alarm_volume` |
| `nao_perturbe`, `mudo` | `do_not_disturb`, `mute` |
| `sons`, `sons_turno` | `sounds`, `turn_sounds` |
| `comodo` | `room` |
| `gravar_ativacoes`, `gravar_ambiente_ate`, `gravar_ambiente_janela` | `record_activations`, `record_ambient_until`, `record_ambient_window` |
| `pre_gravacao_s` | `pre_roll_s` |
| `endereco_friday`, `agente_url`, `porta_local`, `senha_porta_local` | `gateway_address`, `agent_url`, `local_port`, `local_port_password` |
| `eco_portao_db`, `xvf_conversa_canal0` | `echo_gate_db`, `xvf_conversation_channel0` |

Conditions:

1. **A rollback must not lose a setting.** The update keeps no copy of `config.json`, so an older program would find no name that it knows.
   It would then use the defaults for the threshold, mute, do not disturb and the room.
   Thus the migration adds the new names and keeps the old ones. A later release deletes the old ones.
2. **An older image must still pair.** The satellite of an old image runs the old program with the current agent until its first update.
   The agent reads the two names. `tests/contract/` has the test.
3. **After 1.0.0**, a setting that a numbered migration renames is not a breaking change. `scripts/public_surface.py` must know this rule.

## 3. Voice tools

13 of the 27 voice tools have Portuguese names. They change too (owner, 26/12). The names of their parameters change with them.

| Today | New name |
|---|---|
| `criar_timer`, `consultar_timers`, `cancelar_timer`, `parar_timers` | `create_timer`, `list_timers`, `cancel_timer`, `stop_timers` |
| `perguntar_ao_cerebro` | `ask_brain` |
| `encerrar_conversa` | `end_conversation` |
| `mandar_resposta_pelo_telegram` | `send_answer_by_telegram` |
| `nao_perturbe` | `set_do_not_disturb` |
| `volume_do_satelite` | `set_volume` |
| `definir_comodo` | `set_room` |
| `instalar_atualizacao` | `install_update` |
| `aprendizagem_de_voz`, `comecar_aprendizagem_de_voz` | `voice_learning`, `start_voice_learning` |

The name of a tool is part of what the model reads. A new name can change which tool it selects. Thus:

1. A measurement compares today's names with the new names, with the same requests. It costs money, so it needs the owner's OK with a price first.
2. Pass: the new names are not worse in the correct tool, the correct values and the silent answers.
3. If one tool fails, only that tool keeps its name until a better one passes. It does not stop 1.0.0.
4. Two of the names (`criar_timer`, `volume_do_satelite`) are in the stored taught routines. The release changes them there too.
5. The gateway also accepts the old names in a stored routine.

## 4. Stay as they are

| Name | Why it stays |
|---|---|
| The satellite id in each entity id | A satellite can move to another room. An id with the room would then be wrong. |
| `brl` in the cost and budget names | It is the currency code. The names do not say Gemini, so they stay correct with Claude. |
| `voice_enabled`, `voice_gate`, `continuous_speech_limit`, `reset_home` | The screen shows other words, but the ids are in English and are not wrong. |
| Event `friday_change` | The logbook uses it to say who made a change. |
| Service `set_alpha_promotion` and switch `ota_alpha_promotion_allowed` | The service can select a tag. The switch cannot. |
| The pairing by hand of the MK1 (the local password) | It stays in all `1.x` versions (owner, 26/12). To remove it, the owner must pair that satellite again. |
| Names inside the code (variables, modules, log lines) | They are not public. They change step by step, with the work on each file. |

## 5. Names on the screen

These are not breaking changes. The entity id comes from the key, not from the name on the screen. They come in the same release.
Part C of the [final test](../final-test-1.0.0.md) can add more.

| # | Today | New name (owner, 26/12) | Reason |
|---|---|---|---|
| S1 | "Gemini cost ...", "Gemini monthly budget" | "Model cost ...", "Monthly model budget" | The values include Claude ([costs.md](../how-it-works/costs.md)). |
| S2 | "Alpha promotion" (sensor and switch) | "Alpha promotion time" and "Allow alpha promotion" | Two entities of one device have the same name. |

## Test (required before the items ship)

- Pass: `scripts/public_surface.py` accepts the new version, and the notes name each item in `Breaking changes`.
- Pass: after the update of one alpha satellite, its settings have the same values as before.
- Pass: the removed entities leave the registry, and Home Assistant has no new repair notice.
- Pass: a rollback from `0.6.0` to the release before it keeps the threshold, mute, do not disturb, the room and the volume.
- Pass: a taught routine that starts a timer or sets the volume still works.
- Fail: a setting goes back to its default, or an entity stays as "unavailable".

## History

- 24/12: first list, from the code of `master` and the registry of the house.
- 26/12: the owner accepted the list and decided that all names are in English, also the Pi settings and the voice tools.
