"""Testes do serviço de voz (kaeru-echo-voz). Não precisa de Piper nem ffmpeg: a síntese é simulada.
Uso: KAERU_VOZ=/caminho/kaeru-echo-voz python3 voz_test.py"""
import http.client, json, os, socket, sys, threading, time, unittest
sys.path.insert(0, os.path.abspath(os.environ.get("KAERU_VOZ", ".")))
import servidor
from http.server import ThreadingHTTPServer


class Voz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real = staticmethod(servidor.sintetizar)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Handler)
        cls.srv.daemon_threads = True
        cls.porta = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    def setUp(self):
        servidor.sintetizar = lambda t: b"mp3"

    def tearDown(self):
        servidor.sintetizar = self.real

    def pedir(self, metodo, rota, corpo=None):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=5)
        c.request(metodo, rota, corpo)
        r = c.getresponse()
        return r.status, r.read(), dict(r.getheaders())

    def test_saude(self):
        self.assertEqual(self.pedir("GET", "/saude")[0], 200)

    def test_rota_desconhecida(self):
        self.assertEqual(self.pedir("GET", "/x")[0], 404)
        self.assertEqual(self.pedir("POST", "/x", "{}")[0], 404)

    def test_fala_ok_com_cors(self):
        s, corpo, h = self.pedir("POST", "/voz", json.dumps({"texto": "oi"}))
        self.assertEqual((s, corpo, h["Content-Type"]), (200, b"mp3", "audio/mpeg"))
        self.assertEqual(h["Access-Control-Allow-Origin"], "*")

    def test_preflight(self):
        self.assertEqual(self.pedir("OPTIONS", "/voz")[0], 204)

    def test_entradas_invalidas(self):
        for corpo, esperado in (("{", 400), ("[]", 400), ('{"texto":"  "}', 400), (json.dumps({"texto": "a" * 321}), 413)):
            self.assertEqual(self.pedir("POST", "/voz", corpo)[0], esperado, corpo[:20])

    def test_erro_na_sintese(self):
        def quebra(_):
            raise RuntimeError("segredo")
        servidor.sintetizar = quebra
        s, corpo, _ = self.pedir("POST", "/voz", '{"texto":"oi"}')
        self.assertEqual(s, 500)
        self.assertNotIn(b"segredo", corpo)

    def test_content_length_negativo_nao_prende_conexao(self):
        with socket.create_connection(("127.0.0.1", self.porta), timeout=3) as s:
            s.sendall(b"POST /voz HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n")
            try:
                resposta = s.recv(100)
            except socket.timeout:
                self.fail("conexão ficou presa esperando dados")
        self.assertIn(b"400", resposta)

    def test_conexao_parada_tem_limite(self):
        self.assertIsNotNone(servidor.Handler.timeout, "sem timeout: cliente parado segura uma thread para sempre")

    def test_fila_de_sintese_tem_limite(self):
        solta = threading.Event()
        servidor.sintetizar = lambda t: (solta.wait(4), b"mp3")[1]
        codigos = []
        ts = [threading.Thread(target=lambda i=i: codigos.append(self.pedir("POST", "/voz", json.dumps({"texto": f"t{i}"}))[0])) for i in range(20)]
        [t.start() for t in ts]
        time.sleep(1)
        solta.set()
        [t.join() for t in ts]
        self.assertIn(503, codigos, "20 pedidos ao mesmo tempo entraram todos na fila")
        self.assertIn(200, codigos)


if __name__ == "__main__":
    unittest.main()
