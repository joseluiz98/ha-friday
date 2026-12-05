# Bench: listening beam and channel 1 (TV-proof listening, Task 1)

Question: with the fixed listening beam on channel 0, does the auto-select output on channel 1 stay the same?

## When
- The TV is on, talking, at volume 25–30. Nobody speaks near the satellite.
- About 6 minutes (6 cycles of 30 s per routing, A then B).
- Not while any other job runs on the Pi (the verifier training included).

## Steps
1. `sudo systemctl stop friday-satelite`
2. `cd /home/jose/ha-friday/satellite/program`
3. `python3 ../../tools/satellite_measurements/listen_beam_bench.py --theta 178 --saida /home/jose/satelite/estado/bench-listen`
4. `sudo systemctl start friday-satelite`

The script always restores today's routing on exit, even when it fails.

## Result
`resultado.json` in the `--saida` folder holds the summaries of A (today) and B (listening) and the verdict:
- `canal1_igual: true` when every channel-1 RMS percentile (p20, p50, p80) differs by at most 1.0 dB and the
  selected-azimuth sector histograms overlap at least 80%. Part 1 goes on.
- `canal1_igual: false`: stop Part 1 and report to the owner. Do not change the routing by hand.

Exit status is 0 on a pass and 1 on a fail.
