# GWT-Light: LLM Baseline Replication

This repository provides the experiment pipeline for generating and evaluating **Cucumber step definitions** from Gherkin scenarios and project context. The baseline uses **MiniMax M2.5** and **GPT-5 mini** through **OpenRouter**, with zero-shot, one-shot, and chain-of-thought (CoT) prompts for Java, Node.js (JavaScript/TypeScript), and Ruby.

The reference experiment contains **171 scenario snapshots from 20 repositories**, with **1,026 generation attempts**: one attempt for each snapshot × model × prompt combination. This guide covers regenerating the baseline CSV from recorded results and rerunning generation and tests.

## Baseline configuration

| Setting | Value |
| --- | --- |
| Dataset | GWT-Light, using the 171 snapshots recorded in `out/all.json` |
| Snapshot distribution | 44 Java, 38 Node.js, 89 Ruby |
| Provider | OpenRouter |
| MiniMax model ID | `minimax/minimax-m2.5` |
| OpenAI model ID | `openai/gpt-5-mini` |
| Prompt strategies | `cot`, `one_shot`, `zero_shot` |
| Attempts per snapshot | 6: two models × three prompts |
| Execution order | Sequential; MiniMax then GPT-5 mini, each with `cot`, `one_shot`, `zero_shot` |
| Temperature | `0.7` |
| Output limit | `max_tokens=3000` |
| LLM timeout | `300000` ms (5 minutes) per request |
| Test timeout | `300000` ms (5 minutes) per test command |
| Functional evaluation | Enabled; generated code is tested in its project snapshot |

Model IDs are configured in [models_config.py](src/models/models_config.py). Request parameters are set in [openrouter_provider.py](src/infra/openrouter_provider.py). The provider ignores the configuration's `think` flag, so `think=False` does not establish that provider-side reasoning is disabled. CoT is a prompt strategy requesting private planning and a code-only answer.

## Required artifacts

For **CSV regeneration**, only Python and the reference `out/all.json` are needed. The converter uses the Python standard library and makes no API calls.

