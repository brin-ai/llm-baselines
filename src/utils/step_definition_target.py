import os
from typing import Any, Dict, List, Optional


def _normalize_step_file_descriptor(step_file: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(step_file)
    path = str(normalized.get("path") or "")
    abs_path = str(normalized.get("abs_path") or "")
    name = normalized.get("name") or os.path.basename(abs_path or path) or "step_definition"

    normalized["name"] = name
    normalized["path"] = path
    normalized["content"] = normalized.get("content") or ""
    if abs_path:
        normalized["abs_path"] = abs_path

    return normalized


def _step_file_matches(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    left_abs_path = left.get("abs_path") or ""
    right_abs_path = right.get("abs_path") or ""
    if left_abs_path and right_abs_path and left_abs_path == right_abs_path:
        return True

    left_path = left.get("path") or ""
    right_path = right.get("path") or ""
    if left_path and right_path and left_path == right_path:
        return True

    left_name = left.get("name") or ""
    right_name = right.get("name") or ""
    return bool(left_name and right_name and left_name == right_name and not left_path and not right_path)


def normalize_step_definition_files(
    step_files: Optional[List[Dict[str, Any]]],
    target_step_file: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    normalized_files = [
        _normalize_step_file_descriptor(step_file)
        for step_file in (step_files or [])
        if isinstance(step_file, dict)
    ]

    if not target_step_file:
        return normalized_files

    normalized_target = _normalize_step_file_descriptor(target_step_file)

    for index, step_file in enumerate(normalized_files):
        if _step_file_matches(step_file, normalized_target):
            normalized_files[index] = {**step_file, **normalized_target}
            return normalized_files

    return [normalized_target, *normalized_files]


def resolve_target_step_definition_file(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    explicit_target = entry.get("target_step_definition_file")
    if isinstance(explicit_target, dict):
        return _normalize_step_file_descriptor(explicit_target)

    snapshot_target = entry.get("snapshot_step_definition_file")
    if isinstance(snapshot_target, dict):
        return _normalize_step_file_descriptor(snapshot_target)

    step_files = entry.get("step_definitions_files") or []
    for step_file in step_files:
        if isinstance(step_file, dict):
            return _normalize_step_file_descriptor(step_file)

    legacy_path = entry.get("step_definitions_file") or ""
    legacy_content = entry.get("step_definitions_content") or ""
    if not legacy_path and not legacy_content:
        return None

    return _normalize_step_file_descriptor({
        "name": os.path.basename(legacy_path) if legacy_path else "step_definition",
        "path": legacy_path,
        "content": legacy_content,
    })
