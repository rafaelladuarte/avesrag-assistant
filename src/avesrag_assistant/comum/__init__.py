"""O que o assistant usava do builder, replicado aqui para rodar sozinho (num container).

O builder continua a fonte da verdade do vocabulário, dos modelos da ficha e dos nomes das
collections: o assistant lê o banco que ele monta. Os arquivos de `config/compartilhado/` são
cópias dos do `config/` do builder, refeitas por `scripts/sincronizar_builder.py`, e o teste
`tests/test_replica_builder.py` confere as cópias (arquivos e código) quando o builder está na
pasta ao lado; sem ele, o teste é pulado.
"""
