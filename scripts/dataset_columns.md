# GWT-LLMs — Documentação do Dataset

**Arquivo:** `results.csv` (separador `;`, decimal `,`, encoding `utf-8-sig`)  
**Fonte:** `all.json` → `generate_csv.py`  
**Estrutura:** 1026 linhas × 33 colunas — cada linha é uma execução: `snapshot × modelo × prompt`

---

## Identificação

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `repository` | string | `entry.repository` — nome do repo GitHub (ex: `user/phonebook`) |
| `snapshot` | string | Extraído do caminho `abs_path` dos arquivos do projeto via regex `/snapshots/[data]/[id]/` — identifica o cenário BDD testado |
| `language` | string | `entry.language` — linguagem do projeto: `java`, `nodejs`, `ruby` |
| `model` | string | `mr.model_name` — identificador completo do modelo (ex: `openai/gpt-5-mini`) |
| `prompt_type` | string | `mr.prompt_type` — estratégia de prompt: `cot`, `one_shot`, `zero_shot` |

---

## Custo da chamada LLM

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `cost_usd` | float\|null | `mr.cost_usd`. Quando ausente (casos de erro LLM), recuperado via `ast.literal_eval` da string `mr.error` que contém a resposta bruta da API. **Nulo apenas para `llm_client_timeout`** (request nunca chegou ao modelo). |
| `input_tokens` | int\|null | `mr.input_tokens` — tokens do prompt enviado |
| `output_tokens` | int\|null | `mr.output_tokens` — tokens gerados (inclui reasoning tokens quando aplicável) |

---

## Pipeline de geração — etapas booleanas

Cada coluna representa uma etapa do pipeline. `null` = a etapa não foi alcançada.

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `code_valid` | bool\|null | `True` se `mr.extracted_code` não é nulo/vazio — o LLM gerou código extraível |
| `compiled` | bool\|null | Compilação bem-sucedida. Fonte: `effectiveness.compilation` ou `test_execution.compilation`. **Inferência:** se `test_executed=True`, então `compiled=True` por definição. |
| `test_executed` | bool\|null | O harness de testes foi iniciado. Fonte: `effectiveness.execution.started` ou `test_execution.started`. |
| `metrics_available` | bool\|null | Cucumber emitiu métricas de steps. Fonte: `effectiveness.execution.metrics_available` ou `test_execution.metrics_available`. Quando `False`, os campos `steps_*` e `scenarios_*` são **nulos** no CSV (os zeros no JSON são placeholders, não valores reais). |
| `functional_success` | bool\|null | **Os testes passaram de fato.** Fonte: `effectiveness.execution.functional_success`. **Inferência:** quando `execution_category=success` mas o campo indica False, força `True` (inconsistência do harness). Usar este campo — não `command_success` — para determinar se os testes passaram. |
| `command_success` | bool\|null | O processo terminou com exit code 0. Fonte: `effectiveness.execution.command_success`. **Atenção:** pode ser `False` mesmo quando os testes passaram, caso tenha ocorrido timeout após a conclusão. Usar apenas para análise de processo/infraestrutura. |
| `has_timeout` | bool | `True` quando o sinal `execution_timeout` está presente em `test_execution.classification.signals`. O resultado pode ainda ser sucesso (`functional_success=True`). |

---

## Classificação da execução

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `execution_error` | string\|null | Tag de falha gerada pela função `error_tag()`. `null` = sucesso. Ver tabela abaixo. |
| `execution_category` | string\|null | `test_execution.classification.primary_category` — categoria da classificação automática do harness. Ver tabela abaixo. |

### `execution_error` — valores possíveis

| Valor | n | Origem | Descrição |
|---|---|---|---|
| `null` | 129 | — | Execução bem-sucedida |
| `model_failure` | 371 | `classification.primary_category` | Código rodou mas testes falharam — erro no código gerado |
| `llm_output_truncated` | 286 | `mr.error` (`finish_reason=length`) | LLM atingiu limite de tokens; resposta cortada |
| `no_code_generated` | 162 | ausência de `extracted_code` | LLM respondeu sem erros mas nenhum código foi extraído da resposta |
| `exec_timeout` | 64 | sinal `execution_timeout` | Timeout durante execução dos testes. Pode coexistir com steps parcialmente passados. |
| `harness_artifact_conflict` | 5 | sinal `generated_artifact_in_load_path` | Artefato gerado conflitou com o load path do harness |
| `llm_no_code_extracted` | 5 | `mr.error` (`finish_reason=stop`) | LLM terminou normalmente mas harness não extraiu código |
| `llm_client_timeout` | 2 | `mr.error` (prefixo `TIMEOUT:`) | Timeout do cliente OpenRouter (300s) antes de receber resposta. **Custo indisponível.** |
| `llm_upstream_timeout` | 1 | `mr.error` (`error_type=timeout`) | Timeout do provider upstream (504) |
| `llm_provider_unavailable` | 1 | `mr.error` (`error_type=provider_unavailable`) | Provider indisponível. Custo recuperado via `cost_details.upstream_inference_cost`. |

### `execution_category` — valores possíveis

