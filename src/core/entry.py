import logging
import os
import re
import shlex
import subprocess
import time
import traceback
from math import comb
from pathlib import Path
from typing import Dict, Any, List, Optional

from models.models_config import MODEL_CONFIGS, ModelConfig
from prompts.helpers import render_prompt
from infra.ollama import run_chat_with_config
from models.processed_entry import ProcessedEntry
from models.metrics import ExecutionMetrics
from core.effectiveness import (
    collect_compilation_metrics,
    collect_execution_metrics,
    compute_functional_execution_success,
    collect_reproduction_metrics,
    extract_expected_step_patterns,
    extract_step_patterns_from_code,
    has_execution_metrics,
)
from core.prevalidation import validate_code_preexecution
from utils.step_definition_target import (
    normalize_step_definition_files,
    resolve_target_step_definition_file,
)

EVAL_VERSION = "rubric_v3"
EVAL_WEIGHTS = {
    "step_coverage": 0.30,
    "ecosystem_consistency": 0.20,
    "syntax_signal": 0.15,
    "command_alignment": 0.10,
    "outcome_verification": 0.25,
}

_DOCKER_RATE_LIMIT_STATE: Dict[str, Any] = {
    "cooldown_until": 0.0,
    "consecutive_hits": 0,
}

_INFRASTRUCTURE_SIGNAL_PATTERNS = {
    "docker_hub_rate_limit": (
        r"toomanyrequests",
        r"pull rate limit",
        r"you have reached your pull rate limit",
        r"too many requests",
    ),
    "docker_network_exhaustion": (
        r"predefined address pools have been fully subnetted",
        r"all predefined address pools have been fully subnetted",
    ),
    "docker_registry_timeout": (
        r"tls handshake timeout",
        r"i/o timeout",
        r"temporary failure in name resolution",
        r"connection reset by peer",
        r"no such host",
    ),
    "execution_timeout": (
        r"timeout_after_\d+ms",
        r"timed out after",
    ),
}


def _get_env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _slugify_fragment(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    return cleaned.strip("._-") or "unknown"


def _format_cost_for_log(cost_usd: Optional[float]) -> str:
    if cost_usd is None:
        return "n/a"
    return f"${cost_usd:.8f}"


def _is_docker_related_command(command: str) -> bool:
    lowered = command.lower()
    return "docker-compose" in lowered or "docker compose" in lowered or re.search(r"\bdocker\b", lowered) is not None


def _extract_retry_after_seconds(text: str) -> Optional[int]:
    patterns = (
        r"retry[- ]after\s*[:=]?\s*(\d+)\s*seconds?",
        r"retry[- ]after\s*[:=]?\s*(\d+)\b",
        r"try again in\s+(\d+)\s*seconds?",
        r"wait\s+(\d+)\s*seconds?",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return int(match.group(1))

    duration_fragment = (
        r"((?:\d+\s*(?:hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\s*){1,3})"
    )
    duration_patterns = (
        rf"retry[- ]after\s*[:=]?\s*{duration_fragment}",
        rf"try again in\s+{duration_fragment}",
        rf"wait\s+{duration_fragment}",
    )
    for pattern in duration_patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            continue
        total_seconds = 0
        for value, unit in re.findall(
            r"(\d+)\s*(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)",
            match.group(1),
            flags=re.IGNORECASE,
        ):
            normalized_unit = unit.lower()
            if normalized_unit.startswith("h"):
                total_seconds += int(value) * 3600
            elif normalized_unit.startswith("m"):
                total_seconds += int(value) * 60
            else:
                total_seconds += int(value)
        if total_seconds > 0:
            return total_seconds

    return None


def _format_wait_duration(wait_seconds: float) -> str:
    if wait_seconds >= 3600:
        return f"{wait_seconds:.0f}s (~{wait_seconds / 3600:.2f}h)"
    if wait_seconds >= 60:
        return f"{wait_seconds:.0f}s (~{wait_seconds / 60:.1f}m)"
    return f"{wait_seconds:.1f}s"


def _collect_pattern_signals(text: str, pattern_map: Dict[str, tuple[str, ...]]) -> List[str]:
    lowered = text.lower()
    signals: List[str] = []
    for signal_name, patterns in pattern_map.items():
        if any(re.search(pattern, lowered, flags=re.IGNORECASE) for pattern in patterns):
            signals.append(signal_name)
    return signals


def _collect_infrastructure_signals(text: str, error_hint: Optional[str] = None) -> List[str]:
    combined = f"{text}\n{error_hint or ''}"
    return _collect_pattern_signals(combined, _INFRASTRUCTURE_SIGNAL_PATTERNS)


def _collect_harness_signals(text: str) -> List[str]:
    lowered = text.lower()
    signals: List[str] = []

    if "_generated" in lowered:
        signals.append("generated_artifact_in_load_path")
        if "should be declared in a file named" in lowered:
            signals.append("generated_java_filename_mismatch")
        if "ambiguous" in lowered or "duplicate" in lowered:
            signals.append("generated_step_duplication")

    if "cucumber-report-" in lowered and (
        "unknown option" in lowered
        or "unrecognized option" in lowered
        or "invalid option" in lowered
    ):
        signals.append("json_report_injection_failed")

    return list(dict.fromkeys(signals))


def _compute_docker_rate_limit_wait_seconds(text: str) -> int:
    explicit = _extract_retry_after_seconds(text)
    if explicit is not None:
        return max(1, explicit)

    base_wait = max(1, _get_env_int("DOCKER_RATE_LIMIT_BASE_WAIT_SECONDS", 300))
    max_wait = max(base_wait, _get_env_int("DOCKER_RATE_LIMIT_MAX_WAIT_SECONDS", 1800))
    multiplier = 2 ** int(_DOCKER_RATE_LIMIT_STATE.get("consecutive_hits", 0) or 0)
    return min(base_wait * multiplier, max_wait)


def _activate_docker_rate_limit_cooldown(text: str) -> int:
    wait_seconds = _compute_docker_rate_limit_wait_seconds(text)
    _DOCKER_RATE_LIMIT_STATE["consecutive_hits"] = int(_DOCKER_RATE_LIMIT_STATE.get("consecutive_hits", 0) or 0) + 1
    _DOCKER_RATE_LIMIT_STATE["cooldown_until"] = time.time() + wait_seconds
    return wait_seconds


def _clear_docker_rate_limit_cooldown() -> None:
    _DOCKER_RATE_LIMIT_STATE["cooldown_until"] = 0.0
    _DOCKER_RATE_LIMIT_STATE["consecutive_hits"] = 0


def _wait_for_docker_rate_limit_cooldown(logger: logging.Logger, command: str) -> float:
    cooldown_until = float(_DOCKER_RATE_LIMIT_STATE.get("cooldown_until", 0.0) or 0.0)
    remaining = cooldown_until - time.time()
    if remaining <= 0:
        return 0.0

    logger.warning(
        "Docker cooldown ativo por rate limit; aguardando %s antes de executar novamente: %s",
        _format_wait_duration(remaining),
        command,
    )
    time.sleep(remaining)
    return remaining


def _build_debug_code_path(entry: Dict[str, Any], abs_target_path: str) -> str:
    project_root = Path(__file__).resolve().parents[2]
    configured_root = os.getenv("GENERATED_CODE_DEBUG_DIR")
    debug_root = Path(configured_root) if configured_root else (project_root / "out" / "generated_code_debug")
    if not debug_root.is_absolute():
        debug_root = project_root / debug_root

    repository = _slugify_fragment(entry.get("repository", "unknown"))
    feature_name = Path(entry.get("feature_file", "unknown_feature")).stem
    feature = _slugify_fragment(feature_name)
    target_name = Path(abs_target_path).name
    target_stem = Path(target_name).stem
    target_suffix = Path(target_name).suffix or ".txt"
    unique_id = int(time.time() * 1000)

    return str(
        debug_root
        / repository
        / feature
        / f"{target_stem}_{unique_id}_generated{target_suffix}"
    )


def _run_command_with_retries(
    cmd: str,
    execution_root: str,
    timeout_ms: int,
    logger: logging.Logger,
) -> Dict[str, Any]:
    docker_related = _is_docker_related_command(cmd)
    max_retries = max(0, _get_env_int("DOCKER_RATE_LIMIT_MAX_RETRIES", 2))
    rate_limit_retries = 0
    cooldown_waited_total = 0.0
    attempts = 0

    while True:
        attempts += 1
        if docker_related:
            cooldown_waited_total += _wait_for_docker_rate_limit_cooldown(logger, cmd)

        start = time.time()
        timeout_error: Optional[str] = None
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=execution_root,
                capture_output=True,
                text=True,
                timeout=timeout_ms / 1000,
                check=False,
            )
            duration = time.time() - start
            stdout_text = _coerce_process_output(proc.stdout)
            stderr_text = _coerce_process_output(proc.stderr)
            return_code = proc.returncode
        except subprocess.TimeoutExpired as exc:
            duration = time.time() - start
            stdout_text = _coerce_process_output(getattr(exc, "stdout", ""))
            stderr_text = _coerce_process_output(getattr(exc, "stderr", ""))
            return_code = -1
            timeout_error = f"timeout_after_{timeout_ms}ms"

        combined_output = f"{stdout_text}\n{stderr_text}"
        infrastructure_signals = _collect_infrastructure_signals(combined_output, timeout_error)
        harness_signals = _collect_harness_signals(combined_output)

        if docker_related and "docker_hub_rate_limit" in infrastructure_signals:
            wait_seconds = _activate_docker_rate_limit_cooldown(combined_output)
            if rate_limit_retries < max_retries:
                rate_limit_retries += 1
                logger.warning(
                    "Docker Hub rate limit detectado em %s. Retry %s/%s apos cooldown de %s.",
                    cmd,
                    rate_limit_retries,
                    max_retries,
                    _format_wait_duration(wait_seconds),
                )
                continue

        if docker_related and return_code == 0:
            _clear_docker_rate_limit_cooldown()

        return {
            "return_code": return_code,
            "stdout_text": stdout_text,
            "stderr_text": stderr_text,
            "duration": duration,
            "timeout_error": timeout_error,
            "attempts": attempts,
            "rate_limit_retries": rate_limit_retries,
            "cooldown_waited_seconds": round(cooldown_waited_total, 4),
            "infrastructure_signals": infrastructure_signals,
            "harness_signals": harness_signals,
        }


def _classify_test_execution_result(
    status: str,
    command_results: List[Dict[str, Any]],
    success: bool,
) -> Dict[str, Any]:
    contamination_categories: List[str] = []
    signals: List[str] = []

    for result in command_results:
        infra_signals = result.get("infrastructure_signals", [])
        harness_signals = result.get("harness_signals", [])
        if infra_signals and "infrastructure" not in contamination_categories:
            contamination_categories.append("infrastructure")
        if harness_signals and "harness" not in contamination_categories:
            contamination_categories.append("harness")
        signals.extend(infra_signals)
        signals.extend(harness_signals)

    signals = list(dict.fromkeys(signals))

    if status != "completed":
        primary_category = "skipped"
    elif success:
        primary_category = "success"
    elif "infrastructure" in contamination_categories:
        primary_category = "infrastructure_failure"
    elif "harness" in contamination_categories:
        primary_category = "harness_failure"
    else:
        primary_category = "model_failure"

    return {
        "primary_category": primary_category,
        "contaminated": bool(contamination_categories),
        "contamination_categories": contamination_categories,
        "signals": signals,
    }


def _build_skipped_test_execution(reason: str) -> Dict[str, Any]:
    classification = {
        "primary_category": "skipped",
        "contaminated": False,
        "contamination_categories": [],
        "signals": [],
    }
    return {
        "status": "skipped",
        "started": False,
        "reason": reason,
        "commands": [],
        "success": False,
        "legacy_success": False,
        "command_success": False,
        "functional_success": False,
        "metrics_available": False,
        "classification": classification,
    }


def _extract_expected_steps(feature_content: str) -> List[str]:
    steps: List[str] = []
    last_keyword = ""
    for raw in feature_content.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r'^(Given|When|Then|And|But)\s+(.+)$', line)
        if not match:
            continue
        keyword, body = match.groups()
        if keyword in {"And", "But"} and last_keyword:
            keyword = last_keyword
        else:
            last_keyword = keyword
        steps.append(body.strip())
    return steps


