# Pipecat Gemini Live: version branches (audit of 14/12/2026)

Spec 2026-12-14 Part 7, plan Task 2. Source read: the `pipecat-ai` wheels 1.12.0 to 1.18.0 from PyPI (1.18.0 is the
newest on 14/12/2026), file `pipecat/services/google/gemini_live/llm.py`. Line numbers are 1.12.0 (the release we keep)
with 1.18.0 in brackets.

## Result

- **No release treats Gemini 4 like 3.x.** Every release from 1.12.0 to 1.18.0 has `_is_gemini_3` as
  `version is not None and version[0] == 3` (llm.py:454 [478]). `gemini-4-live` parses as (4, 0) and goes down the
  Gemini 2.5 path in the four places that gate on it.
- **Upgrading would not help Gemini 4 and would break our code**, so the pin stays at **1.12.0** and the one gate is
  overridden in our subclass (`voice_gateway/gemini_compat.py`, `FridayGeminiLiveLLMService`). From 1.13.0 on:
  - `push_frame` sends every `FunctionCallResultFrame` to the API (`_handle_function_call_result`). The volume tool
    (`bot.py`, `volume_do_satelite`) already answers Gemini itself with `scheduling=SILENT` and then calls
    `result_callback`: on 1.13+ the answer would go twice, and every `run_llm=False` result (takeover, Telegram reply,
    timers) would start reaching the model at once, a behaviour change beyond this task.
  - `LLMMessagesAppendFrame` no longer asks for a reply (`_handle_messages_append`, 1.13); `_create_single_response`
    is gone in 1.17.
  - 1.16 requires `google-genai>=3.2` (we run 2.x); 1.14 moves `adapters.schemas` to `adapters.llm.schemas` (old path
    still present) and makes `get_llm_invocation_params` async.
  Moving to a newer Pipecat is its own task, with those semantics ported and tested.

## Branches on model name or version (1.12.0)

| # | Where | Gate | Gemini 3.8 | Gemini 4 stock | Gemini 4 with the override |
|---|---|---|---|---|---|
| 1 | `_create_initial_response`, llm.py:1908 [2090] | `_is_gemini_3` | reconnect seeds history without forcing inference | forces inference on reconnect (she talks after every reconnect) | as 3.8 |
| 2 | llm.py:1916 [2098] | `_is_gemini_3` | seed sent as is | a `" "` user turn is appended when the seed ends on the assistant | as 3.8 |
| 3 | llm.py:1929 [2111] | `_is_gemini_3` | after `turn_complete=True`, `send_realtime_input(text=" ")` (3.x won't infer without realtime input) | no nudge: the opening message / first answer may stay mute | as 3.8 |
| 4 | llm.py:1937 [2119] | `_is_gemini_3` | 2.5 workaround off | `_needs_initial_turn_complete_message` armed: the next user stop sends `turn_complete=True`, racing realtime audio | as 3.8 |
| 5 | `_create_single_response`, llm.py:1971 [`_complete_turn` 1202] | `_is_gemini_3` | realtime `" "` after the content | no nudge (mute) | as 3.8 |
| 6 | `_supports_non_blocking_tools`, llm.py:534 [558] | `version < (3,0) or >= (3,8)` | True | True | True |
| 7 | `_tools_default_to_non_blocking`, llm.py:545 [570] | `>= (3,8)` | True (sync tools declared BLOCKING) | True | True |
| 8 | `_expects_interaction_status`, llm.py:473 [~501] | `"thinking" in model and >= (3,8)` | False | False (no "thinking" in the name) | False |
| 9 | `_supports_blocking_tools`, llm.py:555 [579] | `not _expects_interaction_status` | True | True | True |
| 10 | `_resolved_thinking_config`, llm.py:~510 [~535] | via #8 | no default thinking level | same | same |
| 11 | async tool warning / scheduling hint, llm.py:1152, 1448, 1996 | via #6 | NON_BLOCKING + scheduling | same | same |

No version branch in the setup message (`_connect`, llm.py:1299–1457): activity handling (`AutomaticActivityDetection`
from `GeminiVADParams`), audio transcription config, context window compression, session resumption, history config,
affective dialog and proactivity are set from our settings only. We never set affective dialog or proactivity (3.8
rejects `proactive_audio=False`). `gemini_live/stt.py`, `gemini_live/vertex/llm.py` and the RTVI processor/observer have
no Gemini version gate (the RTVI "version" is the client protocol). `services/google/utils.py`
(`gemini_api_http_options`) only exists from 1.18 and is not used by 1.12.

## Private attributes our code touches (1.12.0, unchanged by this task)

| Attribute | Our use | 1.12.0 | 1.18.0 |
|---|---|---|---|
| `_ready_for_realtime_input` | `bot.py` audio hold (`retencao.py`), `PiSpeechTurns(ready=…)` | llm.py, set by `_create_initial_response` | same name |
| `_user_audio_preroll_secs` | `whisper_mode.py:173`, `bot.py` `widen_preroll` | plain attribute | autosized from `vad_params` unless `_user_audio_preroll_secs_override` is set (our init passes `user_audio_preroll_secs`, which sets the override, so writes would survive) |
| `_session.send_tool_response`, `_completed_tool_calls` | volume tool, direct SILENT answer | present | present, but results are also sent from `push_frame` (double send) |
| `FunctionCallResultFrame`, `FunctionCallCancelFrame` (`_QUADROS_FIM_DE_FERRAMENTA`) | end of tool in the satellite path | `pipecat.frames.frames` | same |
| `GeminiVADParams` | server VAD off / silence ms | present | present |
| `AudioTranscriptionConfig` patch (`bot.py`, language codes) | input transcription language | module attribute | same |

## Tests

`voice_gateway/test_gemini_version_paths.py`, in the friday image: branches 1–9 and the setup message on
`gemini-3.8-live` and `gemini-4-live` (with and without `models/`), plus a sentinel test asserting that stock Pipecat
still treats 4 as 2.5. Without the override the 4.0 cases fail (4 tests); with it all pass. When the sentinel fails,
Pipecat fixed the gate and `gemini_compat.FridayGeminiLiveLLMService` can be removed.