| Valor | n | Descrição |
|---|---|---|
| `success` | 129 | Todos os testes passaram |
| `model_failure` | 371 | Código rodou, testes falharam (erro no código gerado). **Todos têm `test_executed=True`.** |
| `infrastructure_failure` | 64 | Falha de infraestrutura (timeout de execução) |
| `harness_failure` | 5 | Falha do harness (conflito de artefato) |
| `null` | 457 | Execução nunca iniciada (LLM não gerou código ou erro de API) |

---

## Steps & Scenarios (Cucumber/Gherkin)

> **Pré-condição:** campos válidos **somente quando `metrics_available=True`** (384 linhas).  
> Quando `metrics_available=False`, esses campos são `null` no CSV — os zeros no JSON são placeholders sem significado.

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `steps_passed` | int\|null | Steps que passaram. Fonte: `effectiveness.execution.steps_passed` ou `test_execution.steps_success_count` |
| `steps_failed` | int\|null | Steps que falharam. Calculado: `steps_total - steps_passed` |
| `steps_total` | int\|null | Total de steps do cenário. Fonte: `effectiveness.execution.steps_total` ou `test_execution.steps_total_count` |
| `scenarios_passed` | int\|null | Scenarios que passaram. Fonte: `effectiveness.execution.scenarios_passed` ou `test_execution.scenarios_success_count` |
| `scenarios_failed` | int\|null | Scenarios que falharam. Calculado: `scenarios_total - scenarios_passed` |
| `scenarios_total` | int\|null | Total de scenarios. Fonte: `effectiveness.execution.scenarios_total` ou `test_execution.scenarios_total_count` |

---

## Reproduction — fidelidade ao código original

Mede o quanto o código gerado se aproxima do código **original** (ground truth), comparando as chamadas de função em cada step definition.

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `repro_precision` | float\|null | Média de precision por step: `chamadas_geradas ∩ chamadas_originais / chamadas_geradas`. Fonte: `effectiveness.reproduction.avg_precision` |
| `repro_recall` | float\|null | Média de recall por step: `chamadas_geradas ∩ chamadas_originais / chamadas_originais`. Fonte: `effectiveness.reproduction.avg_recall` |
| `repro_f1` | float\|null | Média de F1 por step (média harmônica de precision e recall). Fonte: `effectiveness.reproduction.avg_f1` |

> Range: 0.0–1.0. `null` quando a execução não foi iniciada. Threshold de "alta reprodução" usado nas análises: F1 ≥ 0.5.

---

## Evaluation — Rubric v3 (LLM judge)

Avaliação qualitativa feita por um LLM juiz, **independente da execução dos testes**. Fonte: `mr.evaluation`.

| Coluna | Tipo | Como é obtido |
|---|---|---|
| `eval_composite_score` | float\|null | Score final ponderado (0.0–1.0). `evaluation.composite_score` |
| `eval_verdict` | string\|null | Veredicto final. `evaluation.verdict`. Ver valores abaixo. |
| `score_step_coverage` | float\|null | Cobertura dos steps — todos os steps do feature foram implementados. Peso: **30%**. `evaluation.raw_scores.step_coverage` |
| `score_outcome_verification` | float\|null | Verificações de outcome — asserções corretas. Peso: **25%**. `evaluation.raw_scores.outcome_verification` |
| `score_ecosystem_consistency` | float\|null | Consistência com o ecossistema — imports e APIs corretos. Peso: **20%**. `evaluation.raw_scores.ecosystem_consistency` |
| `score_syntax_signal` | float\|null | Sinal de sintaxe — código sintaticamente válido. Peso: **15%**. `evaluation.raw_scores.syntax_signal` |
| `score_command_alignment` | float\|null | Alinhamento de comandos — uso correto dos métodos do projeto. Peso: **10%**. `evaluation.raw_scores.command_alignment` |

### `eval_verdict` — valores

| Valor | n | Descrição |
|---|---|---|
| `pass` | 128 | Score composto suficiente **e** hard checks internos do rubric aprovados |
| `fail` | 898 | Score insuficiente **ou** hard check falhou. A grande maioria (271/272 linhas com `fail`) falhou por um hard check interno do rubric (`exact_step_count`), não por score baixo. |

> **Atenção:** `eval_verdict` é uma métrica de **qualidade do código gerado** segundo o rubric, **não** de execução dos testes. Um código pode ter `functional_success=True` e `eval_verdict=fail` (e vice-versa).

---

## Casos especiais relevantes para análise

### Timeout com sucesso (14 linhas)
```
execution_category  = success
has_timeout         = True
functional_success  = True
command_success     = False   ← não usar para determinar sucesso
```
Os testes passaram, mas o processo deu timeout após a conclusão. **Sempre usar `functional_success` como indicador de sucesso.**

### model_failure com steps parciais (85 linhas)
```
execution_category  = model_failure
functional_success  = False
steps_total         > 0
steps_passed        > 0   ← código implementou parte dos steps
```
O LLM gerou código que satisfaz alguns steps mas não todos. Útil para análise de sucesso parcial.

### success sem métricas BDD (11 linhas)
```
execution_category  = success
functional_success  = True
metrics_available   = False   ← Cucumber não emitiu relatório de steps
steps_*             = null
```
Os testes passaram (confirmado pelo harness) mas o Cucumber não emitiu o relatório de steps. Contar como "100% passados" em análises de BDD.

### Custo indisponível (2 linhas)
```
execution_error = llm_client_timeout
cost_usd        = null
```
O request nunca chegou ao modelo (timeout do cliente em 300s).
