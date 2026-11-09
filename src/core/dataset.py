import json
import logging
import os
import subprocess
from collections import Counter
from math import comb
from dataclasses import asdict
from typing import Dict, List, Optional, Any

from logs.setup import setup_logging
from core.entry import process_single_entry, analyze_metrics_for_entry
from models.models_config import ModelConfig
from prompts.prompt_selector import get_prompt_templates_for_language
from utils.step_definition_target import (
    normalize_step_definition_files,
    resolve_target_step_definition_file,
)


def _normalize_language(value: Any) -> str:
    return str(value or "").strip().lower()


def _parse_language_filter(language_filter: Optional[str]) -> List[str]:
    if not language_filter:
        return []

    normalized_languages: List[str] = []
    seen_languages: set[str] = set()

    for part in language_filter.split(","):
        normalized = _normalize_language(part)
        if normalized and normalized not in seen_languages:
            normalized_languages.append(normalized)
            seen_languages.add(normalized)

    return normalized_languages


def _trial_pass_from_metric_dict(metric: Dict[str, Any]) -> bool:
    """
    Determina se a tentativa "passou" usando os 3 cenários de efetividade:
    1. Compilação
    2. Execução funcional (steps ou cenários)
    3. Reprodução (F1)
    """
    effectiveness = metric.get("effectiveness", {})
    if not effectiveness:
        # Fallback para lógica antiga
        test_execution = metric.get("test_execution")
        if isinstance(test_execution, dict) and test_execution.get("status") == "completed":
            return bool(test_execution.get("success"))
        return bool(metric.get("success"))
    
    # Verificar todos os 3 cenários
    # 1. Compilação
    if effectiveness.get("compilation") is not True:
        return False
    
    # 2. Execução
    exec_status = effectiveness.get("execution", {})
    functional_success = exec_status.get("functional_success")
    if functional_success is None:
        steps_total = exec_status.get("steps_total", 0)
        steps_passed = exec_status.get("steps_passed", 0)
        scenarios_total = exec_status.get("scenarios_total", 0)
        scenarios_passed = exec_status.get("scenarios_passed", 0)
        functional_success = (
            (steps_total > 0 and steps_passed == steps_total)
            or (scenarios_total > 0 and scenarios_passed == scenarios_total)
        )
    if not functional_success:
        return False
    
    # 3. Reprodução
    repro = effectiveness.get("reproduction", {})
    if repro.get("avg_f1", 0.0) < 0.5:
        return False
    
    return True


def _compute_pass_curves(n: int, c: int) -> Dict[str, Any]:
    if n <= 0:
        return {"n": 0, "c": 0, "pass_at_k": {}, "pass_hat_k": {}}

    pass_at_k: Dict[str, float] = {}
    pass_hat_k: Dict[str, float] = {}
    p = c / n
    for k in range(1, n + 1):
        if n - c < k:
            pass_at = 1.0
        else:
            pass_at = 1.0 - (comb(n - c, k) / comb(n, k))
        pass_hat = p ** k
        pass_at_k[str(k)] = round(pass_at, 6)
        pass_hat_k[str(k)] = round(pass_hat, 6)
    return {"n": n, "c": c, "pass_at_k": pass_at_k, "pass_hat_k": pass_hat_k}


