# OTA: log read that survives a corrupt log, and a notice when an alpha fails

Approved by the owner on 07/12 (two fixes plus the notice).

**Incident.** A power cut left NUL bytes in a rotated json-file log of the `friday` container. `docker logs --since`
then exits 1, `_voice_up` read that as "not healthy", and v0.4.12 was rolled back and marked `failed` with no notice.
Reproduced on a scratch container: `--since` exits 1; `--since` with a short `--tail` exits 0.

**1. Log read.** `friday_server_agent/dockerlog.py`: `friday_log(since, run, timeout) -> str | None`. First the
same command as before; only when docker exits non-zero, again with `--tail` 20000, 4000, 800, 200. Used by the
health check and by both "conversation open" fallbacks. Healthy log: behaviour unchanged. Nothing readable: not
healthy / fail closed, as before.

**2. Notice.** Whenever a release moves to `failed` (soaking or never started), exactly one Telegram notice through
the same outbox as the promotion notice:
- server rolled back: `format_withdrawn` (replaces the heavy "tries again" push, which was false there);
- attempts exhausted: `format_exhausted` plus the "left alpha" sentence;
- way back failed too: `format_rollback_failed` plus the same sentence;
- satellite rolled back: `format_withdrawn`, as before.

**3. Release.** Opens v0.4.13; its notes carry v0.4.12, which never reached the server, with its promotion gate.
