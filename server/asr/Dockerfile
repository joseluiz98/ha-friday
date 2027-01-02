# Imagem de transcrição sob demanda (24/10/2026). Nunca fica rodando: run.sh usa `docker run --rm`.
# Modelos do Whisper ficam no volume /models (persistente na VM, fora da imagem).
FROM python:3.12-slim
# onnxruntime >= 1.29 sends telemetry to Microsoft at import
ENV ORT_DISABLE_TELEMETRY=1
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY transcribe.py /app/transcribe.py
ENTRYPOINT ["python", "/app/transcribe.py"]
