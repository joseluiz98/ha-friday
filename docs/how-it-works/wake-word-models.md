# Wake word models (how a new model is made)

This page tells how a new wake word model is made, proved and installed: diagnosis, collection, labels, cycle,
Kaggle run, proof, installation and record.

Status: after v0.5.1 (master). Last change: 23/12/2026.
Code: `tools/wakeword/` (the scripts named on this page, the Kaggle notebook, the VM images, the nightly feature cache).
Spec: house document `2026-10-24-wakeword-retrain-design.md` (not in this repository).
Plan and all measurements: house ledger `sdd/2026-10-24-wakeword-retrain/progress.md` (not in this repository).
Known problems and their fixes: the maintainer skill for wake word models (not in this repository).

## Names

| Name | Meaning |
|---|---|
| Wake word model | The openWakeWord model of one word (`<word>.onnx`). The Pi gives a score from 0 to 1 for each 80 ms frame. |
| Verifier (WakeSense) | The second check of the wake word on the Pi (`<word>_verificador.pkl`). The voice learning makes it. See [voice-turns-and-identity.md](voice-turns-and-identity.md). |
| Cycle | One complete set of clips for one word (`cycle-YYYYMMDD`). One Kaggle run learns from one cycle. |
| Positive | A clip that contains the wake word. |
| Negative | A clip that does not contain the wake word. A negative needs certainty. |
| Holdout | The clips that the model never learns from. Only the proof uses them. Old name in the code: `reserva`. |
| Side | Learning side or holdout. A clip keeps its side in all later cycles. |
| Harvest | The script that lists the clips of a satellite, scores them and transcribes them (`harvest.sh`). |
| Ruling | A label that the owner gave by name, in `rulings.json`: `falsas_ativacoes`, `verdadeiras_ativacoes`, `excluidas`, `sem_chamada`. |
| Missed-call scan | `scan_missed.sh`. It transcribes the ambient audio near the events and finds calls that did not wake the satellite. |
| Call floor | The lowest wake word threshold that a process can set: **0.2**. It is the verifier entry on the Pi and the lowest step of the nightly rule. |
| Speech negative | A negative with speech, TV or a false fire. A clip refused for no voice (`sem_voz`) or a music clip is not one. |
| Citation | Speech that contains the word but is not a call (TV, or a person who talks about the word). |
| Cut call | A call with a part of the word missing in the audio. |
| Upload marker | The id of one upload to Kaggle (`upload_id`, `<cycle>-<time>-<N>p<M>n`). The run must give it back. |
| Smoke run | A short Kaggle run (500 steps). It proves that the notebook runs end to end with this cycle. |
| Full run | The real Kaggle run: 50 000 steps, about 80 min. |
| Checkpoint | One saved state of the model during the full run (`ckpts/ckpt_NNN.onnx`). |
| Feature cache | The audio features of each ambient day, made one time on the VM (`/srv/wwt-featcache`, sets `amb<YYYYMMDD>_<satellite>`). |
| Replay | A simulation of whole ambient days with a model and the live rules of a satellite. |
| Install check | `gate.py`. It compares the current model and a candidate on the holdout. Verdicts: install, shadow, reject. |
| Ablation | A set of Kaggle runs on one cycle. Each run changes one block of clips or one weight. |

## 1. Diagnosis: is a new model necessary

**Done.** A new model is the last step. Most missed calls had other causes.

