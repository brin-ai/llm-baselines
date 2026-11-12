import ast
import json
import csv
import re
import sys

_ERROR_PREFIX = "Não foi possível extrair texto da resposta: "


def _parse_error_response(err_str):
    """Parse the raw API response dict embedded in mr.error. Returns dict or None."""
    if not err_str.startswith(_ERROR_PREFIX):
        return None
    try:
        return ast.literal_eval(err_str[len(_ERROR_PREFIX):])
    except Exception:
        return None


def extract_cost_from_error(mr):
    """Extract cost from the embedded API response when mr.cost_usd is missing."""
    err = mr.get("error", "")
    resp = _parse_error_response(err)
    if resp:
        usage = resp.get("usage") or {}
        cost = usage.get("cost")
        if not cost:
            # provider_unavailable: OpenRouter reports cost=0 but upstream charged
            cost = (usage.get("cost_details") or {}).get("upstream_inference_cost")
        return cost or None
    return None


def error_tag(mr):
    """
    Return a short chart-friendly tag describing why this row failed.
    Returns None for successful rows.
    """
    err = mr.get("error", "")
    if err:
        if err.startswith("TIMEOUT"):
            return "llm_client_timeout"
        resp = _parse_error_response(err)
        if resp:
            choices = resp.get("choices") or []
            choice = choices[0] if choices else {}
            finish = choice.get("finish_reason", "")
            inner_err = choice.get("error") or {}
            if isinstance(inner_err, dict):
                meta = inner_err.get("metadata") or {}
                err_type = meta.get("error_type", "")
                if err_type == "timeout":
                    return "llm_upstream_timeout"
                if err_type == "provider_unavailable" or inner_err.get("message", "").lower().startswith("provider"):
                    return "llm_provider_unavailable"
            if finish == "length":
                return "llm_output_truncated"
            if finish == "stop":
                return "llm_no_code_extracted"
        return "llm_error_unknown"

    te = mr.get("test_execution") or {}
    clf = te.get("classification")
    if isinstance(clf, dict):
        cat = clf.get("primary_category", "")
        signals = clf.get("signals") or []
        if cat == "model_failure":
            return "model_failure"
        if cat == "infrastructure_failure":
            return "exec_timeout" if "execution_timeout" in signals else "infrastructure_failure"
        if cat == "harness_failure":
            return "harness_artifact_conflict" if "generated_artifact_in_load_path" in signals else "harness_failure"

    # LLM call succeeded but no valid code was found in the response
    if not mr.get("extracted_code"):
        return "no_code_generated"

    return None


def extract_snapshot_name(entry):
    """Extract snapshot name from abs_path in bla_project_files or step_definitions_files."""
    for key in ("bla_project_files", "step_definitions_files"):
        files = entry.get(key) or []
        for file_entry in files:
            abs_path = file_entry.get("abs_path", "")
            if abs_path:
                match = re.search(r"/snapshots/[^/]+/([^/]+)/", abs_path)
                if match:
                    return match.group(1)
    return None




def consolidate_compilation(mr, test_executed):
    """
    Prefer effectiveness.compilation; fall back to test_execution.compilation.
    Logical inference: if execution started, compilation must have succeeded.
    Returns True/False/None.
    """
    eff = mr.get("effectiveness") or {}
    te = mr.get("test_execution") or {}

    for val in (eff.get("compilation"), te.get("compilation")):
        if val is not None and val != "":
            compiled = bool(val)
            # If a source says False but execution ran, the source is wrong
            if not compiled and test_executed:
                return True
            return compiled

    # No explicit value — infer from execution
    if test_executed:
        return True
    return None


