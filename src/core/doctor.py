import os
from typing import Any, Dict, List

from core.dataset import load_dataset
from models.models_config import ModelConfig
from infra.ollama import list_available_models


DEFAULT_DOCTOR_DATASET_CANDIDATES = [
    "data/GivenWhenThenVerified.jsonl",
    "data/sample.jsonl",
    "data/example.json",
]


def resolve_doctor_input_file(input_file: str | None) -> str | None:
    if input_file:
        return input_file

    for candidate in DEFAULT_DOCTOR_DATASET_CANDIDATES:
        if os.path.exists(candidate):
            return candidate

    return None


def run_doctor(
    input_file: str | None,
    selected_models: List[ModelConfig],
    sample_size: int = 100,
) -> Dict[str, Any]:
    resolved_input_file = resolve_doctor_input_file(input_file)
    
    # Agrupar modelos por provider
    models_by_provider: Dict[str, List[str]] = {}
    for m in selected_models:
        provider = m.provider
        if provider not in models_by_provider:
            models_by_provider[provider] = []
        models_by_provider[provider].append(m.model_name)

    model_check: Dict[str, Any]
    try:
        all_available = set()
        all_missing = []
        provider_details = {}
        
        # Verificar cada provider
        for provider, required_models in models_by_provider.items():
            try:
                available = list_available_models(provider=provider)
                all_available.update(available)
                missing = [m for m in required_models if m not in available]
                
                provider_details[provider] = {
                    "ok": len(missing) == 0,
                    "available": sorted(available),
                    "required": required_models,
                    "missing": missing,
                }
                
                all_missing.extend(missing)
            except Exception as exc:
                provider_details[provider] = {
                    "ok": False,
                    "available": [],
                    "required": required_models,
                    "missing": required_models,
                    "error": str(exc),
                }
                all_missing.extend(required_models)
        
        model_check = {
            "ok": len(all_missing) == 0,
            "available": sorted(all_available),
            "required": [m.model_name for m in selected_models],
            "missing": all_missing,
            "by_provider": provider_details,
        }
    except Exception as exc:
        model_check = {
            "ok": False,
            "available": [],
            "required": [m.model_name for m in selected_models],
            "missing": [m.model_name for m in selected_models],
            "error": str(exc),
        }

    path_check: Dict[str, Any] = {
        "ok": True,
        "checked": 0,
        "missing": [],
    }

    if resolved_input_file:
        dataset = load_dataset(resolved_input_file)
        sampled = dataset[:sample_size] if sample_size > 0 else dataset
        missing_paths = []
        for idx, entry in enumerate(sampled):
            repo_path = entry.get("repo_path") or entry.get("normalized_repo_path")
            if not repo_path or not os.path.isdir(repo_path):
                missing_paths.append({
                    "index": idx,
                    "repository": entry.get("repository", "unknown"),
                    "repo_path": repo_path,
                })
        path_check = {
            "ok": len(missing_paths) == 0,
            "checked": len(sampled),
            "missing": missing_paths,
        }

    return {
        "ok": model_check.get("ok", False) and path_check.get("ok", False),
        "models": model_check,
        "paths": path_check,
        "dataset_used": resolved_input_file,
    }
