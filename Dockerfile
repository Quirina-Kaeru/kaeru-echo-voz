# Echo voz aprovada — imagem pronta pra publicar (NÃO publicada)
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir piper-tts==1.9.2
WORKDIR /app
# Modelo Piper pt-BR Faber (61 MB) — baixar na build ou copiar do repo
COPY modelo/pt_BR-faber-medium.onnx modelo/pt_BR-faber-medium.onnx.json /app/modelo/
COPY servidor.py /app/
ENV PIPER_BIN=/usr/local/bin/piper \
    PIPER_MODEL=/app/modelo/pt_BR-faber-medium.onnx \
    PORT=7860
EXPOSE 7860
CMD ["python3", "servidor.py"]