def consolidate_execution(mr):
    """
    Consolidated execution metrics.

    NOTE on command_success vs functional_success:
      command_success = False when the process timed out, even if all tests passed.
      functional_success = True when tests actually passed (even on timeout).
      We expose both and add has_timeout so the caller can reason correctly.

    NOTE on metrics_available:
      When False, the test runner started but Cucumber did not emit step metrics.
      Steps/scenarios counts are stored as 0 in the JSON but are meaningless —
      we null them out so they are not confused with a run that had 0 steps.
      functional_success is inferred from the classification in this case.
    """
    eff_exec = ((mr.get("effectiveness") or {}).get("execution") or {})
    te = mr.get("test_execution") or {}
    clf = te.get("classification") or {}
    signals = clf.get("signals", []) if isinstance(clf, dict) else []
    exec_category = clf.get("primary_category") if isinstance(clf, dict) else None

    def pick(eff_key, te_key):
        v = eff_exec.get(eff_key)
        if v is not None and v != "":
            return v
        return te.get(te_key)

    test_executed = pick("started", "started")
    metrics_available = pick("metrics_available", "metrics_available")

    # functional_success: true when tests actually passed (works correctly on timeout)
    func_ok = pick("functional_success", "functional_success")
    # command_success: false on timeout even when tests passed — keep for transparency
    cmd_ok = pick("command_success", "command_success")

    # When the harness classified the run as success, tests must have passed.
    # metrics_available=False cases have functional_success=False even though the
    # command exited 0 and classification=success — fix the inconsistency.
    if exec_category == "success" and not func_ok:
        func_ok = True

    # When Cucumber did not emit metrics, the stored counts (all zeros) are
    # placeholder values, not real step data — emit None instead.
    if metrics_available is False:
        steps_passed = None
        steps_total = None
        scenarios_passed = None
        scenarios_total = None
    else:
        steps_passed = pick("steps_passed", "steps_success_count")
        steps_total = pick("steps_total", "steps_total_count")
        scenarios_passed = pick("scenarios_passed", "scenarios_success_count")
        scenarios_total = pick("scenarios_total", "scenarios_total_count")

    steps_failed = (
        steps_total - steps_passed
        if (steps_total is not None and steps_passed is not None)
        else None
    )
    scenarios_failed = (
        scenarios_total - scenarios_passed
        if (scenarios_total is not None and scenarios_passed is not None)
        else None
    )

    has_timeout = "execution_timeout" in signals

    return {
        "test_executed": test_executed,
        "metrics_available": metrics_available,
        "functional_success": func_ok,
        "command_success": cmd_ok,
        "has_timeout": has_timeout,
        "steps_passed": steps_passed,
        "steps_failed": steps_failed,
        "steps_total": steps_total,
        "scenarios_passed": scenarios_passed,
        "scenarios_failed": scenarios_failed,
        "scenarios_total": scenarios_total,
    }