def _aggregate_pass_metrics_from_entries(processed_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    groups: Dict[str, List[bool]] = {}
    for entry in processed_entries:
        repo = entry.get("repository", "unknown")
        feature = entry.get("feature_file", "unknown")
        for metric in entry.get("metrics_results", []):
            model_key = f"{metric.get('model_name', 'unknown')}_think_{metric.get('think_mode', False)}"
            group_key = f"{repo}::{feature}::{model_key}"
            groups.setdefault(group_key, []).append(_trial_pass_from_metric_dict(metric))

    if not groups:
        return {
            "task_model_groups": 0,
            "avg_pass_at_k": {},
            "avg_pass_hat_k": {},
        }

    pass_at_agg: Dict[int, List[float]] = {}
    pass_hat_agg: Dict[int, List[float]] = {}
    for trial_outcomes in groups.values():
        n = len(trial_outcomes)
        c = sum(1 for ok in trial_outcomes if ok)
        curves = _compute_pass_curves(n, c)
        for k_text, value in curves["pass_at_k"].items():
            k = int(k_text)
            pass_at_agg.setdefault(k, []).append(value)
        for k_text, value in curves["pass_hat_k"].items():
            k = int(k_text)
            pass_hat_agg.setdefault(k, []).append(value)

    avg_pass_at_k = {
        str(k): round(sum(values) / len(values), 6)
        for k, values in sorted(pass_at_agg.items())
        if values
    }
    avg_pass_hat_k = {
        str(k): round(sum(values) / len(values), 6)
        for k, values in sorted(pass_hat_agg.items())
        if values
    }

    return {
        "task_model_groups": len(groups),
        "avg_pass_at_k": avg_pass_at_k,
        "avg_pass_hat_k": avg_pass_hat_k,
    }


def _entry_uses_docker(entry: Dict[str, Any]) -> bool:
    commands = entry.get("commands", [])
    return any("docker" in str(cmd).lower() for cmd in commands)


def _get_preserve_containers() -> List[str]:
    """
    Retorna lista de containers que devem ser preservados durante o prune.
    Lê da variável de ambiente PRESERVE_DOCKER_CONTAINERS (separado por vírgula)
    ou de um arquivo .preserve-containers na raiz do projeto.
    """
    preserve_list = []
    
    # Tentar ler da variável de ambiente
    env_preserve = os.environ.get("PRESERVE_DOCKER_CONTAINERS", "")
    if env_preserve:
        preserve_list.extend([name.strip() for name in env_preserve.split(",") if name.strip()])
    
    # Tentar ler de arquivo .preserve-containers
    preserve_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", ".preserve-containers")
    if os.path.exists(preserve_file):
        try:
            with open(preserve_file, "r") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        preserve_list.append(line)
        except Exception as e:
            logging.warning(f"Erro ao ler arquivo .preserve-containers: {e}")

    return list(set(preserve_list))  # Remove duplicatas


def _container_should_be_preserved(container_name: str, preserve_containers: List[str]) -> bool:
    """
    Verifica se um container deve ser preservado durante a limpeza Docker.

    Aceita match exato e prefixo para permitir preservar famílias de containers.
    """
    normalized_name = (container_name or "").strip()
    for preserved in preserve_containers:
        normalized_preserved = (preserved or "").strip()
        if not normalized_preserved:
            continue
        if normalized_name == normalized_preserved or normalized_name.startswith(normalized_preserved):
            return True
    return False


def _docker_prune_after_snapshot() -> Dict[str, Any]:
    """
    Realiza reset agressivo do estado Docker entre snapshots.

    Motivação:
    - snapshots diferentes podem reutilizar `container_name` fixo, gerando conflito;
    - networks órfãs acumuladas esgotam os pools de sub-rede do Docker;
    - `docker-compose down` no snapshot atual nem sempre remove recursos criados por
      snapshots anteriores.

    Estratégia:
    1. Remove (com `docker rm -f`) todos os containers não preservados, inclusive os ativos.
    2. Faz prune de networks órfãs.
    3. Faz prune agressivo de imagens não utilizadas.
    4. Faz prune de volumes não utilizados.
    5. Faz prune do builder cache.

    Containers configurados em PRESERVE_DOCKER_CONTAINERS ou .preserve-containers
    são poupados da remoção forçada.
    """
    preserve_containers = _get_preserve_containers()

    if preserve_containers:
        logging.info(
            "Preservando containers durante cleanup Docker: %s",
            ", ".join(sorted(preserve_containers)),
        )

    results = []
    overall_success = True

    def _record_command(command: List[str]) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        results.append({
            "command": " ".join(command),
            "return_code": proc.returncode,
            "stdout": (proc.stdout or "")[-1000:],
            "stderr": (proc.stderr or "")[-1000:],
        })
        return proc

    list_proc = _record_command([
        "docker",
        "ps",
        "-a",
        "--format",
        "{{.ID}}\t{{.Names}}\t{{.State}}",
    ])

    removed_containers: List[str] = []
    preserved_seen: List[str] = []

    if list_proc.returncode != 0:
        overall_success = False
    elif list_proc.stdout.strip():
        all_containers = []
        for raw_line in list_proc.stdout.strip().splitlines():
            parts = raw_line.split("\t", 2)
            if len(parts) < 2:
                continue
            container_id = parts[0].strip()
            container_name = parts[1].strip()
            container_state = parts[2].strip() if len(parts) > 2 else "unknown"
            all_containers.append((container_id, container_name, container_state))

        containers_to_remove = []
        for container_id, container_name, container_state in all_containers:
            if _container_should_be_preserved(container_name, preserve_containers):
                preserved_seen.append(f"{container_name} ({container_state})")
                continue
            containers_to_remove.append((container_id, container_name, container_state))

        if containers_to_remove:
            logging.info(
                "Removendo %s container(s) Docker para isolar snapshots",
                len(containers_to_remove),
            )
            for container_id, container_name, container_state in containers_to_remove:
                rm_proc = _record_command(["docker", "rm", "-f", container_id])
                if rm_proc.returncode == 0:
                    removed_containers.append(f"{container_name} ({container_state})")
                else:
                    overall_success = False
                    logging.warning(
                        "Falha ao remover container %s (%s): %s",
                        container_name,
                        container_state,
                        (rm_proc.stderr or "").strip(),
                    )
        else:
            logging.info("Nenhum container não preservado precisou ser removido")

    if preserved_seen:
        logging.info(
            "Containers preservados durante cleanup: %s",
            ", ".join(sorted(preserved_seen)),
        )

    maintenance_commands = [
        ["docker", "network", "prune", "-f"],
        ["docker", "image", "prune", "-f", "-a"],
        ["docker", "volume", "prune", "-f"],
        ["docker", "builder", "prune", "-f"],
    ]

    for command in maintenance_commands:
        proc = _record_command(command)
        if proc.returncode != 0:
            overall_success = False

    return {
        "command": "aggressive docker snapshot cleanup",
        "preserved_containers": preserve_containers,
        "removed_containers": removed_containers,
        "return_code": 0 if overall_success else 1,
        "stdout_tail": "\n".join([r.get("stdout", "") for r in results]),
        "stderr_tail": "\n".join([r.get("stderr", "") for r in results]),
        "success": overall_success,
        "details": results,
    }


def normalize_entry_schema(entry: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(entry)

    if "repo_path" not in normalized and "normalized_repo_path" in normalized:
        normalized["repo_path"] = normalized.get("normalized_repo_path", "")

    step_files = normalized.get("step_definitions_files")
    if not step_files:
        legacy_file = normalized.get("step_definitions_file", "")
        legacy_content = normalized.get("step_definitions_content", "")
        if legacy_file or legacy_content:
            step_files = [{
                "name": os.path.basename(legacy_file) if legacy_file else "step_definition",
                "path": legacy_file,
                "content": legacy_content,
            }]
        else:
            step_files = []

    target_step_file = resolve_target_step_definition_file({
        **normalized,
        "step_definitions_files": step_files,
    })
    normalized["target_step_definition_file"] = target_step_file
    normalized["step_definitions_files"] = normalize_step_definition_files(step_files, target_step_file)

    if target_step_file:
        normalized["step_definitions_file"] = target_step_file.get("path", "")
        normalized["step_definitions_content"] = target_step_file.get("content", "")
    else:
        normalized.setdefault("step_definitions_file", "")
        normalized.setdefault("step_definitions_content", "")

    if not isinstance(normalized.get("commands"), list):
        normalized["commands"] = []

    if "system_code_files" not in normalized or not isinstance(normalized.get("system_code_files"), list):
        normalized["system_code_files"] = []

    return normalized


def load_dataset(input_file: str) -> List[Dict[str, Any]]:
    dataset: List[Dict[str, Any]] = []
    if input_file.endswith('.jsonl'):
        with open(input_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    dataset.append(json.loads(line))
    else:
        with open(input_file, 'r', encoding='utf-8') as f:
            loaded = json.load(f)
            dataset = loaded if isinstance(loaded, list) else [loaded]

    return [normalize_entry_schema(entry) for entry in dataset]


def processed_entry_to_dict(entry) -> Dict:
    entry_dict = asdict(entry)

    entry_dict["metrics_results"] = [metrics.to_dict() for metrics in entry.metrics_results]

    entry_dict["llm_results_by_model"] = {}

    for metrics in entry.metrics_results:
        model_key = f"{metrics.model_name}_think_{metrics.think_mode}"
        if model_key not in entry_dict["llm_results_by_model"]:
            entry_dict["llm_results_by_model"][model_key] = {}

        entry_dict["llm_results_by_model"][model_key][metrics.prompt_type] = {
            "provider": metrics.provider,
            "prompt": metrics.prompt,
            "raw_response": metrics.raw_response,
            "extracted_code": metrics.extracted_code,
            "error": metrics.error,
            "prompt_chars": len(metrics.prompt or ""),
            "input_tokens": metrics.input_tokens,
            "output_tokens": metrics.output_tokens,
            "total_tokens": metrics.total_tokens,
            "output_to_input_ratio": metrics.output_to_input_ratio,
            "cost_usd": metrics.cost_usd,
            "cost_source": metrics.cost_source,
            "provider_usage": metrics.provider_usage,
            "provider_pricing": metrics.provider_pricing,
            "success": metrics.success,
            "evaluation": metrics.evaluation,
            "step_count_validation": metrics.step_count_validation,
            "test_execution": metrics.test_execution,
            "effectiveness": metrics.effectiveness,
        }

    entry_dict["metrics_analysis"] = analyze_metrics_for_entry(entry.metrics_results)
    return entry_dict


def save_results(data: List[Dict], output_file: str):
    """
    Salva resultados de forma robusta e atômica.
    
    - Salva em arquivo temporário primeiro
    - Valida o JSON
    - Renomeia atomicamente para evitar corrupção
    - Sanitiza dados problemáticos
    """
    import logging
    
    # Sanitizar dados antes de salvar
    sanitized_data = _sanitize_data_for_json(data)
    
    # Salvar em arquivo temporário
    temp_file = f"{output_file}.writing"
    
    try:
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(sanitized_data, f, indent=2, ensure_ascii=False)
        
        # Validar que o JSON está correto
        try:
            with open(temp_file, 'r', encoding='utf-8') as f:
                json.load(f)
        except json.JSONDecodeError as e:
            logging.error(f"❌ JSON validation failed: {e}")
            logging.error(f"   Output file NOT saved to avoid corruption")
            # Manter o arquivo .writing para debug
            return
        
        # Se validação passou, renomear atomicamente
        import shutil
        shutil.move(temp_file, output_file)
        logging.info(f"✓ Results saved to: {output_file}")
        
    except Exception as e:
        logging.error(f"❌ Failed to save results: {e}")
        if os.path.exists(temp_file):
            logging.error(f"   Partial file at: {temp_file}")
        raise


def _sanitize_data_for_json(data: Any) -> Any:
    """
    Sanitiza dados recursivamente para evitar problemas na serialização JSON.
    
    - Remove caracteres de controle inválidos
    - Trunca strings muito longas
    - Converte tipos não serializáveis
    """
    if isinstance(data, dict):
        return {k: _sanitize_data_for_json(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_sanitize_data_for_json(item) for item in data]
    elif isinstance(data, str):
        # Remover caracteres de controle problemáticos (exceto \n, \t, \r)
        sanitized = ''.join(
            char for char in data 
            if char == '\n' or char == '\t' or char == '\r' or ord(char) >= 32
        )
        # Truncar se muito longo (>100KB)
        if len(sanitized) > 100000:
            sanitized = sanitized[:100000] + "\n... [TRUNCATED]"
        return sanitized
    elif isinstance(data, bytes):
        # Converter bytes para string com fallback
        try:
            return data.decode('utf-8', errors='replace')
        except:
            return str(data)
    elif data is None:
        return None
    elif isinstance(data, (int, float, bool)):
        return data
    else:
        # Fallback para tipos desconhecidos
        return str(data)


def generate_enhanced_summary(processed_entries: List[Dict]):
    total_entries = len(processed_entries)

    all_metrics = []
    for entry in processed_entries:
        if "metrics_results" in entry:
            all_metrics.extend(entry["metrics_results"])

    if not all_metrics:
        logging.warning("No metrics found in processed entries")
        return

    successful_metrics = [m for m in all_metrics if m.get("success", False)]
    failed_metrics = [m for m in all_metrics if not m.get("success", False)]

    total_llm_calls = len(all_metrics)
    successful_calls = len(successful_metrics)
    failed_calls = len(failed_metrics)

    logging.info("\n" + "=" * 80)
    logging.info("ENHANCED PROCESSING SUMMARY")
    logging.info("=" * 80)
    logging.info(f"Total entries processed: {total_entries}")
    logging.info(f"Total LLM calls: {total_llm_calls}")
    logging.info(f"Successful calls: {successful_calls}")
    logging.info(f"Failed calls: {failed_calls}")

    if total_llm_calls > 0:
        logging.info(f"Success rate: {(successful_calls / total_llm_calls) * 100:.2f}%")

    if not successful_metrics:
        logging.warning("No successful calls to analyze")
        return

    total_input_tokens = sum(m.get("input_tokens", 0) for m in successful_metrics)
    total_output_tokens = sum(m.get("output_tokens", 0) for m in successful_metrics)
    total_tokens = sum(m.get("total_tokens", 0) for m in successful_metrics)
    avg_tokens_per_call = total_tokens / len(successful_metrics) if successful_metrics else 0
    output_to_input_ratio = (total_output_tokens / total_input_tokens) if total_input_tokens else 0
    costed_metrics = [m for m in successful_metrics if m.get("cost_usd") is not None]
    total_cost_usd = sum(m.get("cost_usd", 0.0) for m in costed_metrics)
    avg_cost_usd = (total_cost_usd / len(costed_metrics)) if costed_metrics else 0

    logging.info("\n" + "-" * 40)
    logging.info("TOKEN METRICS")
    logging.info("-" * 40)
    logging.info(f"Total input tokens: {total_input_tokens:,}")
    logging.info(f"Total output tokens: {total_output_tokens:,}")
    logging.info(f"Total tokens processed: {total_tokens:,}")
    logging.info(f"Average tokens per call: {avg_tokens_per_call:.1f}")
    logging.info(f"Output/Input ratio: {output_to_input_ratio:.4f}")
    if costed_metrics:
        logging.info(f"Total cost (USD): ${total_cost_usd:.8f}")
        logging.info(f"Average cost per call (USD): ${avg_cost_usd:.8f}")

    eval_scores = [
        m.get("evaluation", {}).get("execution_readiness_score")
        for m in successful_metrics
        if isinstance(m.get("evaluation"), dict) and m.get("evaluation", {}).get("execution_readiness_score") is not None
    ]
    if eval_scores:
        eval_verdict_counts = {"pass": 0, "needs_review": 0, "fail": 0}
        for metric in successful_metrics:
            verdict = metric.get("evaluation", {}).get("verdict")
            if verdict in eval_verdict_counts:
                eval_verdict_counts[verdict] += 1

        logging.info("\n" + "-" * 40)
        logging.info("EVAL METRICS")
        logging.info("-" * 40)
        logging.info(f"Average execution readiness score: {sum(eval_scores) / len(eval_scores):.4f}")
        logging.info(
            "Verdicts: "
            f"pass={eval_verdict_counts['pass']}, "
            f"needs_review={eval_verdict_counts['needs_review']}, "
            f"fail={eval_verdict_counts['fail']}"
        )

    test_runs = [m.get("test_execution") for m in all_metrics if isinstance(m.get("test_execution"), dict)]
    completed_runs = [r for r in test_runs if r.get("status") == "completed"]
    if completed_runs:
        passed = sum(1 for r in completed_runs if r.get("success"))
        cucumber_runs = [r for r in completed_runs if isinstance(r.get("cucumber_metrics"), dict)]
        total_steps = sum(r.get("steps_total_count", 0) for r in cucumber_runs)
        total_steps_passed = sum(r.get("steps_success_count", 0) for r in cucumber_runs)
        logging.info("\n" + "-" * 40)
        logging.info("TEST EXECUTION METRICS")
        logging.info("-" * 40)
        logging.info(f"Completed test runs: {len(completed_runs)}")
        logging.info(f"Passed runs: {passed}")
        logging.info(f"Pass rate: {(passed / len(completed_runs)) * 100:.2f}%")
        if cucumber_runs:
            logging.info(
                "Step progress proxy: "
                f"{total_steps_passed}/{total_steps} "
                f"({((total_steps_passed / total_steps) * 100) if total_steps else 0:.2f}%)"
            )

    logging.info("=" * 80)


def process_dataset(
    input_file: str,
    output_file: str,
    max_entries: Optional[int] = None,
    language_filter: Optional[str] = None,
    timeout_ms: int = 300000,
    selected_models: Optional[List[ModelConfig]] = None,
    run_tests: bool = True,
    test_timeout_ms: int = 600000,
    docker_prune_after_snapshot: bool = True,
):
    log_file = setup_logging()
    logging.info(f"Starting enhanced dataset processing. Log file: {log_file}")
    logging.info(f"Timeout setting: {timeout_ms}ms per LLM call")
    logging.info(f"Run tests after each output: {run_tests}")
    logging.info(f"Docker prune after snapshot: {docker_prune_after_snapshot}")
    logging.info(f"Language filter: {language_filter or 'all'}")

    logging.info(f"Loading dataset from: {input_file}")
    dataset = load_dataset(input_file)
    logging.info(f"Loaded {len(dataset)} entries")

    processed_entries = []
    selected_languages = _parse_language_filter(language_filter)
    if selected_languages:
        dataset = [
            entry for entry in dataset
            if _normalize_language(entry.get("language", "unknown")) in selected_languages
        ]
        logging.info(
            "Language filter applied: %s (%s matching entries)",
            ", ".join(selected_languages),
            len(dataset),
        )
        if not dataset:
            raise ValueError(
                "Nenhuma entrada encontrada para o filtro de language: "
                f"{', '.join(selected_languages)}"
            )

    entries_to_process = dataset[:max_entries] if max_entries else dataset
    docker_preflight_cleanup_done = False

    logging.info(f"Processing {len(entries_to_process)} entries...")
    logging.info("=" * 60)

    for i, entry in enumerate(entries_to_process, 1):
        language = entry.get("language", "unknown")
        entry_uses_docker = run_tests and docker_prune_after_snapshot and _entry_uses_docker(entry)
        logging.info(f"\n[Entry {i}/{len(entries_to_process)}] Language: {language}")

        try:
            if entry_uses_docker and not docker_preflight_cleanup_done:
                logging.info("Running Docker preflight cleanup before first Docker snapshot")
                prune_result = _docker_prune_after_snapshot()
                docker_preflight_cleanup_done = True
                if prune_result["success"]:
                    logging.info("Docker preflight cleanup completed successfully")
                else:
                    logging.warning(
                        "Docker preflight cleanup failed: "
                        f"rc={prune_result['return_code']} "
                        f"stderr={prune_result['stderr_tail']}"
                    )

            try:
                prompt_templates = get_prompt_templates_for_language(language, entry)
            except ValueError as e:
                logging.error(f"  Language not supported: {str(e)}")
                failed_entry = entry.copy()
                failed_entry["processing_error"] = str(e)
                failed_entry["metrics_results"] = []
                failed_entry["llm_results_by_model"] = {}
                failed_entry["metrics_analysis"] = {}
                processed_entries.append(failed_entry)
                continue

            processed_entry = process_single_entry(
                entry,
                prompt_templates,
                timeout_ms=timeout_ms,
                selected_models=selected_models,
                run_tests=run_tests,
                test_timeout_ms=test_timeout_ms,
            )
            processed_entries.append(processed_entry_to_dict(processed_entry))

            # Salvamento incremental a cada 5 entradas
            if i % 5 == 0:
                try:
                    save_results(processed_entries, f"{output_file}.tmp")
                    logging.info(f"✓ Intermediate results saved to {output_file}.tmp ({len(processed_entries)} entries)")
                except Exception as save_error:
                    logging.error(f"⚠️  Failed to save intermediate results: {save_error}")
                    logging.error(f"   Processing will continue, but you may lose progress if interrupted")

        except KeyboardInterrupt:
            logging.warning("\n⚠️  Process interrupted by user (Ctrl+C)")
            logging.info("Saving partial results before exiting...")
            try:
                save_results(processed_entries, f"{output_file}.partial.json")
                logging.info(f"✓ Partial results saved to {output_file}.partial.json")
            except Exception as e:
                logging.error(f"❌ Failed to save partial results: {e}")
            raise
            
        except Exception as e:
            logging.error(f"Failed to process entry {i}: {str(e)}", exc_info=True)

            failed_entry = entry.copy()
            failed_entry["processing_error"] = str(e)
            failed_entry["metrics_results"] = []
            failed_entry["llm_results_by_model"] = {}
            failed_entry["metrics_analysis"] = {}
            processed_entries.append(failed_entry)
        finally:
            if entry_uses_docker:
                prune_result = _docker_prune_after_snapshot()
                if prune_result["success"]:
                    logging.info("Docker cleanup completed after snapshot")
                else:
                    logging.warning(
                        "Docker cleanup failed after snapshot: "
                        f"rc={prune_result['return_code']} "
                        f"stderr={prune_result['stderr_tail']}"
                    )

    save_results(processed_entries, output_file)
    generate_enhanced_summary(processed_entries)

    summary_file = output_file.replace('.json', '_summary.json')
    save_summary_statistics(processed_entries, summary_file)

    logging.info("=" * 60)
    logging.info(f"Processing complete! Results saved to: {output_file}")
    logging.info(f"Summary statistics saved to: {summary_file}")
    logging.info(f"Log file: {log_file}")

    return processed_entries


def save_summary_statistics(processed_entries: List[Dict], summary_file: str):
    if not processed_entries:
        return

    all_metrics = []
    for entry in processed_entries:
        if "metrics_results" in entry:
            all_metrics.extend(entry["metrics_results"])

    successful_metrics = [m for m in all_metrics if m.get("success", False)]
    failed_metrics = [m for m in all_metrics if not m.get("success", False)]

    summary = {
        "overview": {
            "total_entries": len(processed_entries),
            "total_llm_calls": len(all_metrics),
            "successful_calls": len(successful_metrics),
            "failed_calls": len(failed_metrics),
            "success_rate": len(successful_metrics) / len(all_metrics) if all_metrics else 0
        },
        "timing_stats": {},
        "token_stats": {},
        "cost_stats": {},
        "model_performance": {},
        "prompt_performance": {},
        "quality_metrics": {},
        "eval_metrics": {},
        "test_execution": {},
        "pass_metrics": {},
    }

    if successful_metrics:
        input_tokens = [m.get("input_tokens", 0) for m in successful_metrics]
        output_tokens = [m.get("output_tokens", 0) for m in successful_metrics]
        total_tokens = [m.get("total_tokens", 0) for m in successful_metrics]

        summary["token_stats"] = {
            "total_input_tokens": sum(input_tokens),
            "total_output_tokens": sum(output_tokens),
            "total_tokens": sum(total_tokens),
            "avg_input_tokens": sum(input_tokens) / len(input_tokens),
            "avg_output_tokens": sum(output_tokens) / len(output_tokens),
            "avg_total_tokens": sum(total_tokens) / len(total_tokens),
            "output_to_input_ratio": (sum(output_tokens) / sum(input_tokens)) if sum(input_tokens) else 0,
        }

        costed_metrics = [m for m in successful_metrics if m.get("cost_usd") is not None]
        if costed_metrics:
            total_cost_usd = sum(m.get("cost_usd", 0.0) for m in costed_metrics)
            summary["cost_stats"] = {
                "costed_calls": len(costed_metrics),
                "total_cost_usd": total_cost_usd,
                "avg_cost_usd": total_cost_usd / len(costed_metrics),
            }

        model_stats = {}
        for metrics in successful_metrics:
            model_key = f"{metrics['model_name']}_think_{metrics['think_mode']}"
            if model_key not in model_stats:
                model_stats[model_key] = []
            model_stats[model_key].append(metrics)

        for model_key, model_metrics in model_stats.items():
            model_input_tokens = sum(m.get("input_tokens", 0) for m in model_metrics)
            model_output_tokens = sum(m.get("output_tokens", 0) for m in model_metrics)
            model_costed = [m.get("cost_usd", 0.0) for m in model_metrics if m.get("cost_usd") is not None]
            summary["model_performance"][model_key] = {
                "call_count": len(model_metrics),
                "avg_tokens": sum(m.get("total_tokens", 0) for m in model_metrics) / len(model_metrics),
                "avg_input_tokens": model_input_tokens / len(model_metrics),
                "avg_output_tokens": model_output_tokens / len(model_metrics),
                "output_to_input_ratio": (model_output_tokens / model_input_tokens) if model_input_tokens else 0,
                "code_extraction_rate": sum(1 for m in model_metrics if m.get("extracted_code")) / len(model_metrics),
                "total_cost_usd": sum(model_costed),
                "avg_cost_usd": (sum(model_costed) / len(model_costed)) if model_costed else 0,
                "costed_calls": len(model_costed),
            }

        for prompt_type in ["cot", "one_shot", "zero_shot"]:
            prompt_metrics = [m for m in successful_metrics if m.get("prompt_type") == prompt_type]
            if prompt_metrics:
                prompt_input_tokens = sum(m.get("input_tokens", 0) for m in prompt_metrics)
                prompt_output_tokens = sum(m.get("output_tokens", 0) for m in prompt_metrics)
                prompt_costed = [m.get("cost_usd", 0.0) for m in prompt_metrics if m.get("cost_usd") is not None]
                summary["prompt_performance"][prompt_type] = {
                    "call_count": len(prompt_metrics),
                    "avg_input_tokens": prompt_input_tokens / len(prompt_metrics),
                    "avg_output_tokens": prompt_output_tokens / len(prompt_metrics),
                    "output_to_input_ratio": (prompt_output_tokens / prompt_input_tokens) if prompt_input_tokens else 0,
                    "code_extraction_rate": sum(1 for m in prompt_metrics if m.get("extracted_code")) / len(prompt_metrics),
                    "total_cost_usd": sum(prompt_costed),
                    "avg_cost_usd": (sum(prompt_costed) / len(prompt_costed)) if prompt_costed else 0,
                    "costed_calls": len(prompt_costed),
                }

        summary["quality_metrics"] = {
            "code_extraction_success": sum(1 for m in successful_metrics if m.get("extracted_code")),
            "code_extraction_rate": sum(1 for m in successful_metrics if m.get("extracted_code")) / len(successful_metrics),
            "timeout_failures": sum(1 for m in failed_metrics if "Timeout" in str(m.get("error", "")))
        }

        eval_scores = [
            m.get("evaluation", {}).get("execution_readiness_score")
            for m in successful_metrics
            if isinstance(m.get("evaluation"), dict) and m.get("evaluation", {}).get("execution_readiness_score") is not None
        ]
        criterion_keys = [
            "step_coverage",
            "ecosystem_consistency",
            "syntax_signal",
            "command_alignment",
            "outcome_verification",
        ]
        criterion_averages = {}
        weighted_contribution_averages = {}
        for criterion in criterion_keys:
            values = [
                m.get("evaluation", {}).get("criteria", {}).get(criterion, {}).get("score")
                for m in successful_metrics
                if isinstance(m.get("evaluation"), dict)
            ]
            valid_values = [v for v in values if isinstance(v, (int, float))]
            criterion_averages[criterion] = (sum(valid_values) / len(valid_values)) if valid_values else 0
            weighted_values = [
                m.get("evaluation", {}).get("weighted_scores", {}).get(criterion)
                for m in successful_metrics
                if isinstance(m.get("evaluation"), dict)
            ]
            valid_weighted_values = [v for v in weighted_values if isinstance(v, (int, float))]
            weighted_contribution_averages[criterion] = (
                sum(valid_weighted_values) / len(valid_weighted_values)
            ) if valid_weighted_values else 0

        raw_average_values = [
            m.get("evaluation", {}).get("raw_average_score")
            for m in successful_metrics
            if isinstance(m.get("evaluation"), dict)
        ]
        valid_raw_average_values = [v for v in raw_average_values if isinstance(v, (int, float))]

        verdict_counts = {"pass": 0, "needs_review": 0, "fail": 0}
        for metric in successful_metrics:
            verdict = metric.get("evaluation", {}).get("verdict")
            if verdict in verdict_counts:
                verdict_counts[verdict] += 1

        summary["eval_metrics"] = {
            "avg_execution_readiness_score": (sum(eval_scores) / len(eval_scores)) if eval_scores else 0,
            "avg_raw_score": (sum(valid_raw_average_values) / len(valid_raw_average_values)) if valid_raw_average_values else 0,
            "scored_outputs": len(eval_scores),
            "criterion_averages": criterion_averages,
            "weighted_contribution_averages": weighted_contribution_averages,
            "verdict_counts": verdict_counts,
        }

    all_test_runs = [m.get("test_execution") for m in all_metrics if isinstance(m.get("test_execution"), dict)]
    completed_test_runs = [r for r in all_test_runs if r.get("status") == "completed"]
    passed_runs = sum(1 for r in completed_test_runs if r.get("success"))
    legacy_passed_runs = sum(
        1 for r in completed_test_runs
        if r.get("legacy_success", r.get("command_success", r.get("success", False)))
    )
    functional_passed_runs = sum(1 for r in completed_test_runs if r.get("functional_success", False))
    classification_counts = Counter(
        r.get("classification", {}).get("primary_category", "unknown")
        for r in all_test_runs
    )
    contamination_counts = Counter()
    for run in all_test_runs:
        for category in run.get("classification", {}).get("contamination_categories", []):
            contamination_counts[category] += 1
    summary["test_execution"] = {
        "runs_with_test_data": len(all_test_runs),
        "completed_runs": len(completed_test_runs),
        "passed_runs": passed_runs,
        "pass_rate": (passed_runs / len(completed_test_runs)) if completed_test_runs else 0,
        "legacy_passed_runs": legacy_passed_runs,
        "legacy_pass_rate": (legacy_passed_runs / len(completed_test_runs)) if completed_test_runs else 0,
        "functional_passed_runs": functional_passed_runs,
        "functional_pass_rate": (functional_passed_runs / len(completed_test_runs)) if completed_test_runs else 0,
        "classification_counts": dict(classification_counts),
        "contamination_counts": dict(contamination_counts),
    }

    cucumber_runs = [r for r in completed_test_runs if isinstance(r.get("cucumber_metrics"), dict)]
    if cucumber_runs:
        total_steps = sum(r.get("steps_total_count", 0) for r in cucumber_runs)
        total_steps_passed = sum(r.get("steps_success_count", 0) for r in cucumber_runs)
        total_scenarios = sum(r.get("scenarios_total_count", 0) for r in cucumber_runs)
        total_scenarios_passed = sum(r.get("scenarios_success_count", 0) for r in cucumber_runs)
        summary["test_execution"]["automation_progress"] = {
            "runs_with_cucumber_metrics": len(cucumber_runs),
            "steps_passed_total": total_steps_passed,
            "steps_total": total_steps,
            "steps_pass_rate": (total_steps_passed / total_steps) if total_steps else 0,
            "scenarios_passed_total": total_scenarios_passed,
            "scenarios_total": total_scenarios,
            "scenarios_pass_rate": (total_scenarios_passed / total_scenarios) if total_scenarios else 0,
        }

    summary["pass_metrics"] = _aggregate_pass_metrics_from_entries(processed_entries)

    # Agregação de métricas de efetividade (3 cenários)
    compilation_rates = []
    reproduction_f1_scores = []
    
    for entry in processed_entries:
        for metric in entry.get("metrics_results", []):
            effectiveness = metric.get("effectiveness", {})
            
            # Taxa de compilação
            if effectiveness.get("compilation") is not None:
                compilation_rates.append(1.0 if effectiveness.get("compilation") else 0.0)
            
            # F1 score de reprodução
            repro = effectiveness.get("reproduction", {})
            if repro.get("avg_f1"):
                reproduction_f1_scores.append(repro.get("avg_f1"))
    
    summary["effectiveness_metrics"] = {
        "compilation_rate": round(sum(compilation_rates) / len(compilation_rates), 6) if compilation_rates else 0.0,
        "reproduction_avg_f1": round(sum(reproduction_f1_scores) / len(reproduction_f1_scores), 6) if reproduction_f1_scores else 0.0,
    }

    # Salvar summary usando a função robusta
    try:
        with open(summary_file, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)
        logging.info(f"✓ Summary saved to: {summary_file}")
    except Exception as e:
        logging.error(f"❌ Failed to save summary: {e}")
        logging.error(f"   Summary will not be available")
