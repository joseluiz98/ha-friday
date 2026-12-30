#!/usr/bin/env bash
# 0013 (26/12): removes what the onnxruntime >= 1.29 telemetry left on the satellite (a device id and a database of
# events to send). The units now set ORT_DISABLE_TELEMETRY=1, so it is not written again. jose runs the program; root
# has one from the import check of the image build. Only that folder. Idempotent. Runs as root.
set -uo pipefail
R=${FRIDAY_OTA_ROOT:-}
for home in home/jose root; do
  d=$R/$home/.cache/Microsoft/DeveloperTools/.onnxruntime
  # a cleanup never stops an update: the old program can still write there
  rm -rf "$d" || echo "0013: could not remove $d, going on" >&2
done
echo "0013: onnxruntime telemetry files cleanup done"
exit 0
