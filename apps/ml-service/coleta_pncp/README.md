# Coleta do PNCP para o modelo

Implementa as etapas A (compras), C (itens) e D (resultados) do plano de coleta (`planejamento_dashboard/10_plano_coleta_2025T1.md`). Também monta a base de treino, com uma linha por resultado de item. O fluxo completo, com o treino, está no `Untitled1_corrigido.ipynb`.

| Arquivo | O que faz |
|---|---|
| `cliente.py` | GET com até 5 novas tentativas (2 → 32 s) em 429, 5xx e erro de rede; respeita `Retry-After`; não repete 400/404; intervalo mínimo entre chamadas |
| `armazenamento.py` | grava cada resposta como veio (`bruto/<etapa>/<execucao>.jsonl.gz`) e o andamento em `controle/controle.sqlite`; marca a unidade como concluída só depois de gravar |
| `coletor.py` | etapas A, C, D e B (contratos, opcional); a retomada refaz só o que não terminou |
| `montar.py` | junta compra, item e resultado; validação V3; chaves como texto; datas inválidas como nulas; `mapa_treino()` liga a base ao `treinamento` |
| `normalizacao.py` | descrição normalizada pelas regras do `modelo_fraude3` (células 6 e 8), sem alteração |

## O erro que este pacote corrige

O `modelo_fraude3.ipynb` (célula 2) buscava os itens em `/orgaos/{cnpj}/compras/{anoContrato}/{sequencialContrato}/itens`, com números **do contrato** na URL de compras. Esses números apontam para outra compra. Na validação do doc 13, cerca de 97% dos itens do RESULTADOS05-02 estavam ligados à compra errada.

Aqui, a coleta parte da lista de compras (etapa A) e usa `anoCompra` e `sequencialCompra` da própria compra. Cada resultado só entra na base se o `numeroControlePNCPCompra` que vem dentro dele for igual ao da compra consultada.

## Testes (offline, com respostas reais guardadas no doc 13)

```bash
cd apps/ml-service
.venv/Scripts/python.exe -m unittest discover -s coleta_pncp/tests -t .
```

A coleta real precisa do pacote `requests`, que já vem no Colab. Localmente, instale com `pip install requests`; ele ainda não está no `requirements.txt`.