def count_gherkin_steps(feature_content: str) -> int:
    """Count distinct Gherkin step patterns after parameterization."""
    return len(extract_expected_step_patterns(feature_content))


def count_step_definitions(generated_code: str, language: str) -> int:
    """Count distinct step definition patterns in generated code."""
    return len(extract_step_patterns_from_code(generated_code))


def validate_step_count(feature_content: str, generated_code: str, language: str) -> dict:
    """
    Validate that generated code has the correct number of step definitions.
    
    Returns dict with:
    - valid: bool - whether counts match
    - gherkin_steps: int - expected count
    - generated_steps: int - actual count
    - message: str - explanation
    """
    gherkin_count = count_gherkin_steps(feature_content)
    generated_count = count_step_definitions(generated_code, language)
    
    valid = gherkin_count == generated_count
    
    if valid:
        message = f"✓ Step pattern count matches: {gherkin_count} distinct patterns"
    else:
        message = (
            f"✗ Step pattern mismatch: expected {gherkin_count} distinct patterns, "
            f"got {generated_count}"
        )
    
    return {
        "valid": valid,
        "gherkin_steps": gherkin_count,
        "generated_steps": generated_count,
        "message": message
    }


def _step_coverage_score(feature_content: str, generated_code: str) -> float:
    expected_patterns = extract_expected_step_patterns(feature_content)
    if not expected_patterns:
        return 0.0

    generated_patterns = extract_step_patterns_from_code(generated_code)
    matches = len(expected_patterns & generated_patterns)
    return matches / len(expected_patterns)


def _ecosystem_consistency_score(language: str, generated_code: str) -> float:
    lang = language.lower()
    code = generated_code.lower()

    if lang == "java":
        return 1.0 if ("@given" in code or "@when" in code or "@then" in code) and "require(" not in code else 0.0
    if lang == "ruby":
        return 1.0 if ("given(" in code or "when(" in code or "then(" in code) and "public class" not in code else 0.0
    if lang in {"nodejs", "javascript", "typescript", "js", "ts"}:
        return 1.0 if ("given(" in code or "when(" in code or "then(" in code) and "io.cucumber.java" not in code else 0.0
    return 0.0


def _syntax_signal_score(language: str, generated_code: str) -> float:
    lang = language.lower()
    code = generated_code

    if lang == "java":
        return 1.0 if code.count("{") == code.count("}") and "class " in code else 0.0
    if lang == "ruby":
        return 1.0 if (" do" in code and "end" in code) else 0.0
    if lang in {"javascript", "nodejs", "js"}:
        return 1.0 if code.count("{") == code.count("}") and "require(" in code else 0.0
    if lang in {"typescript", "ts"}:
        return 1.0 if code.count("{") == code.count("}") and "import" in code else 0.0
    return 0.0


def _command_alignment_score(language: str, commands: List[str], generated_code: str) -> float:
    if not commands:
        return 0.5

    lang = language.lower()
    joined_commands = " ".join(commands).lower()
    code = generated_code.lower()

    if lang == "java":
        command_ok = any(token in joined_commands for token in ["mvn", "gradle"])
        code_ok = "@" in code and ("@given" in code or "@when" in code or "@then" in code)
        return 1.0 if command_ok and code_ok else 0.0

    if lang == "ruby":
        command_ok = any(token in joined_commands for token in ["bundle", "rake", "cucumber"])
        code_ok = " do" in code and ("given(" in code or "when(" in code or "then(" in code)
        return 1.0 if command_ok and code_ok else 0.0

    if lang in {"nodejs", "javascript", "typescript", "js", "ts"}:
        command_ok = any(token in joined_commands for token in ["npm", "yarn", "pnpm", "node", "docker-compose"])
        code_ok = "@" not in code or "io.cucumber.java" not in code
        return 1.0 if command_ok and code_ok else 0.0

    return 0.0


def _outcome_verification_score(test_execution: Optional[Dict[str, Any]]) -> float:
    """
    Calcula score de verificação de outcome baseado na execução dos testes.
    
    Retorna score proporcional baseado em:
    - Se testes rodaram com sucesso
    - Quantos steps passaram (se métricas Cucumber disponíveis)
    
    Returns:
        float: Score de 0.0 (nenhum step passou) a 1.0 (todos passaram)
    """
    if not test_execution:
        return 0.0

    if test_execution.get("status") != "completed":
        return 0.0

    steps_total = test_execution.get("steps_total_count", 0) or 0
    steps_passed = test_execution.get("steps_success_count", 0) or 0
    scenarios_total = test_execution.get("scenarios_total_count", 0) or 0
    scenarios_passed = test_execution.get("scenarios_success_count", 0) or 0

    if steps_total > 0:
        return steps_passed / steps_total
    if scenarios_total > 0:
        return scenarios_passed / scenarios_total

    if test_execution.get("command_success", test_execution.get("success")):
        return 1.0

    return 0.0


def _tests_passed_when_executed(test_execution: Optional[Dict[str, Any]]) -> bool:
    if not test_execution or test_execution.get("status") != "completed":
        return True

    if has_execution_metrics(test_execution):
        return compute_functional_execution_success(test_execution)

    return bool(test_execution.get("command_success", test_execution.get("success")))


def _verdict_from_score(score: float, hard_checks: Dict[str, bool]) -> str:
    if all(hard_checks.values()) and score >= 0.75:
        return "pass"
    if score >= 0.55:
        return "needs_review"
    return "fail"


