"""A API, a conversa e o CLI rodam sem o builder (a imagem do container não o tem).

Roda num processo à parte que recusa qualquer `import avesrag_builder`: se um módulo do caminho
da API passar a importar o builder, o teste falha com o nome dele.
"""

import subprocess
import sys

BLOQUEIO = """
import importlib.abc, sys

class SemBuilder(importlib.abc.MetaPathFinder):
    def find_spec(self, nome, caminho=None, alvo=None):
        if nome == "avesrag_builder" or nome.startswith("avesrag_builder."):
            raise ImportError(f"{nome}: o assistant não pode depender do builder aqui")
        return None

sys.meta_path.insert(0, SemBuilder())
"""

MODULOS = (
    "avesrag_assistant.cli",
    "avesrag_assistant.api.fabrica",
    "avesrag_assistant.api.curadoria",
    "avesrag_assistant.api.retrato",
    "avesrag_assistant.chat.contexto",
    "avesrag_assistant.chat.respondedor",
    "avesrag_assistant.retrato.servico",
    "avesrag_assistant.servicos",
)


def _rodar(codigo: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", BLOQUEIO + codigo], capture_output=True, text=True, timeout=120
    )


def test_modulos_da_api_importam_sem_o_builder():
    codigo = "import importlib\nfor m in %r:\n    importlib.import_module(m)\n" % (MODULOS,)
    r = _rodar(codigo)
    assert r.returncode == 0, r.stderr[-2000:]


def test_cli_responde_sem_o_builder():
    r = _rodar(
        "from typer.testing import CliRunner\n"
        "from avesrag_assistant.cli import app\n"
        "r = CliRunner().invoke(app, ['--help'])\n"
        "assert r.exit_code == 0, r.output\n"
        "r = CliRunner().invoke(app, ['revisar-fichas'])\n"
        "assert r.exit_code == 2 and 'with builder' in r.output, r.output\n"
    )
    assert r.returncode == 0, r.stderr[-2000:]