1. Read the live settings of the satellite: wake word threshold, verifier entry, verifier, patience, mode.
   The threshold process is in [voice-turns-and-identity.md §2](voice-turns-and-identity.md#2-wake-word-threshold-pi).
2. Score the missed call offline with `tools/wakeword/analysis/run.sh`. It gives the model score and the verifier score.
3. Find the stage that refused the call:
   - Model score below 0.3 with the word clear in the audio: the model. A new cycle can help.
   - Model score from 0.3 up to the threshold: the threshold.
   - Event `barrada_verificador`: the verifier.
   - No event and no audio: the capture or the microphone state (the satellite was talking).
4. For false wakes, set the word to shadow mode. The satellite records each fire and does not wake.
   Shadow clips become negatives after the labels.

Measured (MK2, 14/12): the satellite was hard to wake after a voice learning. The cause was a threshold of 0.55–0.6.
Candidate models gave no gain at threshold 0.2. No new model was necessary.

## 2. Collection

**Done.** The Pi records. The VM does all heavy work. Kaggle does the model runs.

- The Pi keeps these clips in `~/gravacoes/ativacoes/`: activations, near misses, barred, patience, shadow.
  It writes one line for each event in `eventos_palavra.ndjson`.
- Ambient audio: blocks of 5 min, 08:00–22:00, per satellite (setting "Record ambient audio").
- Each night the Pi sends its recordings to the VM (`/srv/wakeword-data/incoming/<satellite>/`).
  The Pi writes `.sync_ok` only after a complete send.
- The `.sync_ok` change and a timer at 07:00 start `friday-wwt-featcache` on the VM. It adds each complete day to the feature cache.
- The VM keeps ambient audio for 30 days. Clips for a cycle stay in `/share/wakeword-data/<word>/raw/`.
- Guided sessions (`guided_sessions.sh`) record a person who says the word after each beep.
  The beep gives the label. Use them for one noise condition (music, TV).
- Native sources for words that are rare in speech:
  - Common Voice clips cut at the word.
  - XTTS-v2 voices cloned from Portuguese speakers (Kaggle).
  - Piper pt-BR in the notebook.
  - MLS Portuguese for negatives.
- All words get the same rules (owner, 29/11). No word gets a different treatment.

## 3. Labels

**Done.** The model learns the word. The verifier judges the voice (owner, 06/11).

1. Run the harvest for each satellite: `harvest.sh <word> <work> --sat <satellite>`.
   - It reads the clips from the nightly copy on the VM. It gets from the Pi only the missing clips.
   - It removes a file without a WAV header and names it in a warning.
   - A satellite without a verifier gets scores without a verifier. The harvest never uses the verifier of another satellite.
   - It scores each clip in the scoring image of the VM. That image has the Pi versions and gives the same scores.
   - It transcribes each clip in `friday-asr:1` with Whisper **medium** or larger (owner, 25/11).
     A cache on the VM keeps the text, so a clip goes to Whisper only one time. The cache has no backup.
2. Apply the rules of `dataset_rules.py`:
   - Word transcribed in an activation, a near miss or a shadow clip, any voice: positive (owner, 06/11 and 08/12).
   - Word transcribed in the speech before an activation (`contexto`): positive only if the verifier knows the voice.
     Reason: with TV, Whisper can write the word many times.
   - Negative only with certainty that the word is not there.
   - No word in the text, but a verifier score at or above the cut: out, for all words. The owner's label has priority.
     Reason: the satellite can accept that clip as a call.
     - The cut is the call floor, or the live threshold of that word if it is lower (owner, 18/12).
       It was 0.5 until 18/12, and the MK2 wakes at 0.2.
     - The harvest reads the live threshold from the Pi with the verifier. `counts.json` gives the cut of each satellite (`corte_negativo`).
     - A harvest without the live threshold uses the call floor.
     Measured (MK1, harvest of 07/12, before rulings and call protection): negatives 3456 → 2737 with the cut at 0.2.
   - Text similar to the word, or a doubtful transcription: out.
   - Shadow clip with the word transcribed: not a negative.
   - Satellite without a verifier (before its first voice learning): its room speech is out until the owner listens to it.
     Write the files without a call in `rulings.json`, list `sem_chamada`. Then they are negatives.
3. Send the doubtful clips to the owner on a listening page. Each clip gets one answer:
   call, cut call, citation, TV or conversation, no word, no answer, don't know.
4. Use the answers:
   - Call: positive.
   - No word, TV or conversation without the word: negative.
   - Cut call, citation, don't know: out (owner, 07/12 and 08/12).
     The owner uses "don't know" for a call that a person without context cannot understand.
   - A doubtful clip stays out until the owner listens to it.
5. Write the owner's labels by name in `/share/wakeword-data/<word>/rulings.json`.
6. Find the calls that made no activation with the missed-call scan. Run it on the VM for one satellite.
   - It looks near each activation, near miss and refusal (verifier, no voice, patience).
   - It gives a clip for each word found with no activation near it, and the stage that refused it.
   - `build_ambient_calls.py` makes the positives from the clips that the owner labels as calls.
7. A fire on one satellite within ±10 s of a call to another satellite is not a false fire and not a negative.
   Reason: the MK1 hears calls to the MK2 (owner's listening, 08/12). Rule used since the cycle of 08/12.

## 4. Cycle

**Done.** Each Kaggle run starts from zero. What the model knows is in the data of all cycles.

1. Make the new cycle on the VM in `/srv/nobackup/wakeword-data/<word>/cycle-YYYYMMDD/`. This folder has no backup.
2. Run `build_dataset.py` with `--pin-from` for the manifest of every earlier cycle, `--rulings` and `--ambient`.
   A clip already seen keeps its own side. The pin is per item, not per file.
   `--extra-work` adds the harvest of a second satellite.
3. Read `por_satelite` in `counts.json`. It gives the positives, negatives and speech negatives of each satellite.
   Exit code 4 means: a satellite has positives and no speech negative. Stop. The owner must listen to clips (§3).
   Reason: in the cycle of 08/12 the MK2 had no speech negative. This is the probable cause of the extra false fires there.
4. Add the extra blocks when the cycle needs them, one script each:
   `add_native_positives.py`, `add_ambient_positives.py`, `add_synth_negatives.py`, `add_music_negatives.py`.
5. Run `carry_over.py <new> <all earlier>`. It copies earlier clips that the Pi deleted (`carry__`).
   Exit code 3 means a leak between the learning side and the holdout. Stop and find the cause.
6. Set the weights in `params/<word>.json` of the model tools:
   - `real_copies_by_tag`: copies of each clip, by filename prefix. The order of the keys is the match order.
   - `max_negative_weight`: the main control between recall and false fires.
   - `acav_train_frac`: variety of generic negatives only. The batch is fixed: 32 positives, 32 negatives, 64 ACAV.
7. Change one control in each cycle when possible. Then the cause of a change in the results is known.

## 5. Kaggle run

**Done.** Kaggle is free and authorized. Sections 2, 4, 5 and 6 run without the owner.
Only the listening of §3 and the installation of §7 wait for the owner.

1. `kaggle_run.sh <word> <cycle> --smoke`. It uploads the cycle to the private dataset.
   It waits until Kaggle serves the upload marker, then starts the run.
2. After the smoke run passes, start the full run with the same command without `--smoke`.
3. The script stops after the start. `kaggle_watch.sh` stays on the VM.
   It checks the status every 15 min and sends a Telegram message at the end (owner, 06/11). Do not poll Kaggle.
4. After the message, run `kaggle_run.sh <word> <cycle> --fetch`. It downloads the models and checks the marker in `metrics.json`.
5. The notebook exports every validated checkpoint in `models/ckpts/` with `ckpts.json`.
   The exported `<word>.onnx` is one checkpoint chosen on synthetic validation. Do not use it without the proof.

To change the notebook, change `kaggle/build_notebook.py` and its test. Do not edit the `.ipynb`.

## 6. Proof

**Done.** The decision comes from real audio, with the live rules of each satellite.

1. Score all checkpoints and the current model with `featcache.py score`.
   It uses the feature cache, so one model takes seconds.
2. Compare the current model and each candidate on the holdout (`evaluate.py`, `score_clips.py`).
   List each call that the current model wakes and the candidate loses.
3. Replay whole ambient days of each satellite. Use the live threshold, verifier, verifier entry, patience and voice check of that satellite.
   - Count the calls woken. Give calls of the learning side apart from holdout calls.
   - Count the fires without the word, per hour. Use the owner's labels or the judge.
   - Do the replay on every satellite. A new model changes all satellites.
4. Choose the checkpoint on this real audio, in a stable range of checkpoints. Do not choose on `metrics.json`.
5. Run `gate.py <eval> <metrics>`. Give its verdict with the numbers. It does not decide alone.
6. To find which block of clips helps or hurts, run an ablation (`ablation_chain.sh`, `ablation_eval.sh`).
   All variants use the same cycle and the same holdout.

Targets (openWakeWord): less than 5% missed calls and less than 0.5 false fires per hour, for the model alone.
The verifier and the voice check remove more false fires after the model.

## 7. Installation and rollback

**Done.** The owner decides each installation and each mode (spec 24/10).

1. Send the numbers of §6 to the owner. Install only after the owner's OK on these numbers.
   That OK can go against the install check.
2. Keep a copy of the current model: `<word>.onnx.bak.<date>_pre_cycleN`, on the Pi and in the master copy.
3. Copy the candidate over `<word>.onnx` on both sides. Compare the md5 of both files.
4. The Pi loads the new file at the next frame (the file time changed). The journal shows `detector_palavra`.
5. Check the first real activation and a journal without errors.

Rollback: copy the `.bak` file back. The Pi loads it at the next frame.

## 8. Record

**Done.** Each step writes one dated line in the house ledger `sdd/2026-10-24-wakeword-retrain/progress.md`.
The line has the cycle, the upload marker, the numbers, the verdict and the owner's decision.

## 9. Models in use

**Done.** Status on 18/12/2026. The MK1 and the MK2 have the same two files (md5 checked on 18/12).

| Word | Model | Installed | Result that decided it |
|---|---|---|---|
| Friday | `cycle-20261026b` | 27/10 | Owner decision against a "reject" verdict. More music negatives, same positives as cycle 2. |
| Sexta-feira | Ablation v4, checkpoint 30 | 08/11 | MK1, 03–05/11: sessions 12/12, Common Voice 13/14, replay 20/26 calls with 1 false fire in 42 h. |

Measured (ablation of "Sexta-feira", 08/11, median of 60 checkpoints each):

- Base (cycle 3 recipe, with 8 mislabeled clips removed): Common Voice 13/14, replay 14/26.
- These blocks made the results worse:
  - Piper negatives of similar words ("quarta-feira"): replay 14 → 10.
  - XTTS negatives in the same cloned voices as the positives: Common Voice 13 → 8.
  - ACAV fraction 0.4: Common Voice 10, replay 11.
- Real calls ×30: replay 20/26. This is the recipe of the model in use.

Measured ("Friday", cycle of 08/12, MK1 + MK2): no variant was installed.
All variants woke more calls, and all made more fires without the word on the MK2.

## 10. Open items

1. **The labels of the Voice clip labels page (Rótulos de voz) do not reach the cycle.** See [voice-clip-labels.md §5](voice-clip-labels.md#5-open-items).
   The cycle uses the temporary listening pages and `rulings.json`.
2. **The next "Friday" cycle needs a new MK2 harvest.** In the cycle of 08/12 the MK2 had no verifier at the harvest.
   It had 357 positives and 119 negatives, all refused for no voice. The MK2 has had a verifier since 08/12.
   A new harvest gives its speech negatives. Not run yet.
3. **The replay does not see the second beam of the MK2.** The ambient audio has only the "auto" beam.
   Activations from the "listen" beam are only in the event clips.
4. **The missed-call scan scores only the model, not the verifier.** The refusal stage comes from the Pi events.
   The ambient audio and the event file must cover the same days.
5. **The rule for calls to another satellite (§3, item 7) is not in the code.** Apply it by hand with `excluidas`.