def _parse_count_block(text: str, label: str) -> Optional[Dict[str, int]]:
    pattern = re.compile(rf'(?:(\d+)\s+)?{label}s?\s*\(([^)]*)\)', flags=re.IGNORECASE)
    status_item = re.compile(r"(\d+)\s+([\w]+)")

    matches = pattern.findall(text)
    if not matches:
        return None

    parsed = {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "undefined": 0,
        "pending": 0,
        "ambiguous": 0,
    }
    for total_text, details in matches:
        item_total = int(total_text) if total_text else 0
        item = {
            "total": item_total,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "undefined": 0,
            "pending": 0,
            "ambiguous": 0,
        }
        for value, status in status_item.findall(details.lower()):
            if status in item:
                item[status] = int(value)
        if item["total"] == 0:
            item["total"] = sum(v for k, v in item.items() if k != "total")
        for key in parsed:
            parsed[key] += item[key]

    if parsed["total"] == 0:
        return None
    return parsed


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", text)


def _strip_container_prefix(line: str) -> str:
    return re.sub(r"^[^|]+\|\s*", "", line).strip()


def _coerce_process_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _sanitize_process_output(value: Any, limit: Optional[int] = None) -> str:
    text = _coerce_process_output(value)
    if limit is not None and limit > 0:
        text = text[-limit:]
    return ''.join(
        char for char in text
        if char == '\n' or char == '\t' or char == '\r' or ord(char) >= 32
    )


def _parse_docker_compose_command(command: str) -> Optional[Dict[str, Any]]:
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()

    if not parts:
        return None

    cli_tokens: List[str]
    idx: int
    if parts[0] == "docker-compose":
        cli_tokens = ["docker-compose"]
        idx = 1
    elif len(parts) >= 2 and parts[0] == "docker" and parts[1] == "compose":
        cli_tokens = ["docker", "compose"]
        idx = 2
    else:
        return None

    compose_subcommands = {
        "build", "config", "create", "down", "exec", "logs", "pause",
        "port", "ps", "pull", "push", "restart", "rm", "run", "start",
        "stop", "top", "unpause", "up",
    }

    prefix_tokens: List[str] = []
    while idx < len(parts) and parts[idx] not in compose_subcommands:
        prefix_tokens.append(parts[idx])
        idx += 1

    if idx >= len(parts):
        return None

    return {
        "parts": parts,
        "cli_tokens": cli_tokens,
        "prefix_tokens": prefix_tokens,
        "prefix": shlex.join(cli_tokens + prefix_tokens),
        "subcommand": parts[idx],
        "args": parts[idx + 1:],
    }


def _collapse_multiline_summary_lines(lines: List[str]) -> List[str]:
    result: List[str] = []
    i = 0
    while i < len(lines):
        clean = _strip_container_prefix(lines[i])
        if re.fullmatch(r"\d+", clean) and i + 1 < len(lines):
            nxt = _strip_container_prefix(lines[i + 1])
            if re.match(r"(scenarios?|steps?)\s*\(", nxt, re.IGNORECASE):
                lines[i + 1] = clean + " " + lines[i + 1]
                i += 1
                continue

        if re.search(r"(scenarios?|steps?)\s*\(", clean, re.IGNORECASE) and ")" not in clean:
            parts = [clean]
            i += 1
            while i < len(lines):
                nxt = _strip_container_prefix(lines[i])
                parts.append(nxt)
                i += 1
                if ")" in nxt:
                    break
            result.append(" ".join(parts))
            continue

        result.append(lines[i])
        i += 1
    return result


def _extract_existing_json_report_path(command: str) -> Optional[str]:
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()

    for idx, token in enumerate(parts):
        if token == "-c" and idx + 1 < len(parts):
            nested = _extract_existing_json_report_path(parts[idx + 1])
            if nested:
                return nested

        if token in {"--format", "-f"} and idx + 1 < len(parts):
            fmt = parts[idx + 1]
            if fmt.startswith("json:"):
                return fmt.split(":", 1)[1]
            if fmt == "json":
                for out_idx in range(idx + 2, len(parts) - 1):
                    if parts[out_idx] in {"--out", "-o"}:
                        return parts[out_idx + 1]
    return None


def _inject_json_report_path(command: str, json_report_path: str) -> str:
    lowered = command.lower()
    if "bundle exec cucumber" in lowered:
        return f"{command} --format json --out {json_report_path}"
    if "cucumber" in lowered:
        return f"{command} --format json:{json_report_path}"
    return command


def _resolve_report_path(execution_root: str, report_path: Optional[str]) -> Optional[str]:
    if not report_path:
        return None
    if os.path.isabs(report_path):
        return report_path
    return os.path.join(execution_root, report_path)


def _enhance_cucumber_command_with_json(cmd: str, execution_root: str) -> tuple[str, Optional[str]]:
    """
    Aprimora comando Cucumber para gerar JSON output quando possível.
    
    Returns:
        Tupla de (comando_modificado, caminho_json_relativo)
        Se não for comando Cucumber, retorna (cmd, None)
    """
    lowered = cmd.lower()

    # Não mexer em comandos Docker Compose nem em comandos down do dataset.
    if _parse_docker_compose_command(cmd) is not None:
        return cmd, None

    existing_report = _extract_existing_json_report_path(cmd)
    if existing_report:
        return cmd, existing_report

    json_report_file = f"cucumber-report-{int(time.time())}.json"

    try:
        parts = shlex.split(cmd)
    except ValueError:
        parts = []

    if "-c" in parts:
        idx = parts.index("-c")
        if idx + 1 < len(parts):
            inner_command = parts[idx + 1]
            inner_existing = _extract_existing_json_report_path(inner_command)
            if inner_existing:
                return cmd, inner_existing
            if "cucumber" in inner_command.lower() and _parse_docker_compose_command(inner_command) is None:
                parts[idx + 1] = _inject_json_report_path(inner_command, json_report_file)
                return shlex.join(parts), json_report_file

    direct_cucumber_tokens = False
    if parts:
        lowered_parts = [part.lower() for part in parts]
        direct_cucumber_tokens = (
            lowered_parts[0] in {"cucumber", "cucumber-js"}
            or lowered_parts[:3] == ["bundle", "exec", "cucumber"]
            or lowered_parts[:2] == ["npx", "cucumber"]
            or lowered_parts[:2] == ["npx", "cucumber-js"]
            or lowered_parts[:3] == ["pnpm", "exec", "cucumber"]
            or lowered_parts[:3] == ["pnpm", "exec", "cucumber-js"]
            or lowered_parts[:3] == ["ruby", "-s", "cucumber"]
        )

    if direct_cucumber_tokens:
        return _inject_json_report_path(cmd, json_report_file), json_report_file

    return cmd, None


def _parse_cucumber_json_report(json_path: str) -> Optional[Dict[str, Any]]:
    """
    Parse Cucumber JSON report gerado com --format json.
    
    Returns:
        Métricas no mesmo formato que parse_cucumber_metrics()
    """
    import json
    
    if not os.path.exists(json_path):
        return None
    
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            cucumber_json = json.load(f)
        
        # Cucumber JSON é uma lista de features
        if not isinstance(cucumber_json, list):
            return None
        
        # Contar steps e scenarios
        total_scenarios = 0
        passed_scenarios = 0
        failed_scenarios = 0
        
        total_steps = 0
        passed_steps = 0
        failed_steps = 0
        skipped_steps = 0
        undefined_steps = 0
        pending_steps = 0
        ambiguous_steps = 0
        
        for feature in cucumber_json:
            for element in feature.get('elements', []):
                # Scenarios/Scenario Outlines
                if element.get('type') in ['scenario', 'scenario_outline']:
                    total_scenarios += 1
                    scenario_passed = True
                    
                    for step in element.get('steps', []):
                        total_steps += 1
                        result = step.get('result', {})
                        status = result.get('status', 'unknown')
                        
                        if status == 'passed':
                            passed_steps += 1
                        elif status == 'failed':
                            failed_steps += 1
                            scenario_passed = False
                        elif status == 'skipped':
                            skipped_steps += 1
                            scenario_passed = False
                        elif status == 'undefined':
                            undefined_steps += 1
                            scenario_passed = False
                        elif status == 'pending':
                            pending_steps += 1
                            scenario_passed = False
                        elif status == 'ambiguous':
                            ambiguous_steps += 1
                            scenario_passed = False
                    
                    if scenario_passed:
                        passed_scenarios += 1
                    else:
                        failed_scenarios += 1
        
        return {
            "scenarios": {
                "total": total_scenarios,
                "passed": passed_scenarios,
                "failed": failed_scenarios,
                "skipped": 0,  # JSON não distingue skipped scenarios
                "undefined": 0,
                "pending": 0,
                "ambiguous": 0,
            },
            "steps": {
                "total": total_steps,
                "passed": passed_steps,
                "failed": failed_steps,
                "skipped": skipped_steps,
                "undefined": undefined_steps,
                "pending": pending_steps,
                "ambiguous": ambiguous_steps,
            },
            "scenarios_success_count": passed_scenarios,
            "steps_success_count": passed_steps,
            "scenario_success_rate": (passed_scenarios / total_scenarios) if total_scenarios else 0.0,
            "step_success_rate": (passed_steps / total_steps) if total_steps else 0.0,
            "undefined_steps_count": undefined_steps,
            "pending_steps_count": pending_steps,
            "ambiguous_steps_count": ambiguous_steps,
            "failed_steps_count": failed_steps,
            "failed_scenarios_count": failed_scenarios,
            "_source": "json",  # Marcar que veio de JSON
        }
    
    except Exception as e:
        logging.warning(f"Failed to parse Cucumber JSON report: {e}")
        return None