For a **new experiment run**, obtain the matching GWT-Light metadata, original project checkouts, and executable scenario snapshots. The runner does not download or construct snapshots. Dataset construction and selection are maintained in the companion projects [GWT executable dataset](https://github.com/gwt-llms-research/gwt-executable-dataset) and [Given-When-Then Verified Lite](https://github.com/gwt-llms-research/given-when-then-verified-lite).

Arrange the replication files as follows:

```text
approach/
├── data/
│   └── GivenWhenThenVerifiedLite.jsonl   # GWT-Light source metadata
├── out/
│   ├── all.json                         # Recorded 171-snapshot baseline
│   ├── all_summary.json                 # Recorded aggregate results
│   └── baseline.csv                     # CSV generated from all.json
├── scripts/json_to_csv_consolidated.py
├── src/
└── requirements.txt

# Project checkouts and snapshots may be stored outside approach/:
original/<repository>/...
snapshots/<repository>/<snapshot_id>/...
```

Large datasets and results under `data/` and `out/` are ignored by Git. A source-only clone or GitHub source archive therefore does **not** include the full replication data. Obtain these files from the accompanying replication archive and place them at the paths above.

**Use the recorded 171-snapshot selection.** The local GWT-Light metadata used to prepare this guide contains 179 entries. Selecting its first 171 entries with `--max-entries 171` would produce a different experiment. The preparation procedure below selects the snapshot IDs in the reference results, preserves their order, and recovers the recorded code context.

## 1. Install the environment

Run commands from the repository root. If using an extracted replication archive, enter its `approach` directory and skip cloning.

```bash
git clone https://github.com/bdd-gherkin-master/approach.git
cd approach

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p out
```

Use Python 3.10 or newer. Full execution requires Linux, Docker, a Compose command compatible with each snapshot's `commands`, and an OpenRouter API key with available credit. Install any additional runtime or service dependencies required by the archived snapshots. LLM inference runs remotely; a local GPU or Ollama installation is unnecessary for this baseline.

Create `.env` from [.env.example](.env.example) if it does not already exist, then set:

```dotenv
OPENROUTER_API_KEY="your-openrouter-api-key"
```

The CLI loads `.env` automatically. Leave `GEMINI_API_KEY` empty for this experiment. Keep credentials out of the replication archive.

## 2. Regenerate the baseline CSV

With the reference results available at `out/all.json`, run:

```bash
python -B scripts/json_to_csv_consolidated.py out/all.json out/baseline.csv
```

The equivalent Makefile shortcut is:

```bash
make csv
```

Both commands write **`out/baseline.csv`**, with **1,026 data rows and 33 columns** for the reference baseline. Each row represents one snapshot × model × prompt attempt, including failed generations. Use `all.json`, not `all_summary.json`, as the converter input.

The CSV uses **semicolon separators**, **comma decimal marks**, and **UTF-8 with a BOM** (`utf-8-sig`). Load it in pandas with:

```python
import pandas as pd

baseline = pd.read_csv(
    "out/baseline.csv", sep=";", decimal=",", encoding="utf-8-sig"
)
assert baseline.shape == (1026, 33)
print(baseline.groupby(["model", "prompt_type"]).size())
```

Each of the six model/prompt combinations should have 171 rows. These checks verify the experiment's structure, not its success rate.

The reference files inspected for this guide have these SHA-256 hashes:

```text
e5cb066c5f687a8c1b1d622bd85461a7647c15ede6d5491d23892a54d6954a7f  out/all.json
11d291518e93e9c69b20f0abd4dc713b0643ba9a717889a00e2cc3f1e34f1127  out/baseline.csv
```

Check them with `sha256sum out/all.json out/baseline.csv`. New LLM runs are expected to produce different hashes.

## 3. Prepare the 171-snapshot input for a new run

Use the original project and snapshot versions associated with the reference experiment. The metadata contains machine-specific absolute paths, which must be adapted to your extraction location. Keep the directory structure `snapshots/<repository>/<snapshot_id>/`; the CSV converter uses it to identify snapshots.

Set these paths to your extracted directories:

```bash
export GWT_SNAPSHOTS_DIR="/absolute/path/to/snapshots"
export GWT_REPOSITORIES_DIR="/absolute/path/to/original"
```

The following command builds `data/GivenWhenThenVerifiedLiteBaseline.jsonl` from the source metadata and reference results. Some application-code contents in the current metadata differ from the reference run, so it restores the recorded feature, application code, and target step definitions. It checks that every selected snapshot, original repository, and target file exists before writing the input.

```bash
python - <<'PY'
import copy
import json
import os
from collections import Counter
from pathlib import Path
from scripts.json_to_csv_consolidated import extract_snapshot_name

snapshots = Path(os.environ["GWT_SNAPSHOTS_DIR"]).expanduser().resolve()
repositories = Path(os.environ["GWT_REPOSITORIES_DIR"]).expanduser().resolve()
source = Path("data/GivenWhenThenVerifiedLite.jsonl")
reference = json.loads(Path("out/all.json").read_text(encoding="utf-8"))
entries = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]

def identity(entry):
    snapshot = entry.get("snapshot_path")
    name = Path(snapshot).name if snapshot else extract_snapshot_name(entry)
    assert name, f"Missing snapshot ID: {entry['repository']}"
    return entry["repository"], name

lookup = {identity(entry): entry for entry in entries}
assert len(lookup) == len(entries), "Duplicate source snapshot IDs"
assert len(reference) == len({identity(entry) for entry in reference}) == 171
prepared = []
for recorded in reference:
    repository, snapshot_id = identity(recorded)
    entry = copy.deepcopy(lookup[(repository, snapshot_id)])
    root = snapshots / repository / snapshot_id
    repo_root = repositories / repository
    assert root.is_dir(), f"Missing snapshot: {root}"
    assert repo_root.is_dir(), f"Missing original repository: {repo_root}"
    for field in ("language", "feature_file", "feature_content", "commands"):
        entry[field] = recorded[field]
    entry["system_code_files"] = copy.deepcopy(recorded["bla_project_files"])
    entry["step_definitions_files"] = copy.deepcopy(recorded["step_definitions_files"])
    entry["snapshot_path"] = str(root)
    entry["repo_path"] = str(repo_root)
    entry["normalized_repo_path"] = str(repo_root)
    for field in ("system_code_files", "step_definitions_files"):
        for item in entry[field]:
            item["abs_path"] = str(root / item["path"])
    target = next(item for item in entry["step_definitions_files"]
                  if item["path"] == recorded["glue_code_test_file"])
    target["content"] = recorded["glue_code_content"]
    entry["snapshot_step_definition_file"] = copy.deepcopy(target)
    assert Path(target["abs_path"]).is_file(), f"Missing target: {target['abs_path']}"
    prepared.append(entry)

assert Counter(entry["language"] for entry in prepared) == {"java": 44, "nodejs": 38, "ruby": 89}
output = Path("data/GivenWhenThenVerifiedLiteBaseline.jsonl")
output.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in prepared), encoding="utf-8")
print(f"Prepared {len(prepared)} snapshots: {output}")
PY
```

This reconstructs the baseline selection and recorded input content; it does not restore project files on disk. Matching snapshot contents and dependency manifests are still required, because the runner executes snapshot code and reads local project metadata when composing prompts.

## 4. Check the environment and run the baseline

Check model availability and all original repository paths:

```bash
python -B src/main.py \
  --doctor \
  --input-file data/GivenWhenThenVerifiedLiteBaseline.jsonl \
  --model-size all \
  --provider openrouter \
  --doctor-sample-size 0
```

The doctor queries the provider's model list and checks `repo_path`; it does not run snapshot tests or validate account credit. The input preparation step checks snapshot and target-file paths separately.

**Docker cleanup affects the entire Docker daemon.** By default, the pipeline forcibly removes non-preserved containers, including running containers, before the first Docker snapshot and after each snapshot. It also prunes unused networks, images, volumes, and build cache. Run the full experiment on a dedicated machine or Docker daemon. On a shared daemon, add `--no-docker-prune-after-snapshot` and manage snapshot resources explicitly. Snapshot Compose commands can still remove their own containers and volumes.

Start with one snapshot to verify generation and test execution. This makes six model requests:

```bash
python -B src/main.py \
  --input-file data/GivenWhenThenVerifiedLiteBaseline.jsonl \
  --output-file out/smoke.json \
  --model-size all \
  --provider openrouter \
  --timeout-ms 300000 \
  --test-timeout-ms 300000 \
  --max-entries 1
```

Then run all 171 snapshots and export the new CSV:

```bash
python -B src/main.py \
  --input-file data/GivenWhenThenVerifiedLiteBaseline.jsonl \
  --output-file out/replication.json \
  --model-size all \
  --provider openrouter \
  --timeout-ms 300000 \
  --test-timeout-ms 300000

python -B scripts/json_to_csv_consolidated.py \
  out/replication.json out/replication.csv
```

Keep `out/all.json` and `out/baseline.csv` for comparison. The new run writes `out/replication.json`, `out/replication_summary.json`, and `out/replication.csv`. A complete run should contain 171 entries and 1,026 attempt rows; inspect `processing_error` and `metrics_results` if fewer rows are exported.

Use `--model-size all --provider openrouter` together. The current `small`, `medium`, and `large` model lists are empty. The existing `make all` target uses different input/output defaults; use the explicit commands above for replication.

## Prompt design

Each prompt combines a task description, language-specific rules, project/runtime context, the Gherkin feature, relevant application code, target-file guidance, and an output contract requesting one fenced code block.

| Strategy | Additional guidance |
| --- | --- |
| `zero_shot` | Shared instructions and project context without a worked example |
| `one_shot` | A language-specific worked example |
| `cot` | A private checklist covering steps, parameters, expressions, state, implementation, edge cases, and final checks |

<p align="center">
  <img width="682" alt="Prompt design illustration for the GWT-Light baseline" src="https://github.com/user-attachments/assets/fa7f0578-0847-41a7-8ba2-37945bad5f35" />
</p>

*Prompt illustration supplied by the authors. The executable templates are the authoritative specification.*

See [base_templates.py](src/prompts/base_templates.py), [prompt_selector.py](src/prompts/prompt_selector.py), [realistic_examples.py](src/prompts/realistic_examples.py), and [helpers.py](src/prompts/helpers.py). Detailed results retain rendered prompts and model responses for each attempt.

## Reading the results

The runner extracts code, temporarily replaces the target step-definition file, executes the snapshot's commands, restores the original file, and records the outcome. API success, extractable code, and functional test success are separate observations.

| CSV fields | Interpretation |
| --- | --- |
| `repository`, `snapshot`, `language`, `model`, `prompt_type` | Attempt identity |
| `cost_usd`, `input_tokens`, `output_tokens` | Recorded or recovered provider cost and token usage; missing cost is not zero cost |
| `code_valid` | Whether nonempty extracted code is available; this alone does not establish correctness |
| `compiled` | Consolidated syntax/compilation signal, including inference when execution started; not always a compiler invocation |
| `test_executed`, `metrics_available` | Whether execution started and Cucumber metrics were captured |
| `functional_success`, `command_success`, `has_timeout` | Test outcome, process outcome, and timeout evidence; tests may pass before a process times out |
| `execution_error`, `execution_category` | Failure tags and harness classification; an empty error tag alone does not establish success |
| `steps_*`, `scenarios_*` | Cucumber counts; unavailable counts are left empty rather than treated as measured zeros |
| `repro_precision`, `repro_recall`, `repro_f1` | Function-call similarity between generated and reference steps; a structural proxy rather than proof of semantic equivalence |
| `eval_composite_score`, `eval_verdict`, `score_*` | Heuristic rubric scores and verdict |

The converter reconciles overlapping JSON fields. It can infer compilation from execution, infer functional success from the harness's `success` category, and recover cost from an embedded error response. Preserve the raw JSON alongside the CSV to audit these transformations.

The JSON summary also includes pass metrics. Its success predicate combines compilation, functional success, and reproduction F1 ≥ 0.5. Its aggregation groups by repository, feature file, and model, potentially pooling different snapshots and prompt strategies. These aggregates are not repeated independent samples of one fixed prompt.

## Troubleshooting

- **Missing inputs:** a source-only checkout omits the large replication artifacts. Restore the metadata and reference results before preparing the input.
- **Missing snapshot or target file:** check the extraction layout and `GWT_SNAPSHOTS_DIR`. A missing snapshot can otherwise cause execution to fall back to the original repository.
- **No configured models:** use `--model-size all --provider openrouter` and check the two IDs in `models_config.py`.
- **Authentication or provider errors:** check `OPENROUTER_API_KEY`, account credit, and model availability. Retain failed calls in the results.
- **Docker Hub rate limits:** Docker retry defaults are controlled by `DOCKER_RATE_LIMIT_MAX_RETRIES=2`, `DOCKER_RATE_LIMIT_BASE_WAIT_SECONDS=300`, and `DOCKER_RATE_LIMIT_MAX_WAIT_SECONDS=1800`.
- **Generation-only checks:** `--no-run-tests` skips functional evaluation and does not reproduce the full baseline.
- **Timeouts:** keep the documented values for comparisons. The OpenRouter implementation caps request timeouts at 300 seconds even if a larger CLI value is supplied.
