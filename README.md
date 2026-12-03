# AvesRAG Assistant

![cover](docs/images/avesrag.jpg)

Assistente que identifica aves do Cerrado a partir de uma descrição em texto ("do tamanho de um pardal, barriga amarela, uma faixa branca em cima do olho"). Ele conversa com a pessoa até ter informação suficiente, busca as espécies candidatas na base montada pelo [avesrag-dataset-builder](https://github.com/rafaelladuarte/avesrag-dataset-builder) e apresenta 3 candidatas para confirmar. O cruzamento com as observações recentes do eBird na região vem no Assistant 3.

> **Esta é a v2, em construção.** A v1 (Streamlit + Groq + MinSearch + PostgreSQL, feita para o LLM Zoomcamp) está no último commit da `main` antes da reescrita: [`0cb81ef`](https://github.com/rafaelladuarte/avesrag-assistant/tree/0cb81ef).

## Estado

| Marco | Entrega | Situação |
| --- | --- | --- |
| Assistant 1 | retriever (busca vetorial + reordenação por atributos) e conjunto de avaliação | concluído |
| Assistant 2 | extrator de atributos, sugestões de espécies, perguntas e orquestrador, pela linha de comando; página local para sessões moderadas | implementado; o teste com pessoas é o beta fechado |
| Assistant 3 | geocodificação, eBird como bônus no ranking e redator da resposta | — |
| Assistant 4 | API FastAPI, guardrails e sessões | parcial: API do beta fechado por convite, limites de uso, sessões no MongoDB com TTL, guardrails de entrada (tamanho, injeção, moderação, escopo) e a saída do `c02` conferida; falta a saída do redator `c03` |
| Assistant 5 | página web | enxuto: conversa, cartões com foto e crédito, Explorar aves, ficha da espécie (com o mapa "Onde ocorre no Brasil": a frequência no eBird por região imediata, calculada no builder), créditos, privacidade e a curadoria das fichas por convite |

## Como funciona

Um orquestrador determinístico (máquina de estados) conduz a conversa. O LLM aparece só em quatro pontos, sempre com saída JSON validada por Pydantic e sem decidir o fluxo:

1. **extrair** os atributos de cada mensagem, no vocabulário da base (`c01_extrator`);
2. **sugerir** espécies para a descrição (`c04_candidatas`): os nomes são conferidos contra as fichas, e as que existem ganham um bônus no ranking, nunca um filtro;
3. **redigir** a pergunta que o código escolheu (`c02_pergunta`);
4. **redigir** a resposta final (`c03_redator`, Assistant 3).

A busca usa o `$vectorSearch` do MongoDB e reordena as candidatas pelos atributos observados: o que bate na ficha da espécie ganha pontos, o que conflita perde, e o que a ficha não cita é neutro. Depois de cada mensagem, a busca roda de novo, e o código pergunta o atributo que mais separa as 10 candidatas da vez (até 3 perguntas). Então mostra as 3 primeiras; num "não", elas saem e a conversa segue, até 2 rodadas.

## Requisitos

- Python 3.13 e [Poetry](https://python-poetry.org/) 2.
- O banco montado pelo [avesrag-dataset-builder](https://github.com/rafaelladuarte/avesrag-dataset-builder): o MongoDB dele de pé com a base do piloto (veja o README dele), ou o Atlas com a base publicada. O assistant só lê esse banco (e, na curadoria, grava as correções).
- O builder **não** é dependência para rodar: o que o assistant usa dele (modelos da ficha, vocabulário, nomes das collections e dos índices, a interface do LLM, a validação das correções) está replicado em `src/avesrag_assistant/comum/`, e os arquivos de configuração dele em `config/compartilhado/`. Ele só é preciso, clonado ao lado, para as ferramentas de desenvolvimento: o `revisar-fichas`, os scripts de análise e o teste que confere as cópias (`poetry install --with builder`).

```
pasta/
├── avesrag-dataset-builder/   # só para desenvolvimento
└── avesrag-assistant/
```

- Uma chave da OpenAI, para os embeddings das consultas (`text-embedding-3-large`) e o LLM do chat (`gpt-5.4-mini` no `c01_extrator` e `gpt-6-luna` no `c02_pergunta` e no `c04_candidatas`; ver `RUNBOOK.md` §8).

## Instalação

```bash
cd avesrag-assistant
poetry install                  # o que roda: API, conversa, busca, avaliação
poetry install --with builder   # + as ferramentas de desenvolvimento (builder na pasta ao lado)
cp .env.example .env            # preencha OPENAI_API_KEY e a MONGODB_URI do builder
```

## Container

A API e a página do beta rodam num container simples (`Dockerfile`, `docker-compose.yml`), sem o builder:

```bash
poetry run avesrag-assistant convite criar <nome>   # gera o config/convites.json (montado só para leitura)
docker compose up -d --build                        # http://127.0.0.1:8000/ (PORTA=8001 para outra porta)
docker compose logs -f api
docker compose down
```

O `docker-compose.yml` lê a `OPENAI_API_KEY` do `.env` e chega ao MongoDB do builder pela porta publicada na máquina (`MONGODB_URI_CONTAINER`, padrão `mongodb://host.docker.internal:27018/?directConnection=true`; para o Atlas, a URI `mongodb+srv://`). No container, caches, limites, uso e pausa ficam no MongoDB (`ARMAZENAMENTO=mongo`), a curadoria vem desligada (`CURADORIA_HABILITADA`) e o chat da espécie entra, como no `servir` local (`chat_especie.ligado` no `config/api.yaml`). A porta só aceita conexões desta máquina: o acesso de fora continua pelo túnel com HTTPS, e o IP de quem chama vem do `X-Forwarded-For` só quando a conexão chega da rede do Docker (`PROXIES_CONFIAVEIS`).

## Comandos

```bash
poetry run avesrag-assistant --help

# Busca
poetry run avesrag-assistant buscar "barriga amarela e sobrancelha branca" \
    --atributos '{"cores_por_parte": [{"parte": "barriga", "cor": "amarelo"}], "marcas": ["sobrancelha"]}'
poetry run avesrag-assistant buscar "..." --modo hibrido --sugestoes   # o modo da conversa
poetry run avesrag-assistant buscar "bem-te-vi" --modo degradado        # por palavras, sem embedding

# Conversa
poetry run avesrag-assistant extrair "ave pequena, barriga amarela"     # os atributos de uma mensagem
poetry run avesrag-assistant conversar                                  # no terminal; --sessao <id> retoma

# Avaliação
poetry run avesrag-assistant avaliar --uso calibracao --modo hibrido --sugestoes
poetry run avesrag-assistant simular --uso calibracao --sugestoes --calibrado --sementes 0,1,2   # perguntas, usuário simulado
poetry run avesrag-assistant avaliar --uso teste --origem foto --sugestoes --extrator           # o número oficial do teste
poetry run avesrag-assistant comparar a.tsv b.tsv   # diferença pareada do top 3, com o intervalo por espécie

# Beta fechado: API e página (só 127.0.0.1; túnel por fora)
poetry run avesrag-assistant convite criar <nome> [--curadoria]   # o token aparece uma vez só
poetry run avesrag-assistant servir [--porta 8000] [--sessoes mongo|arquivo]
poetry run avesrag-assistant pausa ligar|desligar|estado             # tira o beta do ar sem derrubar o servidor
poetry run avesrag-assistant guardrails     # teste adversarial da API (avaliacao/guardrails.yaml)
poetry run avesrag-assistant revisar-fichas # fichas para revisão manual → avaliacao/revisao_fichas.csv

# Teste com pessoas: o beta (as sessões moderadas foram encerradas em 27/11)
poetry run avesrag-assistant moderar        # página em http://127.0.0.1:8765/
poetry run avesrag-assistant sessoes        # resultado das sessões moderadas (encerradas em 27/11)
poetry run avesrag-assistant beta           # relatório do beta fechado (conversas, confirmações, votos)
poetry run avesrag-assistant sortear-aves   # as aves e as fotos das sessões (já sorteadas)
```

- `buscar` mostra as candidatas com a nota final, a nota da busca, os pontos, o bônus de sugestão e o que bateu, conflitou ou falta na ficha. Modos: `vetor`, `filtros_duros`, `reordenado`, `hibrido` (o padrão, o da conversa) e `degradado`.
- `avaliar` mostra top 1, top 3, top 10 e a posição mediana da espécie esperada por modo e grava o detalhe por caso em `reports/avaliacao/avaliacao.tsv` (use `--tsv` nas execuções parciais).
- `simular` mede as perguntas com um usuário que responde pela ficha da espécie certa, com ou sem erros na proporção medida nos formulários.
- `conversar` e `moderar` guardam cada sessão em `reports/sessoes/<id>.json`; as sessões moderadas também em `reports/sessoes_moderadas/sessoes_moderadas.tsv`.
- Os embeddings e as respostas do LLM ficam em cache (`reports/cache_embeddings.json`, `reports/cache_llm.json`): rodar de novo não chama a API.

## Resultados (calibração, 24/11)

Top 3 das 50 descrições escritas por pessoas (formulários), com a espécie certa entre as 3 primeiras:

| Etapa | Top 3 |
| --- | --- |
| busca com os atributos anotados | 10% |
| + sugestões de espécies pelo LLM | 44% |
| + 3 perguntas, usuário simulado sem erro | 70% |
| + 3 perguntas, usuário simulado com os erros dos formulários | 56% |

Esses casos foram usados para ajustar o ranking e as perguntas, então os números são otimistas. As 18 sessões moderadas de 24/11, com outras aves e antes das correções das fichas, acertaram 22%. Depois da revisão das fichas e do bico medido (28/11), a calibração ficou em 50% sem perguntas. A meta do piloto (a espécie certa entre as 3 primeiras em 70% das descrições) vai ser medida num conjunto de teste reservado, com aves e fotos fora da calibração.

## Configuração

| Arquivo | O que define |
| --- | --- |
| `config/ranking.yaml` | pesos da reordenação por atributo, busca vetorial, modo `hibrido` e bônus das sugestões |
| `config/conversa.yaml` | perguntas (quantas, quais atributos, como pedir), regra para mostrar as candidatas, rodadas de confirmação e o usuário simulado |
| `config/prompts/` | prompts do chat: `c01_extrator`, `c02_pergunta`, `c04_candidatas` |
| `avaliacao/casos.yaml` | conjunto de avaliação: as descrições, a espécie esperada, os atributos anotados (o gabarito do extrator), a origem e o uso (`calibracao` ou `teste`) |
| `avaliacao/especies_sessoes.csv` | as 20 aves e fotos das sessões moderadas, fora da calibração |
| `config/compartilhado/` | cópias do `config/` do builder (vocabulário, regras de bico, silhueta e mídia, faixas do mapa); `poetry run python scripts/sincronizar_builder.py` as refaz depois de uma mudança no builder |
| `.env` | `OPENAI_API_KEY`, `MONGODB_URI`, `MONGODB_DATABASE`, `EMBEDDING_MODEL`, `LLM_MODEL`; opcionais `ARMAZENAMENTO`, `CURADORIA_HABILITADA`, `PROXIES_CONFIAVEIS` e, para as ferramentas de desenvolvimento, `BUILDER_DIR` |

## Desenvolvimento

```bash
poetry run pytest                    # unitários: sem .env, sem rede, sem MongoDB
                                     # (com --with builder, também confere as cópias do builder)
poetry run pytest -m integration     # precisa do MongoDB do builder de pé
poetry run python scripts/sincronizar_builder.py [--conferir]   # recopia o config/ do builder
poetry run ruff check src tests && poetry run ruff format --check src tests
poetry run pre-commit install
```

O código, as mensagens e os testes são escritos em português.

## Licença

MIT. Veja [LICENSE](LICENSE).
