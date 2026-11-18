"""
Revisão humana (Etapa 4 do plano de refatoração).

O motor só auto-concilia o que passa no gate de confiança. Todo o restante
vira sugestão na fila — e é o analista quem decide. Este pacote guarda essas
decisões em SQLite (persistência por conjunto de arquivos), com status,
analista, comentário, ajuste e histórico.

Uso básico:

```python
from conciliacao.review import FilaRevisao

with FilaRevisao("revisoes.db") as fila:
    fila.sincronizar(resultado)            # chamado pelo pipeline
    fila.decidir_por_linhas("1:1", [12], [8],
                            status="aprovado", analista="Maria",
                            comentario="Conferido no extrato")
```

CLI: `python -m conciliacao.review --help`.
"""

from conciliacao.review.store import (
    STATUS_DECIDIDOS,
    STATUS_REVISAO,
    ArmazemRevisao,
    RevisaoRegistro,
    chave_sugestao,
    exibir_status,
    linhas_de,
)
from conciliacao.review.fila import FilaRevisao
from conciliacao.review.excel import reexportar_decisoes

__all__ = [
    "FilaRevisao",
    "ArmazemRevisao",
    "RevisaoRegistro",
    "STATUS_REVISAO",
    "STATUS_DECIDIDOS",
    "chave_sugestao",
    "exibir_status",
    "linhas_de",
    "reexportar_decisoes",
]
