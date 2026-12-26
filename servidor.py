#!/usr/bin/env python3
"""Echo — voz aprovada em servidor próprio (preparado, NÃO publicado).

POST /voz {"texto": "..."} -> audio/mpeg com a receita aprovada por Wallace
em 21/12/2026: Piper pt-BR Faber, ritmo lento, pitch +18%, lowpass, eco
curto (tempero lullaby), compressão leve, dois bipes robóticos antes da
fala e loudnorm. GET /saude -> {"ok": true}.

Sem segredos: nenhuma chave é usada. Logs só com tamanho do texto e tempo.
Variáveis de ambiente: PORT (padrão 7860), PIPER_BIN, PIPER_MODEL, FFMPEG_BIN.
"""
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "7860"))
BASE = os.path.dirname(os.path.abspath(__file__))
PIPER_BIN = os.environ.get("PIPER_BIN", os.path.join(
    BASE, "..", "echo-voz-audios", "venv", "bin", "piper"))
PIPER_MODEL = os.environ.get("PIPER_MODEL", os.path.join(
    BASE, "..", "echo-voz-audios", "piper", "pt_BR-faber-medium.onnx"))
FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "ffmpeg")

MAX_CHARS = 320          # mesmo limite do endpoint atual /api/voz
TIMEOUT_S = 45           # teto por síntese; estourar -> 504 rápido
CACHE_MAX = 128
FILA_MAX = 8             # pedidos em síntese ou espera; acima disso -> 503
_cache: dict[str, bytes] = {}
_cache_lock = threading.Lock()
_synth_lock = threading.Lock()  # Piper é CPU; uma síntese por vez
_fila = threading.BoundedSemaphore(FILA_MAX)


def sintetizar(texto: str) -> bytes:
    chave = hashlib.sha256(texto.encode("utf-8")).hexdigest()
    with _cache_lock:
        if chave in _cache:
            return _cache[chave]
    with _synth_lock:
        with _cache_lock:
            if chave in _cache:
                return _cache[chave]
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "fala.wav")
            # Piper: ritmo um pouco mais lento (length-scale > 1)
            subprocess.run(
                [PIPER_BIN, "-m", PIPER_MODEL, "--length-scale", "1.08",
                 "-f", wav],
                input=texto.encode("utf-8"), check=True,
                timeout=TIMEOUT_S, capture_output=True)
            # Receita aprovada: pitch +18% (asetrate+aresample+atempo de volta),
            # lowpass suave, eco curto, compressão leve, loudnorm;
            # dois bipes robóticos (880Hz e 1320Hz) antes da fala.
            filtro = (
                "[0:a]asetrate=22050*1.18,aresample=44100,atempo=0.847,"
                "lowpass=f=6500,aecho=0.8:0.7:60:0.25,"
                "acompressor=threshold=-18dB:ratio=3:attack=5:release=120,"
                "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[voz];"
                "sine=frequency=880:duration=0.09,volume=0.25[b1];"
                "sine=frequency=1320:duration=0.09,volume=0.25[b2];"
                "anullsrc=r=44100:cl=mono,atrim=0:0.06,asplit=2[sil1][sil2];"
                "[b1][sil1][b2][sil2][voz]concat=n=5:v=0:a=1[out]"
            )
            proc = subprocess.run(
                [FFMPEG_BIN, "-v", "error", "-i", wav,
                 "-filter_complex", filtro, "-map", "[out]",
                 "-codec:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "-"],
                check=True, timeout=TIMEOUT_S, capture_output=True)
            audio = proc.stdout
    with _cache_lock:
        if len(_cache) >= CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[chave] = audio
    return audio


class Handler(BaseHTTPRequestHandler):
    timeout = 15  # cliente parado não segura a conexão

    def _cors(self) -> None:
        # CORS (21/12/2026): o app roda em outra origem (site/APK
        # WebView) e o navegador bloqueava ler o áudio sem isto —
        # conferido no ar: OPTIONS respondia 501 e nenhuma resposta
        # trazia Access-Control-Allow-Origin. Serviço público, sem
        # credencial nem segredo: "*" é o certo aqui.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/saude", "/health", "/"):
            self._json(200, {"ok": True, "servico": "echo-voz",
                             "cache": len(_cache)})
        else:
            self._json(404, {"erro": "rota não encontrada"})

    def do_POST(self):
        if self.path != "/voz":
            return self._json(404, {"erro": "rota não encontrada"})
        try:
            tamanho = int(self.headers.get("Content-Length", "0"))
            if tamanho < 0:
                raise ValueError("Content-Length negativo")
            dados = json.loads(self.rfile.read(min(tamanho, 8192)) or b"{}")
            texto = str(dados.get("texto", "")).strip()
        except Exception:
            return self._json(400, {"erro": "JSON inválido"})
        if not texto:
            return self._json(400, {"erro": "campo texto vazio"})
        if len(texto) > MAX_CHARS:
            return self._json(413, {"erro": f"máximo {MAX_CHARS} caracteres"})
        if not _fila.acquire(blocking=False):
            return self._json(503, {"erro": "voz ocupada, tenta de novo"})
        inicio = time.time()
        try:
            audio = sintetizar(texto)
        except subprocess.TimeoutExpired:
            print(f"timeout chars={len(texto)}", flush=True)
            return self._json(504, {"erro": "síntese demorou demais"})
        except Exception as e:  # sem segredo no log
            print(f"erro chars={len(texto)} tipo={type(e).__name__}", flush=True)
            return self._json(500, {"erro": "falha na síntese"})
        finally:
            _fila.release()
        print(f"ok chars={len(texto)} bytes={len(audio)} "
              f"seg={time.time()-inicio:.2f}", flush=True)
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(audio)

    def log_message(self, *args):  # silencia log padrão (sem IP/texto)
        pass


if __name__ == "__main__":
    print(f"echo-voz ouvindo na porta {PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
