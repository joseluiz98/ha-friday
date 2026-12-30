# The base of the tests of a Python set (python_tests.py): everything that is not one of the libraries under test.
# The test containers have no network, so it is here. It is built again when this file changes.
FROM python:3.13-slim-trixie
# onnxruntime >= 1.29 starts an uploader of telemetry at import
ENV ORT_DISABLE_TELEMETRY=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl libportaudio2 libusb-1.0-0 libasound2t64 libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest==9.0.3 pytest-asyncio==1.4.0 pytest-socket==0.8.1
# without its aiohttp: the one of the set is the one under test
RUN pip install --no-cache-dir --no-deps pytest-aiohttp==1.1.1
# openWakeWord keeps its feature models outside the wheel. The .tflite ones are for LiteRT, as on a satellite
RUN mkdir /opt/oww && cd /opt/oww \
    && curl -fsSL -o melspectrogram.onnx https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/melspectrogram.onnx \
    && curl -fsSL -o embedding_model.onnx https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/embedding_model.onnx \
    && curl -fsSL -o melspectrogram.tflite https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/melspectrogram.tflite \
    && curl -fsSL -o embedding_model.tflite https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/embedding_model.tflite \
    && printf '%s  %s\n' \
       96fa0adccb6e8cf95cb14465409a1a2898ee4a96a85bb9ed3c7eb0e68bf163e8 melspectrogram.tflite \
       c0aea21eb84a4ce90a08c870da41b7a7173b45269e6a3207c71d67c40f3a59d8 embedding_model.tflite \
       ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f melspectrogram.onnx \
       70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f embedding_model.onnx | sha256sum -c
