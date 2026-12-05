"""Gera os quadros da animação do "Montar o retrato da ave" na escolha do início (A5.9).

A animação mostra o desenho de verdade da tela do retrato (o passarinho de `retrato_modelos.js`,
ilustração do Bird Album, CC BY 4.0) sendo pintado parte por parte. Cada quadro é pintado pelo
próprio `retrato.js` (`AvesRetrato.pintar`, a mesma regra da tela), num Chromium sem tela, e gravado
em `web/static/animacao/`. A página inicial só cruza as imagens com CSS: não carrega os modelos.

Rode de novo quando os desenhos (`retrato_modelos.js`) ou as cores (`HEX` do `retrato.js`) mudarem.
O script mostra o centro de cada parte tocada, que o `retrato.css` usa nas posições do "dedo".

    poetry run python scripts/gerar_animacao_retrato.py
"""

from __future__ import annotations

import base64
import functools
import http.server
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / "src" / "avesrag_assistant" / "web"
DESTINO = WEB / "static" / "animacao"
SILHUETA = "passarinho"
LARGURA = 336  # o dobro do que a página mostra, para telas de alta densidade

# um bem-te-vi simplificado, pintado na ordem dos toques da animação: cabeça, peito, asas, cauda
BASE = {"olho": ["preto"], "bico": ["preto"]}
PASSOS = [
    ("cabeca", {"cabeca": ["preto"]}),
    ("peito", {"peito": ["amarelo"], "barriga": ["amarelo"]}),
    ("asas", {"asas": ["marrom"], "dorso": ["marrom"]}),
    ("cauda", {"cauda": ["marrom"], "garganta": ["branco"]}),
]


class Silencioso(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:  # noqa: ANN002
        pass


def pinturas() -> list[dict[str, list[str]]]:
    atual = dict(BASE)
    saida = [dict(atual)]
    for _, cores in PASSOS:
        atual.update(cores)
        saida.append(dict(atual))
    return saida


def main() -> None:
    manipulador = functools.partial(Silencioso, directory=str(WEB))
    servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), manipulador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{servidor.server_address[1]}"
    try:
        with sync_playwright() as p:
            navegador = p.chromium.launch()
            pagina = navegador.new_page()
            pagina.goto(base + "/")
            pagina.add_script_tag(url="/static/retrato.js")
            r = pagina.evaluate(
                "([s, p, l]) => window.AvesRetrato.pintar(s, p, l)", [SILHUETA, pinturas(), LARGURA]
            )
            navegador.close()
    finally:
        servidor.shutdown()
    DESTINO.mkdir(exist_ok=True)
    for i, url in enumerate(r["quadros"]):
        dados = base64.b64decode(url.split(",", 1)[1])
        (DESTINO / f"retrato_{i}.webp").write_bytes(dados)
        print(f"retrato_{i}.webp  {len(dados) / 1024:.1f} KB")
    print("centro das partes tocadas (left e top no retrato.css):")
    for parte, _ in PASSOS:
        x, y = r["centros"][parte]
        print(f"  {parte:7s} {x * 100:5.1f}%  {y * 100:5.1f}%")


if __name__ == "__main__":
    main()