def parse_cucumber_metrics(output_text: str) -> Optional[Dict[str, Any]]:
    """Parser original baseado em texto - mantido como fallback"""
    output_text = _strip_ansi(output_text)
    lines = output_text.splitlines()
    lines = _collapse_multiline_summary_lines(lines)
    normalized_text = "\n".join(_strip_container_prefix(line) for line in lines)

    scenarios = _parse_count_block(normalized_text, "scenario")
    steps = _parse_count_block(normalized_text, "step")

    if not scenarios and not steps:
        return None

    scenarios = scenarios or {
        "total": 0, "passed": 0, "failed": 0, "skipped": 0, "undefined": 0, "pending": 0, "ambiguous": 0
    }
    steps = steps or {
        "total": 0, "passed": 0, "failed": 0, "skipped": 0, "undefined": 0, "pending": 0, "ambiguous": 0
    }

    result = {
        "scenarios": scenarios,
        "steps": steps,
        "scenarios_success_count": scenarios["passed"],
        "steps_success_count": steps["passed"],
        "scenario_success_rate": (scenarios["passed"] / scenarios["total"]) if scenarios["total"] else 0.0,
        "step_success_rate": (steps["passed"] / steps["total"]) if steps["total"] else 0.0,
        "undefined_steps_count": steps["undefined"],
        "pending_steps_count": steps["pending"],
        "ambiguous_steps_count": steps["ambiguous"],
        "failed_steps_count": steps["failed"],
        "failed_scenarios_count": scenarios["failed"],
        "_source": "text",  # Marcar que veio de parsing de texto
    }
    return result


def _trial_pass_for_metrics(metrics: ExecutionMetrics) -> bool:
    """
    Determina se a tentativa "passou" usando todos os 3 cenários de efetividade:
    1. Compilação: código sintaticamente válido
    2. Execução: todos os steps passaram
    3. Reprodução: reproduz as funções originais (F1 >= 0.5)
    
    Retorna True apenas se todos os 3 passarem.
    """
    step_count_validation = metrics.step_count_validation or {}
    if step_count_validation and not step_count_validation.get("valid", False):
        return False

    if not metrics.effectiveness:
        # Fallback para lógica antiga se efetividade não foi coletada
        if metrics.test_execution and metrics.test_execution.get("status") == "completed":
            return bool(metrics.test_execution.get("success"))
        return bool(metrics.success)
    
    # Verificar todos os 3 cenários
    return metrics.get_all_scenarios_pass()


def _compute_pass_curves(n: int, c: int) -> Dict[str, Any]:
    """
    Calcula pass@k e pass^k curves baseado em sucessos dos 3 cenários.
    
    Args:
        n: Total de tentativas
        c: Número de sucessos (todos os 3 cenários passando)
    
    Returns:
        Dicionário com n, c, e curvas de pass_at_k e pass_hat_k
    """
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


def _compute_pass_curves_by_steps(metrics_results: List[ExecutionMetrics]) -> Dict[str, Any]:
    """
    Calcula pass@k usando taxa de steps como métrica.
    Para cada entrada/tentativa, calcula steps_passed/steps_total.
    
    Args:
        metrics_results: Lista de métricas de execução
    
    Returns:
        Dicionário com agregações por steps
    """
    if not metrics_results:
        return {"total_steps": 0, "passed_steps": 0, "pass_rate": 0.0}
    
    total_steps = 0
    passed_steps = 0
    
    for metrics in metrics_results:
        if metrics.effectiveness and metrics.effectiveness.get("execution"):
            exec_info = metrics.effectiveness["execution"]
            steps_total = exec_info.get("steps_total", 0)
            steps_passed = exec_info.get("steps_passed", 0)
            total_steps += steps_total
            passed_steps += steps_passed
    
    pass_rate = passed_steps / total_steps if total_steps > 0 else 0.0
    
    return {
        "total_steps": total_steps,
        "passed_steps": passed_steps,
        "pass_rate": round(pass_rate, 6),
    }