def process_entry(entry):
    snapshot = extract_snapshot_name(entry)
    repository = entry.get("repository", "")
    language = entry.get("language", "")

    rows = []
    for mr in (entry.get("metrics_results") or []):
        # LLM call metadata
        model = mr.get("model_name", "")
        prompt_type = mr.get("prompt_type", "")
        cost_usd = mr.get("cost_usd") or extract_cost_from_error(mr)
        input_tokens = mr.get("input_tokens")
        output_tokens = mr.get("output_tokens")

        # Code was generated
        extracted_code = mr.get("extracted_code")
        code_valid = bool(extracted_code)

        # Execution first (needed for compilation inference)
        exec_m = consolidate_execution(mr)
        compiled = consolidate_compilation(mr, exec_m["test_executed"])

        # Short tag describing the failure reason (None = success)
        execution_error = error_tag(mr)

        # Classification
        te = mr.get("test_execution") or {}
        clf = te.get("classification")
        if isinstance(clf, dict):
            exec_category = clf.get("primary_category")
        else:
            exec_category = None

        # Reproduction metrics
        reproduction = ((mr.get("effectiveness") or {}).get("reproduction") or {})
        repro_precision = reproduction.get("avg_precision")
        repro_recall = reproduction.get("avg_recall")
        repro_f1 = reproduction.get("avg_f1")

        # Evaluation rubric_v3
        evaluation = mr.get("evaluation") or {}
        composite_score = evaluation.get("composite_score")
        eval_verdict = evaluation.get("verdict")

        # Individual rubric raw scores
        raw_scores = evaluation.get("raw_scores") or {}
        score_step_coverage = raw_scores.get("step_coverage")
        score_ecosystem = raw_scores.get("ecosystem_consistency")
        score_syntax = raw_scores.get("syntax_signal")
        score_cmd_alignment = raw_scores.get("command_alignment")
        score_outcome = raw_scores.get("outcome_verification")

        rows.append({
            "repository": repository,
            "snapshot": snapshot,
            "language": language,
            "model": model,
            "prompt_type": prompt_type,
            "cost_usd": cost_usd,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            # Code generation
            "code_valid": code_valid,
            # Compilation
            "compiled": compiled,
            # Execution
            "test_executed": exec_m["test_executed"],
            "metrics_available": exec_m["metrics_available"],
            "functional_success": exec_m["functional_success"],
            "command_success": exec_m["command_success"],
            "has_timeout": exec_m["has_timeout"],
            "execution_error": execution_error,
            "execution_category": exec_category,
            # Steps & scenarios
            "steps_passed": exec_m["steps_passed"],
            "steps_failed": exec_m["steps_failed"],
            "steps_total": exec_m["steps_total"],
            "scenarios_passed": exec_m["scenarios_passed"],
            "scenarios_failed": exec_m["scenarios_failed"],
            "scenarios_total": exec_m["scenarios_total"],
            # Reproduction
            "repro_precision": repro_precision,
            "repro_recall": repro_recall,
            "repro_f1": repro_f1,
            # Evaluation rubric_v3
            "eval_composite_score": composite_score,
            "eval_verdict": eval_verdict,
            "score_step_coverage": score_step_coverage,
            "score_ecosystem_consistency": score_ecosystem,
            "score_syntax_signal": score_syntax,
            "score_command_alignment": score_cmd_alignment,
            "score_outcome_verification": score_outcome,
        })

    return rows


def fmt(value):
    """
    Format a value for the CSV.
    Floats use comma as decimal separator (standard for Brazilian Excel).
    """
    if value is None:
        return ""
    if isinstance(value, float):
        # Use enough precision to preserve small costs like 0.001229
        return f"{value:.8f}".rstrip("0").rstrip(",").replace(".", ",")
    return str(value)


def main():
    input_path = "out/temperature-0.1/all.json"
    output_path = "out/temperature-0.1/llm-baselines-results-0.1.csv"

    if len(sys.argv) > 1:
        input_path = sys.argv[1]
    if len(sys.argv) > 2:
        output_path = sys.argv[2]

    print(f"Reading {input_path}...")
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    print(f"Processing {len(data)} snapshot entries...")
    all_rows = []
    missing_snapshot = 0

    for entry in data:
        rows = process_entry(entry)
        all_rows.extend(rows)
        if rows and rows[0]["snapshot"] is None:
            missing_snapshot += 1

    print(f"Total rows: {len(all_rows)}")
    if missing_snapshot:
        print(f"  WARNING: {missing_snapshot} entries had no extractable snapshot name.")

    if not all_rows:
        print("No rows to write.")
        return

    fieldnames = list(all_rows[0].keys())
    # Use semicolon as delimiter — standard for Brazilian Excel (which uses comma as decimal)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for row in all_rows:
            writer.writerow({k: fmt(v) for k, v in row.items()})

    print(f"Written to {output_path}")

    # Quick sanity report
    print()
    import collections
    cats = collections.Counter(r["execution_category"] for r in all_rows)
    print("Execution category distribution:")
    for k, v in cats.most_common():
        print(f"  {str(k):40s}  {v}")

    timeout_ok = sum(
        1 for r in all_rows
        if r["has_timeout"] and r["functional_success"]
    )
    print(f"\nTimeout-but-tests-passed rows: {timeout_ok}")

    errors = sum(1 for r in all_rows if r["execution_error"])
    print(f"Rows with execution_error: {errors}")


if __name__ == "__main__":
    main()