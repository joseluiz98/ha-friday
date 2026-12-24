# Imagem de transcrição sob demanda (24/10/2026). Nunca fica rodando: run.sh usa `docker run --rm`.
# Modelos do Whisper ficam no volume /models (persistente na VM, fora da imagem).
FROM python:3.12-slim
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY transcribe.py /app/transcribe.py
ENTRYPOINT ["python", "/app/transcribe.py"]