def evaluate_generated_output(
    entry: Dict[str, Any],
    generated_code: str,
    test_execution: Optional[Dict[str, Any]] = None,
    step_count_validation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    feature_content = entry.get("feature_content", "")
    language = entry.get("language", "unknown")
    commands = entry.get("commands", [])

    step_coverage = _step_coverage_score(feature_content, generated_code)
    ecosystem_consistency = _ecosystem_consistency_score(language, generated_code)
    syntax_signal = _syntax_signal_score(language, generated_code)
    command_alignment = _command_alignment_score(language, commands, generated_code)
    outcome_verification = _outcome_verification_score(test_execution)
    exact_step_count = (
        bool(step_count_validation.get("valid"))
        if isinstance(step_count_validation, dict)
        else True
    )

    weighted_total = (
        (step_coverage * EVAL_WEIGHTS["step_coverage"]) +
        (ecosystem_consistency * EVAL_WEIGHTS["ecosystem_consistency"]) +
        (syntax_signal * EVAL_WEIGHTS["syntax_signal"]) +
        (command_alignment * EVAL_WEIGHTS["command_alignment"]) +
        (outcome_verification * EVAL_WEIGHTS["outcome_verification"])
    )
    raw_scores = {
        "step_coverage": round(step_coverage, 4),
        "ecosystem_consistency": round(ecosystem_consistency, 4),
        "syntax_signal": round(syntax_signal, 4),
        "command_alignment": round(command_alignment, 4),
        "outcome_verification": round(outcome_verification, 4),
    }
    raw_average_score = round(sum(raw_scores.values()) / len(raw_scores), 4)
    weighted_scores = {
        key: round(raw_scores[key] * EVAL_WEIGHTS[key], 4)
        for key in raw_scores
    }

    hard_checks = {
        "exact_step_count": exact_step_count,
        "minimum_step_coverage": step_coverage >= 0.80,
        "ecosystem_consistent": ecosystem_consistency >= 1.0,
        "tests_passed_when_executed": _tests_passed_when_executed(test_execution),
    }

    verdict = _verdict_from_score(weighted_total, hard_checks)
    reasons = []
    if not hard_checks["exact_step_count"]:
        reasons.append("step_count_mismatch")
    if not hard_checks["minimum_step_coverage"]:
        reasons.append("step_coverage_below_threshold")
    if not hard_checks["ecosystem_consistent"]:
        reasons.append("ecosystem_inconsistency_detected")
    if not hard_checks["tests_passed_when_executed"]:
        reasons.append("test_execution_failed")
    if not reasons and verdict == "needs_review":
        reasons.append("score_in_review_band")
    if not hard_checks["exact_step_count"]:
        verdict = "fail"

    execution_readiness = round(weighted_total, 4)
    return {
        "eval_version": EVAL_VERSION,
        "raw_scores": raw_scores,
        "raw_average_score": raw_average_score,
        "weighted_scores": weighted_scores,
        "criteria": {
            "step_coverage": {
                "score": round(step_coverage, 4),
                "weight": EVAL_WEIGHTS["step_coverage"],
            },
            "ecosystem_consistency": {
                "score": round(ecosystem_consistency, 4),
                "weight": EVAL_WEIGHTS["ecosystem_consistency"],
            },
            "syntax_signal": {
                "score": round(syntax_signal, 4),
                "weight": EVAL_WEIGHTS["syntax_signal"],
            },
            "command_alignment": {
                "score": round(command_alignment, 4),
                "weight": EVAL_WEIGHTS["command_alignment"],
            },
            "outcome_verification": {
                "score": round(outcome_verification, 4),
                "weight": EVAL_WEIGHTS["outcome_verification"],
            },
        },
        "composite_score": execution_readiness,
        "verdict": verdict,
        "hard_checks": hard_checks,
        "reasons": reasons,
        "functional_execution_success": (
            compute_functional_execution_success(test_execution)
            if test_execution else False
        ),
        "command_execution_success": (
            bool(test_execution.get("command_success", test_execution.get("success")))
            if test_execution else False
        ),
        # Compat fields for old readers:
        "step_coverage_score": round(step_coverage, 4),
        "ecosystem_consistency_score": round(ecosystem_consistency, 4),
        "syntax_signal_score": round(syntax_signal, 4),
        "command_alignment_score": round(command_alignment, 4),
        "outcome_verification_score": round(outcome_verification, 4),
        "execution_readiness_score": execution_readiness,
    }


def _resolve_execution_root(entry: Dict[str, Any]) -> Optional[str]:
    snapshot_path = entry.get("snapshot_path")
    if snapshot_path and os.path.isdir(snapshot_path):
        return snapshot_path

    repo_path = entry.get("repo_path") or entry.get("normalized_repo_path")
    if repo_path and os.path.isdir(repo_path):
        return repo_path

    return None


def _resolve_step_definition_file(entry: Dict[str, Any], execution_root: str) -> Optional[Dict[str, Any]]:
    target_step_file = resolve_target_step_definition_file(entry)
    if not target_step_file:
        return None

    abs_path = target_step_file.get("abs_path")
    if abs_path and abs_path.startswith(execution_root):
        resolved = dict(target_step_file)
        resolved["resolved_abs_path"] = abs_path
        return resolved

    file_path = target_step_file.get("path", "")
    if not file_path:
        return None

    resolved_abs_path = file_path if os.path.isabs(file_path) else os.path.join(execution_root, file_path)
    resolved = dict(target_step_file)
    resolved["resolved_abs_path"] = resolved_abs_path
    return resolved


def _docker_compose_down_from_up(command: str) -> Optional[str]:
    parsed = _parse_docker_compose_command(command)
    if not parsed or parsed["subcommand"] != "up":
        return None
    return f'{parsed["prefix"]} down -v --remove-orphans'


def _ensure_remove_orphans_down(command: str) -> str:
    normalized = command.strip()
    if re.search(r'^(docker(?:-compose| compose)).*\sdown(?:\s|$)', normalized):
        if "--remove-orphans" not in normalized:
            normalized += " --remove-orphans"
        return normalized
    return command


def _command_truly_failed(return_code: int, cucumber_metrics: Optional[Dict[str, Any]], stderr: str) -> bool:
    """
    Determina se comando realmente falhou (não é apenas warning Docker).
    
    Falhas verdadeiras:
    - return_code != 0 E (undefined > 0 OU failed > 0 OU sem cucumber_metrics)
    - ReferenceError, TypeError, SyntaxError em stderr
    - Permission denied em stderr
    
    Não são falhas:
    - Warnings do docker-compose sobre 'version is obsolete'
    - Build messages do Docker (Built, Creating, Created)
    - Container lifecycle messages (Starting, Stopping, Stopped)
    """
    # Se tem cucumber metrics, verificar se realmente falhou
    if cucumber_metrics:
        steps = cucumber_metrics.get('steps', {})
        scenarios = cucumber_metrics.get('scenarios', {})
        undefined = steps.get('undefined', 0)
        failed = steps.get('failed', 0)
        pending = steps.get('pending', 0)
        ambiguous = steps.get('ambiguous', 0)
        
        # Se tem steps problemáticos, é falha real independentemente do exit code
        if undefined > 0 or failed > 0 or pending > 0 or ambiguous > 0:
            return True

        if scenarios.get('total', 0) > 0 and scenarios.get('passed', 0) < scenarios.get('total', 0):
            return True
        
        # Se passou todos os steps, não é falha (só warnings Docker)
        passed = steps.get('passed', 0)
        total = steps.get('total', 0)
        if passed == total > 0:
            return False

    if return_code == 0:
        return False
    
    # Verificar erros reais no stderr
    stderr_lower = stderr.lower()
    real_errors = [
        'referenceerror', 'typeerror', 'syntaxerror', 'error:',
        'permission denied', 'cannot find module',
        'fatal:', 'failed to compile', 'compilation error',
        'module not found', 'enoent:', 'eacces:',
    ]
    
    for err in real_errors:
        if err in stderr_lower:
            return True
    
    # Warnings Docker que não são erros reais
    docker_noise = [
        'version` is obsolete',
        'attribute `version` is obsolete',
        'level=warning',
    ]
    
    # Se stderr só tem ruído Docker, não é falha real
    has_only_docker_noise = any(noise in stderr_lower for noise in docker_noise)
    if has_only_docker_noise and len(stderr) < 500:
        return False
    
    # Se return_code != 0 mas sem evidências de erro real, considerar falha
    return True


def fix_common_permissions(execution_root: str) -> None:
    """
    Corrige permissões de executáveis comuns no HOST que frequentemente causam
    'Permission denied' em containers Docker.
    
    Executáveis tratados:
    - gradlew, mvnw (Java/Gradle/Maven wrappers)
    - Scripts .sh em todo o projeto
    - Scripts .js, .cjs em scripts/ e lib/
    """
    import logging
    logger = logging.getLogger(__name__)
    
    executables = ["gradlew", "./gradlew", "mvnw", "./mvnw"]
    
    # Corrige executáveis específicos no HOST
    for exe in executables:
        subprocess.run(
            f"chmod +x {exe} 2>/dev/null || true",
            shell=True,
            cwd=execution_root,
            capture_output=True
        )
    
    # Corrige scripts shell em todo o projeto (HOST)
    subprocess.run(
        "find . -name '*.sh' -type f -exec chmod +x {} + 2>/dev/null || true",
        shell=True,
        cwd=execution_root,
        capture_output=True
    )
    
    # Corrige scripts JavaScript em scripts/ (HOST)
    subprocess.run(
        "find ./scripts -type f \\( -name '*.js' -o -name '*.cjs' \\) -exec chmod +x {} + 2>/dev/null || true",
        shell=True,
        cwd=execution_root,
        capture_output=True
    )
    
    # Corrige scripts JavaScript em lib/ (HOST) - IMPORTANTE para ALKiln
    subprocess.run(
        "find ./lib -type f -name '*.js' -exec chmod +x {} + 2>/dev/null || true",
        shell=True,
        cwd=execution_root,
        capture_output=True
    )
    
    logger.debug(f"Permissões corrigidas no HOST: {execution_root}")


def fix_permissions_in_container(execution_root: str) -> None:
    """
    Corrige permissões DENTRO dos containers Docker após docker-compose up.
    Útil para arquivos criados durante build/npm install dentro do container.
    """
    import logging
    logger = logging.getLogger(__name__)
    
    # Lista containers em execução neste diretório
    result = subprocess.run(
        "docker-compose ps -q",
        shell=True,
        cwd=execution_root,
        capture_output=True,
        text=True
    )
    
    container_ids = result.stdout.strip().split('\n')
    
    for container_id in container_ids:
        if not container_id:
            continue
        
        # Corrige permissões dentro do container
        subprocess.run(
            f"docker exec {container_id} sh -c 'find ./lib -name \"*.js\" -exec chmod +x {{}} + 2>/dev/null || true' 2>/dev/null || true",
            shell=True,
            capture_output=True
        )
        subprocess.run(
            f"docker exec {container_id} sh -c 'find ./scripts -name \"*.js\" -exec chmod +x {{}} + 2>/dev/null || true' 2>/dev/null || true",
            shell=True,
            capture_output=True
        )
    
    logger.debug(f"Tentou corrigir permissões dentro dos containers")


def _normalize_test_commands(commands: List[str]) -> List[str]:
    normalized_commands: List[str] = []
    seen: set[str] = set()

    for raw_cmd in commands:
        cmd = raw_cmd.strip()
        if not cmd or cmd in seen:
            continue
        seen.add(cmd)
        normalized_commands.append(cmd)

    return normalized_commands


def _extract_code_from_single_response(
    metrics: ExecutionMetrics,
    entry: Dict[str, Any],
) -> Optional[str]:
    from utils.code_extract import (
        detect_actual_language,
        extract_and_validate_code,
        get_file_extension,
        looks_like_truncated_response,
    )

    language = entry.get("language", "")
    extracted_code = extract_and_validate_code(metrics.raw_response, language)
    truncated = looks_like_truncated_response(metrics.raw_response, language)
    metrics.generation_diagnostics = {
        "attempts": 1,
        "response_looks_truncated": truncated,
        "retry_used": False,
    }

    if extracted_code:
        detected_lang = detect_actual_language(extracted_code)
        if detected_lang != "unknown":
            metrics.generation_diagnostics["detected_actual_language"] = detected_lang
            metrics.generation_diagnostics["detected_extension"] = get_file_extension(detected_lang)

    if truncated and not extracted_code:
        logging.info("      [Generation] Response looks truncated, but retry is disabled; keeping single-attempt result")

    return extracted_code


def execute_tests_for_generated_code(
    entry: Dict[str, Any],
    generated_code: str,
    timeout_ms: int,
) -> Dict[str, Any]:
    logger = logging.getLogger(__name__)
    
    commands = entry.get("commands", [])
    if not commands:
        logger.warning("No commands found for test execution")
        return _build_skipped_test_execution("no_commands")
    commands = _normalize_test_commands(commands)
    logger.info(f"Prepared {len(commands)} test command(s) without rewriting dataset commands")

    execution_root = _resolve_execution_root(entry)
    if not execution_root:
        logger.error("Could not resolve execution root")
        return _build_skipped_test_execution("execution_root_not_found")
    logger.info(f"Execution root: {execution_root}")
    
    # Corrigir permissões no HOST antes de executar comandos
    fix_common_permissions(execution_root)
    logger.info(f"Permissions fixed on HOST")

    target = _resolve_step_definition_file(entry, execution_root)
    if not target:
        logger.error("Could not resolve step definition file")
        return _build_skipped_test_execution("step_definition_target_not_found")
    logger.info(f"Target step definition file: {target.get('path')}")

    abs_target_path = target.get("resolved_abs_path")

    if not abs_target_path:
        logger.error("Target absolute path is missing")
        return _build_skipped_test_execution("step_definition_abs_path_missing")

    original_content = ""
    if os.path.exists(abs_target_path):
        with open(abs_target_path, "r", encoding="utf-8") as f:
            original_content = f.read()
        logger.info(f"Original content loaded ({len(original_content)} chars)")
    else:
        original_content = target.get("content", "")
        logger.info(f"Using target content ({len(original_content)} chars)")

    os.makedirs(os.path.dirname(abs_target_path), exist_ok=True)
    logger.info(f"Directories created/verified")

    command_results = []
    json_report_files = []  # Guardar arquivos JSON temporários para limpeza
    
    # Pre-execution validation (detects semantic issues before docker runs)
    language = entry.get("language", "").lower()
    is_valid, issues = validate_code_preexecution(
        generated_code,
        language,
        target_file_path=target.get("path") or abs_target_path,
    )
    if not is_valid:
        logger.warning(f"\n[Pre-execution Validation] ⚠️  {len(issues)} issue(s) detected:")
        for issue in issues:
            logger.warning(f"  - {issue}")
    else:
        logger.info(f"[Pre-execution Validation] ✓ No obvious issues detected")
    
    # Save generated code for inspection
    debug_code_path = _build_debug_code_path(entry, abs_target_path)
    try:
        os.makedirs(os.path.dirname(debug_code_path), exist_ok=True)
        with open(debug_code_path, 'w', encoding='utf-8') as f:
            f.write(generated_code)
        logger.info(f"✓ Generated code saved outside execution tree to {debug_code_path}")
    except Exception as e:
        logger.warning(f"Could not save debug code: {e}")
    
    try:
        with open(abs_target_path, "w", encoding="utf-8") as f:
            f.write(generated_code)
        logger.info(f"✓ Generated code written to {abs_target_path} ({len(generated_code)} chars)")

        for cmd_idx, cmd in enumerate(commands):
            logger.info(f"\n[Command {cmd_idx + 1}/{len(commands)}] Executing: {cmd}")
            
            # Tentar melhorar comando Cucumber para gerar JSON
            original_cmd = cmd
            enhanced_cmd, json_report_file = _enhance_cucumber_command_with_json(cmd, execution_root)
            json_report_path = _resolve_report_path(execution_root, json_report_file)
            if json_report_file:
                logger.info(f"  JSON report target: {json_report_file}")
                cmd = enhanced_cmd
                if enhanced_cmd != original_cmd:
                    logger.info(f"  Enhanced execution command: {cmd}")
                if json_report_path and enhanced_cmd != original_cmd:
                    json_report_files.append(json_report_path)
            
            is_docker_compose_up = 'docker-compose up' in cmd or 'docker compose up' in cmd
            
            run_result = _run_command_with_retries(cmd, execution_root, timeout_ms, logger)
            duration = run_result["duration"]
            stdout_text = run_result["stdout_text"]
            stderr_text = run_result["stderr_text"]
            combined_output = f"{stdout_text}\n{stderr_text}"
            timeout_error = run_result["timeout_error"]

            # Se for docker-compose up, aguardar e corrigir permissões nos containers
            if is_docker_compose_up and run_result["return_code"] == 0:
                logger.info(f"  Docker containers started, fixing permissions inside containers...")
                time.sleep(2)
                fix_permissions_in_container(execution_root)

            cucumber_metrics = None
            if json_report_path:
                cucumber_metrics = _parse_cucumber_json_report(json_report_path)
                if cucumber_metrics:
                    logger.info(f"  ✓ Parsed Cucumber JSON report successfully")
                else:
                    logger.warning(f"  Could not parse JSON report, falling back to text parsing")

            if not cucumber_metrics:
                cucumber_metrics = parse_cucumber_metrics(combined_output)

            logger.info(f"  Return code: {run_result['return_code']}")
            logger.info(f"  Duration: {duration:.2f}s")
            logger.info(f"  Attempts: {run_result['attempts']}")
            if run_result["rate_limit_retries"]:
                logger.warning(
                    "  Docker rate-limit retries used: %s (cooldown waited %.2fs)",
                    run_result["rate_limit_retries"],
                    run_result["cooldown_waited_seconds"],
                )
            logger.info(f"  Stdout lines: {len(stdout_text.splitlines())}")
            logger.info(f"  Stderr lines: {len(stderr_text.splitlines())}")

            if cucumber_metrics:
                logger.info(f"  Cucumber metrics: {cucumber_metrics}")

            if stderr_text:
                stderr_lines = stderr_text.splitlines()
                if run_result["return_code"] != 0:
                    logger.error(f"  ✗ Command FAILED - stderr output:")
                    for line in stderr_lines:
                        logger.error(f"    {line}")
                else:
                    logger.debug(f"  Stdout (last 500 chars):\n{stdout_text[-500:]}")

            if stdout_text:
                logger.debug(f"  Stdout (last 500 chars):\n{stdout_text[-500:]}")

            truly_failed = (
                bool(timeout_error)
                or _command_truly_failed(run_result["return_code"], cucumber_metrics, stderr_text)
            )

            stdout_safe = _sanitize_process_output(stdout_text)
            stderr_safe = _sanitize_process_output(stderr_text)
            stdout_tail = _sanitize_process_output(stdout_text, limit=2000)
            stderr_tail = _sanitize_process_output(stderr_text, limit=2000)

            command_results.append({
                "original_command": original_cmd,
                "command": cmd,
                "return_code": run_result["return_code"],
                "duration_seconds": round(duration, 4),
                "stdout": stdout_safe,
                "stderr": stderr_safe,
                "stdout_tail": stdout_tail,
                "stderr_tail": stderr_tail,
                "success": not truly_failed,
                "error": timeout_error,
                "cucumber_metrics": cucumber_metrics,
                "attempts": run_result["attempts"],
                "rate_limit_retries": run_result["rate_limit_retries"],
                "cooldown_waited_seconds": run_result["cooldown_waited_seconds"],
                "infrastructure_signals": run_result["infrastructure_signals"],
                "harness_signals": run_result["harness_signals"],
            })

            if timeout_error:
                logger.error(f"  ✗ TIMEOUT after {duration:.2f}s (limit: {timeout_ms}ms)")
                logger.error(f"  Partial stdout lines: {len(stdout_text.splitlines())}")
                logger.error(f"  Partial stderr lines: {len(stderr_text.splitlines())}")
                break

            if truly_failed:
                logger.warning(f"  Command truly failed with code {run_result['return_code']}")
                break

            logger.info(f"  ✓ Command succeeded")

        command_success = bool(command_results) and all(item["success"] for item in command_results)
        cucumber_metrics = None
        for item in reversed(command_results):
            if item.get("cucumber_metrics"):
                cucumber_metrics = item["cucumber_metrics"]
                break
        steps_success_count = (cucumber_metrics or {}).get("steps_success_count", 0)
        scenarios_success_count = (cucumber_metrics or {}).get("scenarios_success_count", 0)
        steps_total_count = ((cucumber_metrics or {}).get("steps") or {}).get("total", 0)
        scenarios_total_count = ((cucumber_metrics or {}).get("scenarios") or {}).get("total", 0)
        metrics_available = steps_total_count > 0 or scenarios_total_count > 0
        functional_success = compute_functional_execution_success({
            "steps_success_count": steps_success_count,
            "scenarios_success_count": scenarios_success_count,
            "steps_total_count": steps_total_count,
            "scenarios_total_count": scenarios_total_count,
        })
        legacy_success = command_success
        reported_success = functional_success if metrics_available else command_success
        classification = _classify_test_execution_result(
            status="completed",
            command_results=command_results,
            success=reported_success,
        )
        
        # Log summary
        logger.info(f"\n[Test Summary]")
        logger.info(f"  Total commands executed: {len(command_results)}")
        logger.info(f"  Command success: {command_success}")
        logger.info(f"  Functional success: {functional_success}")
        logger.info(f"  Classification: {classification['primary_category']}")
        
        # Show errors from first failed command
        for idx, result in enumerate(command_results):
            if not result['success']:
                logger.error(f"\n  ✗ Command {idx+1} FAILED (code {result['return_code']}): {result['command']}")
                if result.get('stderr'):
                    logger.error(f"    Full stderr output:")
                    for line in result['stderr'].splitlines():
                        logger.error(f"      {line}")
                if result.get('stdout'):
                    logger.error(f"    Full stdout output:")
                    for line in result['stdout'].splitlines():
                        logger.error(f"      {line}")
                break
        
        if cucumber_metrics:
            steps_ok = cucumber_metrics.get("steps_success_count", 0)
            steps_tot = (cucumber_metrics.get("steps") or {}).get("total", 0)
            scenarios_ok = cucumber_metrics.get("scenarios_success_count", 0)
            scenarios_tot = (cucumber_metrics.get("scenarios") or {}).get("total", 0)
            logger.info(f"  Steps: {steps_ok}/{steps_tot} passed")
            logger.info(f"  Scenarios: {scenarios_ok}/{scenarios_tot} passed")
        else:
            logger.warning(f"  No cucumber metrics found")

        return {
            "status": "completed",
            "started": bool(command_results),
            "success": reported_success,
            "legacy_success": legacy_success,
            "command_success": command_success,
            "functional_success": functional_success,
            "metrics_available": metrics_available,
            "commands": command_results,
            "target_file": abs_target_path,
            "execution_root": execution_root,
            "debug_code_path": debug_code_path,
            "classification": classification,
            "cucumber_metrics": cucumber_metrics,
            "steps_success_count": steps_success_count,
            "scenarios_success_count": scenarios_success_count,
            "steps_total_count": steps_total_count,
            "scenarios_total_count": scenarios_total_count,
        }
    finally:
        logger.info(f"Restoring original content to {abs_target_path}")
        with open(abs_target_path, "w", encoding="utf-8") as f:
            f.write(original_content)
        
        # Limpar arquivos JSON temporários
        for json_file in json_report_files:
            try:
                if os.path.exists(json_file):
                    os.remove(json_file)
                    logger.debug(f"Cleaned up temporary JSON report: {json_file}")
            except Exception as e:
                logger.warning(f"Could not clean up {json_file}: {e}")


def process_single_entry(
    entry: Dict[str, Any],
    prompt_templates: Dict[str, str],
    timeout_ms: int = 300000,
    selected_models: Optional[List[ModelConfig]] = None,
    run_tests: bool = True,
    test_timeout_ms: int = 600000,
) -> ProcessedEntry:
    repository = entry.get("repository", "unknown")
    language = entry.get("language", "unknown")
    logging.info(f"Processing entry: {repository} (language: {language})")

    target_step_file = resolve_target_step_definition_file(entry)
    step_definitions_files = normalize_step_definition_files(
        entry.get("step_definitions_files", []),
        target_step_file,
    )

    models_to_use = selected_models if selected_models is not None else MODEL_CONFIGS

    prompt_types = ["cot", "one_shot", "zero_shot"]
    metrics_results: List[ExecutionMetrics] = []
    total_combinations = len(models_to_use) * len(prompt_types)
    current = 0

    for model_config in models_to_use:
        for prompt_type in prompt_types:
            current += 1
            logging.info(
                f"  [{current}/{total_combinations}] Model: {model_config.model_name}, "
                f"Think: {model_config.think}, Prompt: {prompt_type}"
            )

            try:
                template = prompt_templates[prompt_type]
                prompt = render_prompt(entry, template)
                logging.info(f"      Prompt size: {len(prompt)} chars")
                if len(prompt) > 14000:
                    logging.warning(
                        "      Large prompt after compaction (%s chars) - model may echo context instead of code",
                        len(prompt),
                    )

                metrics = run_chat_with_config(
                    config=model_config,
                    prompt=prompt,
                    timeout_ms=timeout_ms
                )

                metrics.prompt_type = prompt_type
                metrics.prompt = prompt

                if metrics.success and metrics.raw_response:
                    metrics.extracted_code = _extract_code_from_single_response(
                        metrics,
                        entry,
                    )
                    detected_lang = metrics.generation_diagnostics.get("detected_actual_language")
                    extension = metrics.generation_diagnostics.get("detected_extension")
                    if detected_lang and extension:
                        logging.debug(
                            f"      Detected actual language: {detected_lang} "
                            f"(will generate {extension} file)"
                        )

                if metrics.extracted_code:
                    # Validação de step count (antes de qualquer teste)
                    feature_content = entry.get("feature_content", "")
                    step_validation = validate_step_count(feature_content, metrics.extracted_code, language)
                    logging.info(f"      [Step Count] {step_validation['message']}")
                    
                    # Store validation in metrics for later analysis
                    metrics.step_count_validation = step_validation
                    
                    # Inicializar estrutura de efetividade
                    metrics.init_effectiveness()
                    logging.info(f"      [Effectiveness] Initialized")
                    
                    # Coleta de compilação (validação sintática)
                    collect_compilation_metrics(metrics, language)
                    comp_ok = metrics.effectiveness.get('compilation', False)
                    logging.info(f"      [Effectiveness] Compilation: {'✓' if comp_ok else '✗'}")
                    
                    if run_tests:
                        if not step_validation.get("valid", False):
                            logging.info("      [Tests] Running despite step-count mismatch to collect execution evidence")
                        logging.info(f"      [Tests] Starting test execution...")
                        metrics.test_execution = execute_tests_for_generated_code(
                            entry,
                            metrics.extracted_code,
                            timeout_ms=test_timeout_ms,
                        )
                        test_status = metrics.test_execution.get('status', 'unknown')
                        test_success = metrics.test_execution.get('success', False)
                        legacy_success = metrics.test_execution.get('legacy_success', False)
                        command_success = metrics.test_execution.get('command_success', test_success)
                        classification = metrics.test_execution.get('classification', {}).get('primary_category', 'unknown')
                        logging.info(
                            f"      [Tests] Completed: {test_status}, Success: {test_success}, "
                            f"Legacy success: {legacy_success}, Command success: {command_success}, "
                            f"Classification: {classification}"
                        )
                    
                    # Coleta de execução (steps/scenarios)
                    collect_execution_metrics(metrics)
                    ex = metrics.effectiveness.get('execution', {})
                    steps_ok = ex.get('steps_passed', 0)
                    steps_tot = ex.get('steps_total', 0)
                    functional_success = ex.get('functional_success', False)
                    logging.info(
                        f"      [Effectiveness] Execution: {steps_ok}/{steps_tot} steps, "
                        f"functional_success={functional_success}"
                    )
                    
                    # Coleta de reprodução (comparar com original)
                    glue_content = (
                        target_step_file.get("content", "")
                        if target_step_file else entry.get("step_definitions_content", "")
                    )
                    collect_reproduction_metrics(
                        metrics,
                        glue_content,
                        feature_content=entry.get("feature_content", ""),
                        step_definition_matches=entry.get("step_definition_matches", []),
                        step_definition_files=step_definitions_files,
                    )
                    rep = metrics.effectiveness.get('reproduction', {})
                    f1 = rep.get('avg_f1', 0)
                    logging.info(f"      [Effectiveness] Reproduction: F1={f1:.3f}")
                    
                    metrics.evaluation = evaluate_generated_output(
                        entry,
                        metrics.extracted_code,
                        metrics.test_execution,
                        step_count_validation=step_validation,
                    )

                metrics_results.append(metrics)

                if metrics.success:
                    # Get effectiveness summary
                    eff = metrics.effectiveness or {}
                    comp_ok = eff.get('compilation', False)
                    ex = eff.get('execution', {})
                    rep = eff.get('reproduction', {})
                    all_ok = (
                        comp_ok
                        and ex.get('functional_success', False)
                        and rep.get('avg_f1', 0) >= 0.5
                    )
                    generation_attempts = (metrics.generation_diagnostics or {}).get("attempts", 1)
                    
                    logging.info(
                        f"    ✓ Success - "
                        f"Tokens: {metrics.input_tokens}→{metrics.output_tokens}, "
                        f"Ratio: {metrics.output_to_input_ratio if metrics.output_to_input_ratio is not None else 'n/a'}, "
                        f"Cost: {_format_cost_for_log(metrics.cost_usd)}, "
                        f"Code: {'Yes' if metrics.extracted_code else 'No'}, "
                        f"Effectiveness: {'✓✓✓' if all_ok else '✗'}, "
                        f"Attempts: {generation_attempts}"
                    )
                else:
                    logging.info(f"    ✗ Failed: {metrics.error}")

            except Exception as e:
                error_msg = f"Error: {str(e)}\\n{traceback.format_exc()}"
                logging.error(f"    ✗ Exception: {str(e)}")

                error_metrics = ExecutionMetrics(
                    model_name=model_config.model_name,
                    prompt_type=prompt_type,
                    think_mode=model_config.think,
                    provider=model_config.provider,
                    error=error_msg,
                    success=False
                )
                metrics_results.append(error_metrics)

    successful_calls = sum(1 for m in metrics_results if m.success)
    total_tokens = sum(m.total_tokens for m in metrics_results if m.success)
    costed_metrics = [m for m in metrics_results if m.success and m.cost_usd is not None]
    total_cost_usd = sum((m.cost_usd or 0.0) for m in costed_metrics)

    logging.info(
        f"  Entry summary: {successful_calls}/{len(metrics_results)} successful, "
        f"Total tokens: {total_tokens}, "
        f"Total cost: {_format_cost_for_log(total_cost_usd) if costed_metrics else 'n/a'}"
    )

    target_step_file = resolve_target_step_definition_file(entry)
    step_definitions_files = normalize_step_definition_files(
        entry.get("step_definitions_files", []),
        target_step_file,
    )

    glue_file = (
        target_step_file.get("path") or target_step_file.get("abs_path", "")
        if target_step_file else entry.get("step_definitions_file", "")
    )
    glue_content = (
        target_step_file.get("content", "")
        if target_step_file else entry.get("step_definitions_content", "")
    )

    processed_entry = ProcessedEntry(
        repository=entry.get("repository", ""),
        language=language,
        normalized_repo_path=entry.get("repo_path", entry.get("normalized_repo_path", "")),
        feature_file=entry.get("feature_file", ""),
        glue_code_test_file=glue_file,
        feature_content=entry.get("feature_content", ""),
        glue_code_content=glue_content,
        bla_project_files=entry.get("system_code_files", []),
        step_definitions_files=step_definitions_files,
        commands=entry.get("commands", []),
        metrics_results=metrics_results,
    )

    return processed_entry


def analyze_metrics_for_entry(metrics_results: List[ExecutionMetrics]) -> Dict[str, Any]:
    if not metrics_results:
        return {}

    successful_metrics = [m for m in metrics_results if m.success]

    analysis = {
        "total_calls": len(metrics_results),
        "successful_calls": len(successful_metrics),
        "success_rate": len(successful_metrics) / len(metrics_results) if metrics_results else 0,
        "total_input_tokens": sum(m.input_tokens for m in successful_metrics),
        "total_output_tokens": sum(m.output_tokens for m in successful_metrics),
        "total_tokens": sum(m.total_tokens for m in successful_metrics),
    }

    if analysis["total_input_tokens"] > 0:
        analysis["output_to_input_ratio"] = (
            analysis["total_output_tokens"] / analysis["total_input_tokens"]
        )

    costed_metrics = [m for m in successful_metrics if m.cost_usd is not None]
    if costed_metrics:
        total_cost_usd = sum(m.cost_usd or 0.0 for m in costed_metrics)
        analysis["cost"] = {
            "costed_calls": len(costed_metrics),
            "total_cost_usd": round(total_cost_usd, 12),
            "avg_cost_usd": total_cost_usd / len(costed_metrics),
        }

    eval_ready = [
        m.evaluation.get("execution_readiness_score")
        for m in successful_metrics
        if m.evaluation and m.evaluation.get("execution_readiness_score") is not None
    ]
    if eval_ready:
        analysis["average_execution_readiness_score"] = sum(eval_ready) / len(eval_ready)
        verdict_counts = {"pass": 0, "needs_review": 0, "fail": 0}
        for m in successful_metrics:
            verdict = (m.evaluation or {}).get("verdict")
            if verdict in verdict_counts:
                verdict_counts[verdict] += 1
        analysis["evaluation_verdict_counts"] = verdict_counts

    test_runs = [m.test_execution for m in metrics_results if m.test_execution and m.test_execution.get("status") == "completed"]
    if test_runs:
        passed = sum(1 for t in test_runs if t.get("success"))
        analysis["test_execution"] = {
            "runs": len(test_runs),
            "passed": passed,
            "pass_rate": passed / len(test_runs),
        }

        cucumber_runs = [t for t in test_runs if isinstance(t.get("cucumber_metrics"), dict)]
        if cucumber_runs:
            total_steps = sum(t.get("steps_total_count", 0) for t in cucumber_runs)
            total_steps_passed = sum(t.get("steps_success_count", 0) for t in cucumber_runs)
            total_scenarios = sum(t.get("scenarios_total_count", 0) for t in cucumber_runs)
            total_scenarios_passed = sum(t.get("scenarios_success_count", 0) for t in cucumber_runs)
            analysis["automation_progress"] = {
                "runs_with_cucumber_metrics": len(cucumber_runs),
                "steps_passed_total": total_steps_passed,
                "steps_total": total_steps,
                "steps_pass_rate": (total_steps_passed / total_steps) if total_steps else 0,
                "scenarios_passed_total": total_scenarios_passed,
                "scenarios_total": total_scenarios,
                "scenarios_pass_rate": (total_scenarios_passed / total_scenarios) if total_scenarios else 0,
            }

    by_model = {}
    for metrics in metrics_results:
        model_key = f"{metrics.model_name}_think_{metrics.think_mode}"
        if model_key not in by_model:
            by_model[model_key] = {
                "success_count": 0,
                "total_count": 0,
                "avg_time": 0,
                "avg_tokens": 0,
                "avg_ttft": 0,
                "avg_input_tokens": 0,
                "avg_output_tokens": 0,
                "avg_cost_usd": 0,
                "total_cost_usd": 0,
                "costed_calls": 0,
            }

        by_model[model_key]["total_count"] += 1
        if metrics.success:
            by_model[model_key]["success_count"] += 1
            by_model[model_key]["avg_tokens"] += metrics.total_tokens
            by_model[model_key]["avg_input_tokens"] += metrics.input_tokens
            by_model[model_key]["avg_output_tokens"] += metrics.output_tokens
            if metrics.cost_usd is not None:
                by_model[model_key]["avg_cost_usd"] += metrics.cost_usd
                by_model[model_key]["total_cost_usd"] += metrics.cost_usd
                by_model[model_key]["costed_calls"] += 1

    for model_key in by_model:
        success_count = by_model[model_key]["success_count"]
        if success_count > 0:
            by_model[model_key]["avg_tokens"] /= success_count
            by_model[model_key]["avg_input_tokens"] /= success_count
            by_model[model_key]["avg_output_tokens"] /= success_count
            if by_model[model_key]["avg_input_tokens"] > 0:
                by_model[model_key]["output_to_input_ratio"] = (
                    by_model[model_key]["avg_output_tokens"] / by_model[model_key]["avg_input_tokens"]
                )
        if by_model[model_key]["costed_calls"] > 0:
            by_model[model_key]["avg_cost_usd"] /= by_model[model_key]["costed_calls"]

    analysis["by_model"] = by_model

    by_prompt = {}
    for prompt_type in ["cot", "one_shot", "zero_shot"]:
        prompt_metrics = [m for m in metrics_results if m.prompt_type == prompt_type]
        successful_prompt_metrics = [m for m in prompt_metrics if m.success]

        by_prompt[prompt_type] = {
            "success_rate": len(successful_prompt_metrics) / len(prompt_metrics) if prompt_metrics else 0,
            "avg_tokens": sum(m.total_tokens for m in successful_prompt_metrics) / len(successful_prompt_metrics) if successful_prompt_metrics else 0,
            "avg_input_tokens": sum(m.input_tokens for m in successful_prompt_metrics) / len(successful_prompt_metrics) if successful_prompt_metrics else 0,
            "avg_output_tokens": sum(m.output_tokens for m in successful_prompt_metrics) / len(successful_prompt_metrics) if successful_prompt_metrics else 0,
        }

        total_prompt_input = sum(m.input_tokens for m in successful_prompt_metrics)
        total_prompt_output = sum(m.output_tokens for m in successful_prompt_metrics)
        if total_prompt_input > 0:
            by_prompt[prompt_type]["output_to_input_ratio"] = total_prompt_output / total_prompt_input

        prompt_costed = [m.cost_usd for m in successful_prompt_metrics if m.cost_usd is not None]
        if prompt_costed:
            by_prompt[prompt_type]["avg_cost_usd"] = sum(prompt_costed) / len(prompt_costed)
            by_prompt[prompt_type]["total_cost_usd"] = sum(prompt_costed)

    analysis["by_prompt_type"] = by_prompt

    pass_metrics_by_model: Dict[str, Any] = {}
    for model_key in by_model:
        model_metrics = [
            m for m in metrics_results
            if f"{m.model_name}_think_{m.think_mode}" == model_key
        ]
        n = len(model_metrics)
        c = sum(1 for m in model_metrics if _trial_pass_for_metrics(m))
        pass_metrics_by_model[model_key] = _compute_pass_curves(n, c)

    n_all = len(metrics_results)
    c_all = sum(1 for m in metrics_results if _trial_pass_for_metrics(m))
    analysis["pass_metrics_overall"] = _compute_pass_curves(n_all, c_all)
    analysis["pass_metrics_by_model"] = pass_metrics_by_model
    
    # Agregação de pass@k por steps
    analysis["pass_metrics_by_steps"] = _compute_pass_curves_by_steps(metrics_results)

    return analysis
