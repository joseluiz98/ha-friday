# Imagem de análise do teste de cancelamento de eco (26/10/2026). Roda na VM .251 com `docker run --rm` (nunca fica no ar).
# SpeexDSP pelo ctypes (libspeexdsp1, a mesma lib que a Pi instalaria) e WebRTC AEC3 pelo livekit (AudioProcessingModule).
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libspeexdsp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /w
COPY requirements.txt /w/
RUN pip install --no-cache-dir -r requirements.txt
COPY aec.py test_aec.py /w/
ENTRYPOINT ["python", "/w/aec.py"]
