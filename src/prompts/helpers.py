import logging
import json
import os
import re
from collections import Counter
from pathlib import Path

from utils.step_definition_target import (
    normalize_step_definition_files,
    resolve_target_step_definition_file,
)


METADATA_FILENAMES = {
    "package.json",
    "package-lock.json",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "Gemfile",
    "Gemfile.lock",
    "Dockerfile",
    ".nvmrc",
    ".node-version",
    ".ruby-version",
    ".java-version",
}

PROMPT_MAX_FILES = 8
PROMPT_TOTAL_CHARS_BUDGET = 18000
PROMPT_FILE_CHAR_BUDGET = 3500
PROMPT_COMPACT_MAX_FILES = 5
PROMPT_COMPACT_TOTAL_CHARS_BUDGET = 9000
PROMPT_COMPACT_FILE_CHAR_BUDGET = 2200
PROMPT_MINIMAL_MAX_FILES = 3
PROMPT_MINIMAL_TOTAL_CHARS_BUDGET = 4500
PROMPT_MINIMAL_FILE_CHAR_BUDGET = 1400
PROMPT_FINAL_CHAR_BUDGET = 14000
PROMPT_HEAD_LINES = 30
PROMPT_MATCH_WINDOW = 6
FEATURE_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "get", "given", "has", "have", "i", "if", "in", "into", "is", "it",
    "no", "not", "of", "on", "or", "should", "that", "the", "then", "to",
    "when", "with", "without", "will",
}
_STEP_LINE_PATTERN = re.compile(r'^(Given|When|Then|And|But)\s+(.+)$', flags=re.IGNORECASE)
_STEP_TEXT_NORMALIZERS = (
    (re.compile(r"<[^>]+>"), "{}"),
    (re.compile(r"\{[^}]*\}"), "{}"),
    (re.compile(r'"(?:\\.|[^"\\])*"'), "{}"),
    (re.compile(r"'(?:\\.|[^'\\])*'"), "{}"),
    (re.compile(r"\b-?\d+(?:\.\d+)?\b"), "{}"),
)


def _compact_display_path(path: str, keep_segments: int = 2) -> str:
    """Shorten displayed paths so prompt context stays useful without feeling repo-absolute."""
    if not path:
        return "unknown"

    normalized = path.replace("\\", "/").strip()
    parts = [part for part in normalized.split("/") if part]
    if not parts:
        return normalized or "unknown"
    if len(parts) <= keep_segments:
        return "/".join(parts)
    return "/".join(parts[-keep_segments:])


def _normalize_prompt_language(language: str) -> str:
    lowered = (language or "").lower()
    if not lowered:
        return ""
    if lowered in {"ts", "tsx", "typescript"}:
        return "typescript"
    if lowered in {"js", "jsx", "javascript"}:
        return "javascript"
    if lowered == "rb":
        return "ruby"
    return lowered


def _file_identity_path(file_info: dict) -> str:
    return file_info.get("path") or file_info.get("abs_path") or file_info.get("name") or ""


def _detect_file_language(path: str) -> str:
    lowered = (path or "").lower()
    if lowered.endswith(".java"):
        return "java"
    if lowered.endswith(".rb"):
        return "ruby"
    if lowered.endswith((".ts", ".tsx")):
        return "typescript"
    if lowered.endswith((".js", ".jsx", ".mjs", ".cjs")):
        return "javascript"
    return ""


def _filter_files_for_prompt_language(
    files: list[dict],
    language: str,
    keep_unknown: bool = False,
) -> list[dict]:
    prompt_language = _normalize_prompt_language(language)
    if prompt_language == "nodejs":
        allowed_languages = {"typescript", "javascript"}
    else:
        allowed_languages = {prompt_language}

    filtered: list[dict] = []
    for file_info in files:
        file_language = _detect_file_language(_file_identity_path(file_info))
        if file_language in allowed_languages or (keep_unknown and not file_language):
            filtered.append(file_info)
    return filtered


def _build_display_name_map(paths: list[str], keep_segments: int = 2) -> dict[str, str]:
    basename_counts: Counter[str] = Counter()
    basenames: dict[str, str] = {}

    for path in paths:
        normalized = (path or "").replace("\\", "/").strip()
        basename = os.path.basename(normalized) or normalized or "unknown"
        basenames[path] = basename
        if normalized:
            basename_counts[basename] += 1

    display_names: dict[str, str] = {}
    for path in paths:
        basename = basenames.get(path, "unknown")
        if basename_counts.get(basename, 0) <= 1:
            display_names[path] = basename
        else:
            display_names[path] = _compact_display_path(path, keep_segments=keep_segments)

    return display_names


def _load_project_metadata_files(entry: dict) -> list[dict]:
    """Load small project metadata files from repo_path/snapshot_path when present."""
    roots = []
    for key in ("snapshot_path", "repo_path"):
        value = entry.get(key)
        if value and os.path.isdir(value):
            roots.append(Path(value))

    seen: set[str] = set()
    files: list[dict] = []
    ignored_dirs = {".git", "node_modules", "dist", "build", "target", "vendor", ".bundle"}

    for root in roots:
        for current_root, dirnames, filenames in os.walk(root):
            current = Path(current_root)
            depth = len(current.relative_to(root).parts)
            if depth > 4:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in ignored_dirs]

            for filename in filenames:
                path = current / filename
                rel = path.relative_to(root).as_posix()
                if filename not in METADATA_FILENAMES and not filename.startswith("docker-compose"):
                    continue
                if rel in seen:
                    continue
                seen.add(rel)
                try:
                    content = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                files.append({"path": rel, "name": filename, "content": content})

    return files[:30]


def _extract_feature_keywords(feature_content: str) -> list[str]:
    counter: Counter[str] = Counter()
    for raw_line in feature_content.splitlines():
        line = raw_line.strip()
        if not re.match(r"^(Given|When|Then|And|But)\b", line):
            continue
        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_/-]*", line.lower()):
            if len(token) < 4 or token in FEATURE_STOPWORDS:
                continue
            counter[token] += 1

    ordered = [token for token, _ in counter.most_common(16)]
    return ordered


def _normalize_step_text_for_prompt(step_text: str) -> str:
    normalized = step_text.strip()
    for pattern, replacement in _STEP_TEXT_NORMALIZERS:
        normalized = pattern.sub(replacement, normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _extract_expected_step_patterns_for_prompt(feature_content: str) -> list[str]:
    patterns: list[str] = []
    seen: set[str] = set()
    previous_keyword = ""

    for raw_line in feature_content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        match = _STEP_LINE_PATTERN.match(line)
        if not match:
            continue

        keyword, step_text = match.groups()
        keyword = keyword.lower()
        if keyword in {"and", "but"}:
            keyword = previous_keyword or keyword
        else:
            previous_keyword = keyword

        normalized_text = _normalize_step_text_for_prompt(step_text)
        pattern_key = f"{keyword}::{normalized_text}"
        if pattern_key in seen:
            continue
        seen.add(pattern_key)
        patterns.append(pattern_key)

    return patterns


def _build_step_count_target_prompt(feature_content: str) -> tuple[str, str]:
    patterns = _extract_expected_step_patterns_for_prompt(feature_content)
    if not patterns:
        return "0", "- (no Given/When/Then steps found in feature)"

    lines = "\n".join(f"- {pattern}" for pattern in patterns)
    return str(len(patterns)), lines


def _build_runtime_reliability_hints(feature_content: str) -> str:
    hints = [
        "- Do not leave stubbed steps or skip markers (TODO, pass, pending, PendingException, NotImplementedError, this.skip, skip).",
        "- Keep step text and patterns aligned with the canonical steps so runtime matching stays deterministic.",
    ]

    has_docstring = '"""' in feature_content
    has_data_table = bool(re.search(r"^\s*\|.+\|\s*$", feature_content, flags=re.MULTILINE))
    has_outline = bool(
        re.search(r"^\s*Scenario Outline\s*:", feature_content, flags=re.IGNORECASE | re.MULTILINE)
        or re.search(r"<[^>]+>", feature_content)
    )

    if has_docstring:
        hints.append("- Feature includes DocString: add the doc string argument to matching step definitions and consume its content.")
    if has_data_table:
        hints.append("- Feature includes DataTable rows: add DataTable/table argument to matching step definitions and iterate rows.")
    if has_outline:
        hints.append("- Feature uses Scenario Outline placeholders: keep definitions parameterized and never hardcode example values.")

    return "\n".join(hints)


def _merge_line_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not ranges:
        return []

    merged = [ranges[0]]
    for start, end in ranges[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + 1:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _score_project_file(file_info: dict, keywords: list[str], target_step_file: str) -> float:
    path = (file_info.get("path") or "").lower()
    content = file_info.get("content") or ""
    content_lower = content.lower()
    target_tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]+", target_step_file.lower()))
    path_tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]+", path))

    score = 0.0
    score += 4.0 * len(path_tokens & target_tokens)
    score += sum(5 for keyword in keywords if keyword in path)
    score += sum(min(content_lower.count(keyword), 4) for keyword in keywords)

    if any(marker in path for marker in ("step", "support", "helper", "service", "page", "util")):
        score += 2.0

    score -= len(content) / 40000.0
    return score


def _extract_relevant_excerpt(content: str, keywords: list[str], max_chars: int) -> tuple[str, bool]:
    if len(content) <= max_chars:
        return content.rstrip(), False

    lines = content.splitlines()
    ranges: list[tuple[int, int]] = []
    if lines:
        ranges.append((0, min(len(lines), PROMPT_HEAD_LINES)))

    hit_indices: list[int] = []
    for idx, line in enumerate(lines):
        lowered = line.lower()
        if any(keyword in lowered for keyword in keywords):
            hit_indices.append(idx)

    for idx in hit_indices[:8]:
        start = max(0, idx - PROMPT_MATCH_WINDOW)
        end = min(len(lines), idx + PROMPT_MATCH_WINDOW + 1)
        ranges.append((start, end))

    merged_ranges = _merge_line_ranges(sorted(ranges))
    excerpt_parts: list[str] = []
    previous_end = 0

    for start, end in merged_ranges:
        if start > previous_end:
            excerpt_parts.append("// ... omitted ...")
        excerpt_parts.extend(lines[start:end])
        previous_end = end

    excerpt = "\n".join(excerpt_parts).rstrip()
    if len(excerpt) <= max_chars:
        return excerpt, True

    trimmed = excerpt[:max_chars].rstrip()
    return trimmed + "\n// ... truncated ...", True


def build_project_files_prompt(
    system_code_files: list[dict],
    language: str = "typescript",
    feature_content: str = "",
    target_step_file: str = "",
    max_files: int = PROMPT_MAX_FILES,
    total_chars_budget: int = PROMPT_TOTAL_CHARS_BUDGET,
    file_char_budget: int = PROMPT_FILE_CHAR_BUDGET,
) -> str:
    """Generate a relevance-ranked project context with excerpts for large files."""
    relevant_files = _filter_files_for_prompt_language(system_code_files, language)
    if not relevant_files:
        return "- No relevant project code excerpts provided."

    keywords = _extract_feature_keywords(feature_content)
    ranked_files = sorted(
        relevant_files,
        key=lambda file_info: (
            _score_project_file(file_info, keywords, target_step_file),
            -(len(file_info.get("content") or "")),
        ),
        reverse=True,
    )

    display_names = _build_display_name_map(
        [_file_identity_path(file_info) for file_info in ranked_files],
        keep_segments=2,
    )
    parts: list[str] = []
    remaining_budget = total_chars_budget
    files_added = 0

    for file_info in ranked_files:
        if files_added >= max_files or remaining_budget <= 400:
            break

        path = _file_identity_path(file_info)
        display_path = display_names.get(path, _compact_display_path(path, keep_segments=2))
        content = (file_info.get("content") or "").rstrip()
        if not content:
            continue

        per_file_budget = min(file_char_budget, remaining_budget)
        excerpt, was_excerpted = _extract_relevant_excerpt(content, keywords, per_file_budget)
        if not excerpt:
            continue

        suffix = " (excerpt)" if was_excerpted else ""
        parts.append(f"// File: {display_path}{suffix}")
        parts.append(excerpt)
        parts.append("")

        remaining_budget -= len(excerpt)
        files_added += 1

    if files_added == 0:
        return "- No relevant project code excerpts provided."

    return "\n".join(parts)


def _tool_tokens_for_language(language: str | None) -> tuple[str, ...]:
    normalized = _normalize_prompt_language(language or "")
    if normalized in {"typescript", "javascript", "nodejs"}:
        return ("cucumber-js", "cucumber", "npm", "yarn", "pnpm", "jest", "mocha")
    if normalized == "java":
        return ("cucumber", "mvn", "gradle")
    if normalized == "ruby":
        return ("cucumber", "bundle", "rake", "rspec")
    return (
        "cucumber-js",
        "cucumber",
        "mvn",
        "gradle",
        "npm",
        "yarn",
        "pnpm",
        "bundle",
        "rake",
        "rspec",
        "jest",
        "mocha",
    )


def build_commands_prompt(commands: list[str], language: str | None = None) -> str:
    """Return compact execution hints without surfacing container/orchestration noise."""
    if not commands:
        return "- Execution hints unavailable. Focus on executable glue code for the detected stack."

    detected_tools: list[str] = []
    hint_order = _tool_tokens_for_language(language)
    joined_commands = " ".join(commands).lower()
    for token in hint_order:
        if token in joined_commands:
            detected_tools.append(token)

    if not detected_tools:
        return "- Execution hints unavailable. Focus on executable glue code for the detected stack."

    summarized_tools = ", ".join(dict.fromkeys(detected_tools))
    return f"- Execution flow hints: {summarized_tools}"


def _manifest_is_relevant_for_language(manifest_name: str, language: str) -> bool:
    normalized = _normalize_prompt_language(language)
    name = Path(manifest_name.lower()).name

    if normalized in {"typescript", "javascript", "nodejs"}:
        return name in {"package.json", "package-lock.json", ".nvmrc", ".node-version"}
    if normalized == "java":
        return name in {"pom.xml", "build.gradle", "build.gradle.kts", ".java-version"}
    if normalized == "ruby":
        return name in {"gemfile", "gemfile.lock", "gems.rb"} or name.endswith(".gemspec") or name == ".ruby-version"
    return False


def _dependency_keywords_for_language(language: str) -> tuple[str, ...]:
    normalized = _normalize_prompt_language(language)
    if normalized in {"typescript", "javascript", "nodejs"}:
        return (
            "cucumber",
            "assert",
            "chai",
            "jest",
            "mocha",
            "playwright",
            "cypress",
            "supertest",
        )
    if normalized == "java":
        return (
            "cucumber",
            "junit",
            "testng",
            "assert",
            "assertj",
            "hamcrest",
            "selenium",
            "rest-assured",
        )
    if normalized == "ruby":
        return ("cucumber", "rspec", "capybara")
    return ()


def _docker_runtime_tokens_for_language(language: str) -> tuple[str, ...]:
    normalized = _normalize_prompt_language(language)
    if normalized in {"typescript", "javascript", "nodejs"}:
        return ("node",)
    if normalized == "java":
        return ("openjdk", "eclipse-temurin", "maven", "gradle")
    if normalized == "ruby":
        return ("ruby",)
    return ()


def build_project_context_prompt(
    system_code_files: list[dict],
    commands: list[str],
    language: str,
    metadata_files: list[dict] | None = None,
) -> str:
    """Return a compact stack/dependency summary from manifests and commands."""
    facts: list[str] = [f"Target language: {language}"]
    metadata_files = metadata_files or []
    allowed_tools = _tool_tokens_for_language(language)
    docker_runtime_tokens = _docker_runtime_tokens_for_language(language)

    if commands:
        joined = " ".join(commands).lower()
        tools = []
        for token in allowed_tools:
            if token in joined:
                tools.append(token)
        if tools:
            facts.append(f"Detected test/tool commands: {', '.join(dict.fromkeys(tools))}")

    dependencies: list[str] = []
    runtime_versions: list[str] = []
    manifest_paths: list[str] = []

    for file_info in system_code_files + metadata_files:
        path = file_info.get("path", "")
        name = file_info.get("name", "")
        content = file_info.get("content", "")
        manifest_name = (path or name)
        manifest_lower = manifest_name.lower()

        if manifest_lower.endswith("package.json") and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            try:
                data = json.loads(content)
            except json.JSONDecodeError:
                data = {}
            engines = data.get("engines") or {}
            if engines.get("node"):
                runtime_versions.append(f"node {engines['node']}")
            for section in ("dependencies", "devDependencies"):
                deps = data.get(section) or {}
                dependencies.extend(f"{dep}@{version}" for dep, version in deps.items())

        elif manifest_lower.endswith("package-lock.json") and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            try:
                data = json.loads(content)
            except json.JSONDecodeError:
                data = {}
            root_package = (data.get("packages") or {}).get("") or {}
            engines = root_package.get("engines") or {}
            if engines.get("node"):
                runtime_versions.append(f"node {engines['node']}")

        elif manifest_lower.endswith("pom.xml") and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            if match := re.search(r"<maven.compiler.(?:source|release)>([^<]+)</maven.compiler", content):
                runtime_versions.append(f"java {match.group(1)}")
            for dep in re.finditer(
                r"<dependency>.*?<groupId>([^<]+)</groupId>.*?<artifactId>([^<]+)</artifactId>.*?(?:<version>([^<]+)</version>)?.*?</dependency>",
                content,
                flags=re.DOTALL,
            ):
                version = dep.group(3) or "version-managed"
                dependencies.append(f"{dep.group(1)}:{dep.group(2)}:{version}")

        elif manifest_lower.endswith(("build.gradle", "build.gradle.kts")) and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            if match := re.search(r"sourceCompatibility\s*=\s*(?:JavaVersion\.VERSION_)?['\"]?([0-9_]+)", content):
                runtime_versions.append(f"java {match.group(1).replace('_', '.')}")
            if match := re.search(r"targetCompatibility\s*=\s*(?:JavaVersion\.VERSION_)?['\"]?([0-9_]+)", content):
                runtime_versions.append(f"java target {match.group(1).replace('_', '.')}")
            dependencies.extend(re.findall(r"['\"]([\w.-]+:[\w.-]+:[^'\"]+)['\"]", content))

        elif manifest_lower.endswith(("gemfile", "gems.rb", ".gemspec")) and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            if match := re.search(r"ruby\s+['\"]([^'\"]+)['\"]", content):
                runtime_versions.append(f"ruby {match.group(1)}")
            for match in re.finditer(r"^\s*gem\s+['\"]([^'\"]+)['\"](?:,\s*['\"]([^'\"]+)['\"])?", content, flags=re.MULTILINE):
                version = match.group(2)
                dependencies.append(f"{match.group(1)}@{version}" if version else match.group(1))

        elif manifest_lower.endswith("gemfile.lock") and _manifest_is_relevant_for_language(manifest_name, language):
            manifest_paths.append(path or name)
            for match in re.finditer(r"^\s{4}([A-Za-z0-9_.-]+)\s+\(([^)]+)\)", content, flags=re.MULTILINE):
                dependencies.append(f"{match.group(1)}@{match.group(2)}")
            if match := re.search(r"RUBY VERSION\s*\n\s+ruby\s+([^\s]+)", content):
                runtime_versions.append(f"ruby {match.group(1)}")

        elif Path(manifest_lower).name in {"dockerfile", ".nvmrc", ".node-version", ".ruby-version", ".java-version"}:
            if Path(manifest_lower).name != "dockerfile":
                if not _manifest_is_relevant_for_language(manifest_name, language):
                    continue
                manifest_paths.append(path or name)
            if Path(manifest_lower).name == "dockerfile":
                for image in re.findall(r"^\s*FROM\s+([^\s]+)", content, flags=re.MULTILINE | re.IGNORECASE):
                    if match := re.search(r"\b(node|ruby|openjdk|eclipse-temurin|maven|gradle):([^\s]+)", image):
                        if match.group(1) not in docker_runtime_tokens:
                            continue
                        runtime_versions.append(f"{match.group(1)} {match.group(2)}")
            else:
                version = content.strip().splitlines()[0] if content.strip() else ""
                runtime = Path(manifest_lower).name.replace(".", "").replace("-version", "")
                if version:
                    runtime_versions.append(f"{runtime} {version}")

        elif Path(manifest_lower).name.startswith("docker-compose"):
            for image in re.findall(r"image:\s*['\"]?([^'\"\s]+)", content):
                if match := re.search(r"\b(node|ruby|openjdk|eclipse-temurin|maven|gradle):([^\s]+)", image):
                    if match.group(1) not in docker_runtime_tokens:
                        continue
                    runtime_versions.append(f"{match.group(1)} {match.group(2)}")

    if manifest_paths:
        display_name_map = _build_display_name_map(manifest_paths[:5], keep_segments=2)
        display_manifests = [display_name_map[path] for path in manifest_paths[:5]]
        facts.append(f"Manifest files: {', '.join(display_manifests)}")
    if runtime_versions:
        facts.append(f"Runtime versions: {', '.join(list(dict.fromkeys(runtime_versions))[:5])}")
    if dependencies:
        important_keywords = _dependency_keywords_for_language(language)
        important = [
            dep for dep in dict.fromkeys(dependencies)
            if any(key in dep.lower() for key in important_keywords)
        ][:18]
        if important:
            facts.append(f"Allowed project/test libraries: {', '.join(important)}")
            facts.append("Do not introduce libraries that are not listed above, present in imports, standard library, or project code.")
    else:
        facts.append("Allowed project/test libraries: not detected from manifests; use only imports shown below, standard library, or project code.")

    return "\n".join(f"- {fact}" for fact in facts)


def _extract_import_lines(content: str) -> list[str]:
    lines: list[str] = []
    pending_import: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        if pending_import:
            pending_import.append(stripped)
            if stripped.endswith(";"):
                lines.append(" ".join(pending_import))
                pending_import = []
            continue

        is_import = (
            stripped.startswith("import ")
            or stripped.startswith("from ")
            or stripped.startswith("require ")
            or stripped.startswith("require(")
            or stripped.startswith("require_relative ")
            or re.match(r"^(const|let|var)\s+.*=\s+require\(", stripped)
        )
        if not is_import:
            continue

        if stripped.startswith("import ") and not stripped.endswith(";") and not stripped.startswith("import '"):
            pending_import = [stripped]
            continue

        lines.append(stripped)

    if pending_import:
        lines.append(" ".join(pending_import))
    return lines


def _extract_symbol_lines(content: str) -> list[str]:
    symbols: list[str] = []
    patterns = [
        r'^\s*class\s+([A-Za-z_]\w*)',
        r'^\s*module\s+([A-Za-z_]\w*)',
        r'^\s*interface\s+([A-Za-z_]\w*)',
        r'^\s*def\s+([A-Za-z_]\w*[!?=]?)',
        r'^\s*function\s+([A-Za-z_]\w*)',
        r'^\s*export\s+class\s+([A-Za-z_]\w*)',
        r'^\s*export\s+function\s+([A-Za-z_]\w*)',
        r'^\s*public\s+class\s+([A-Za-z_]\w*)',
    ]
    for line in content.splitlines():
        for pattern in patterns:
            match = re.search(pattern, line)
            if match:
                symbols.append(match.group(1))
                break
    return symbols


def _is_cucumber_or_test_import(import_line: str) -> bool:
    """Check if import is Cucumber keyword or testing library."""
    import_code = import_line.split(": ", 1)[-1]
    cucumber_keywords = [
        'Given', 'When', 'Then', 'And', 'But',
        'Before', 'After', 'BeforeAll', 'AfterAll', 'BeforeStep', 'AfterStep',
        'DataTable', 'setDefaultTimeout',
    ]
    test_keywords = [
        'assert', 'expect', 'should', 'chai',
        'junit', 'org.junit',
        'rspec', 'capybara', 'supertest', 'unirest', 'rest-assured', 'assertj',
    ]
    import_lower = import_code.lower()
    if "cucumber" in import_lower:
        return True
    has_cucumber_symbol = any(
        re.search(rf"\b{re.escape(kw.lower())}\b", import_lower)
        for kw in cucumber_keywords
    )
    has_test_library = any(kw.lower() in import_lower for kw in test_keywords)
    return has_cucumber_symbol or has_test_library


def _is_domain_class_import(import_line: str, top_domain_classes: set) -> bool:
    """Check if import contains any of the top domain classes."""
    if not top_domain_classes:
        return False
    import_code = import_line.split(": ", 1)[-1]
    if " from " in import_code:
        symbol_text = import_code.split(" from ", 1)[0]
    elif import_code.startswith("import "):
        symbol_text = import_code.rsplit(".", 1)[-1]
    else:
        symbol_text = import_code
    import_lower = symbol_text.lower()
    return any(cls.lower() in import_lower for cls in top_domain_classes)


def _filter_relevant_imports(import_lines: list[str], project_symbols: set[str]) -> list[str]:
    """
    Keep only Cucumber/test imports and imports of provided project symbols.
    """
    filtered = []
    for line in import_lines:
        if _is_cucumber_or_test_import(line):
            filtered.append(line)
        elif _is_domain_class_import(line, project_symbols):
            filtered.append(line)
    
    return filtered


def build_target_file_guidance_prompt(target_step_file: dict | None, language: str) -> str:
    """Surface package/class conventions from the target step file without leaking its bodies."""
    if not target_step_file:
        return ""

    content = target_step_file.get("content", "")
    target_path = target_step_file.get("path") or target_step_file.get("abs_path", "")
    target_name = target_step_file.get("name") or os.path.basename(target_path)
    hints: list[str] = []

    if target_name:
        hints.append(f"- Preserve the existing target file conventions from `{target_name}`.")
    if language == "java" and target_name.endswith(".java"):
        expected_class_name = os.path.splitext(target_name)[0]
        hints.append(
            f"- Java rule: a public class in this file must stay named {expected_class_name} so it matches {target_name}."
        )

    if content:
        hints.append("- The target step file already exists; keep its file-level conventions instead of defaulting to generic placeholders.")
        if language == "java":
            if match := re.search(r"^\s*package\s+([\w.]+);", content, flags=re.MULTILINE):
                hints.append(f"- Keep this package declaration if you generate one: package {match.group(1)};")

            if match := re.search(r"\bpublic\s+class\s+(\w+)\b", content):
                hints.append(f"- Keep this public step definition class name: {match.group(1)}")
            else:
                class_names = _extract_symbol_lines(content)
                if class_names:
                    hints.append(f"- Keep this step definition class name: {class_names[0]}")
        elif language in {"javascript", "typescript"}:
            if re.search(r"^\s*import\b", content, flags=re.MULTILINE):
                hints.append("- Keep this module style: ESM import syntax.")
            elif (
                re.search(r"^\s*(?:const|let|var)\s+.*=\s+require\(", content, flags=re.MULTILINE)
                or re.search(r"^\s*require\(", content, flags=re.MULTILINE)
            ):
                hints.append("- Keep this module style: CommonJS require syntax.")

            if re.search(r"^\s*(?:const|let|var)\s+\w+\s*=", content, flags=re.MULTILINE):
                hints.append("- Prefer top-level shared variables only when scenario state is actually needed.")
        elif language == "ruby":
            if re.search(r"^\s*require_relative\b", content, flags=re.MULTILINE):
                hints.append("- Keep this require style when adding project files: require_relative.")
            elif re.search(r"^\s*require\b", content, flags=re.MULTILINE):
                hints.append("- Keep this require style when adding project files: require.")

            if re.search(r"^\s*(?:Given|When|Then|And|But)(?:\(|\s)", content, flags=re.MULTILINE):
                hints.append("- Prefer top-level Cucumber DSL blocks instead of wrapping steps in a class or module.")

    return "\n".join(hints)


def _default_template_imports(language: str, target_content: str) -> list[str]:
    if language == "java":
        return [
            "import io.cucumber.java.en.Given;",
            "import io.cucumber.java.en.When;",
            "import io.cucumber.java.en.Then;",
        ]
    if language == "typescript":
        return ["import { Given, When, Then } from '@cucumber/cucumber';"]
    if language == "javascript":
        uses_esm = bool(re.search(r"^\s*import\b", target_content, flags=re.MULTILINE))
        if uses_esm:
            return ["import { Given, When, Then } from '@cucumber/cucumber';"]
        return ["const { Given, When, Then } = require('@cucumber/cucumber');"]
    return []


def _collect_template_imports(
    target_step_file: dict | None,
    step_definitions_files: list[dict],
    system_code_files: list[dict],
    language: str,
    max_import_lines: int = 8,
) -> list[str]:
    project_symbols: set[str] = set()
    for item in system_code_files:
        project_symbols.update(_extract_symbol_lines(item.get("content", "")))

    import_candidates: list[str] = []
    seen_paths: set[str] = set()
    candidate_files = []
    if target_step_file:
        candidate_files.append(target_step_file)
    candidate_files.extend(step_definitions_files)

    for item in candidate_files:
        item_path = item.get("path") or item.get("abs_path") or item.get("name") or ""
        if item_path in seen_paths:
            continue
        seen_paths.add(item_path)
        import_candidates.extend(_extract_import_lines(item.get("content", "")))

    filtered_imports = list(dict.fromkeys(_filter_relevant_imports(import_candidates, project_symbols)))
    if filtered_imports:
        return filtered_imports[:max_import_lines]

    return _default_template_imports(language, target_step_file.get("content", "") if target_step_file else "")


def _build_java_template_body(target_step_file: dict | None, imports: list[str]) -> str:
    content = target_step_file.get("content", "") if target_step_file else ""
    target_path = target_step_file.get("path") or target_step_file.get("abs_path", "") if target_step_file else ""
    target_name = target_step_file.get("name") or os.path.basename(target_path) if target_step_file else ""
    class_name = os.path.splitext(target_name)[0] if target_name else "SnapshotX"

    package_line = ""
    if match := re.search(r"^\s*package\s+([\w.]+);", content, flags=re.MULTILINE):
        package_line = f"package {match.group(1)};"

    lines: list[str] = []
    if package_line:
        lines.extend([package_line, ""])
    lines.extend(imports)
    if imports:
        lines.append("")
    lines.append(f"public class {class_name} {{}}")
    return "\n".join(lines)


def _build_node_template_body(language: str, target_step_file: dict | None, imports: list[str]) -> str:
    lines = list(imports)
    if lines:
        lines.append("")
    lines.append("// Add only the required step definitions below.")
    return "\n".join(lines)


def _build_ruby_template_body(target_step_file: dict | None, imports: list[str]) -> str:
    lines = ["# frozen_string_literal: true"]
    if imports:
        lines.extend(["", *imports])
    lines.extend(["", "# Add only the required Given/When/Then blocks below."])
    return "\n".join(lines)


def build_template_file_prompt(
    target_step_file: dict | None,
    step_definitions_files: list[dict],
    system_code_files: list[dict],
    language: str,
) -> str:
    """Provide a shape-only template for the target file without leaking absolute paths."""
    imports = _collect_template_imports(
        target_step_file,
        step_definitions_files,
        system_code_files,
        language,
    )

    if language == "java":
        template_body = _build_java_template_body(target_step_file, imports)
    elif language == "ruby":
        template_body = _build_ruby_template_body(target_step_file, imports)
    else:
        template_body = _build_node_template_body(language, target_step_file, imports)

    preamble = "Use this only as file shape and style. Replace placeholders/comments with the real step definitions required by the feature."

    return (
        preamble + "\n"
        f"```{language}\n{template_body}\n```"
    )


def _infer_step_file_language(step_file_path: str, default_language: str) -> str:
    lowered = (step_file_path or "").lower()
    if lowered.endswith(".java"):
        return "java"
    if lowered.endswith(".rb"):
        return "ruby"
    if lowered.endswith(".ts") or lowered.endswith(".tsx"):
        return "typescript"
    if lowered.endswith((".js", ".jsx", ".mjs", ".cjs")):
        return "javascript"
    return default_language


def _extract_step_patterns_from_step_file_content(content: str, language: str) -> set[str]:
    if not content:
        return set()

    patterns: set[str] = set()

    js_step_pattern = re.compile(
        r'(Given|When|Then)\s*'
        r'\(\s*(?:(["\'])(.*?)\2|/((?:\\/|[^/])*)/[a-z]*)',
        flags=re.IGNORECASE | re.DOTALL,
    )
    java_step_pattern = re.compile(
        r'@(Given|When|Then)\s*\(\s*(["\'])(.*?)\2\s*\)',
        flags=re.IGNORECASE | re.DOTALL,
    )
    ruby_step_pattern = re.compile(
        r'(Given|When|Then)\s*'
        r'(?:'
        r'\(\s*(?:(["\'])(.*?)\2|/((?:\\/|[^/])*)/[a-z]*)\s*\)'
        r'|'
        r'(?:(["\'])(.*?)\5|/((?:\\/|[^/])*)/[a-z]*)'
        r')\s*do\b',
        flags=re.IGNORECASE | re.DOTALL,
    )

    language_lower = language.lower()
    if language_lower == "java":
        matches = java_step_pattern.finditer(content)
        for match in matches:
            keyword = match.group(1).lower()
            step_text = match.group(3)
            patterns.add(f"{keyword}::{_normalize_step_text_for_prompt(step_text)}")
        return patterns

    if language_lower == "ruby":
        matches = ruby_step_pattern.finditer(content)
        for match in matches:
            keyword = match.group(1).lower()
            step_text = next(
                value for value in (
                    match.group(3),
                    match.group(4),
                    match.group(6),
                    match.group(7),
                )
                if value is not None
            )
            patterns.add(f"{keyword}::{_normalize_step_text_for_prompt(step_text)}")
        return patterns

    matches = js_step_pattern.finditer(content)
    for match in matches:
        keyword = match.group(1).lower()
        step_text = match.group(3) or match.group(4) or ""
        patterns.add(f"{keyword}::{_normalize_step_text_for_prompt(step_text)}")

    return patterns


def build_multi_file_guidance_prompt(
    step_definitions_files: list[dict],
    target_step_file: str,
    feature_content: str,
    language: str,
) -> str:
    if len(step_definitions_files) <= 1:
        return ""

    feature_patterns = _extract_expected_step_patterns_for_prompt(feature_content)
    if not feature_patterns:
        return ""

    target_index = 0
    for idx, step_file in enumerate(step_definitions_files):
        if step_file.get("path", "") == target_step_file:
            target_index = idx
            break

    target_patterns: set[str] = set()
    neighbor_patterns: set[str] = set()

    for idx, step_file in enumerate(step_definitions_files):
        file_path = step_file.get("path", "")
        file_language = _infer_step_file_language(file_path, language)
        patterns = _extract_step_patterns_from_step_file_content(step_file.get("content", ""), file_language)
        if idx == target_index:
            target_patterns |= patterns
        else:
            neighbor_patterns |= patterns

    matched_target = [pattern for pattern in feature_patterns if pattern in target_patterns]
    matched_neighbors = [pattern for pattern in feature_patterns if pattern in neighbor_patterns]
    unresolved = [
        pattern for pattern in feature_patterns
        if pattern not in target_patterns and pattern not in neighbor_patterns
    ]

    lines = ["### Multi-file step ownership"]
    lines.append(
        f"- This repository already has {len(step_definitions_files)} step-definition files; do not assume one file must own the entire feature."
    )
    if matched_target:
        lines.append("- Patterns that already appear to belong to the target file (preserve/update in place):")
        lines.extend(f"  - {pattern}" for pattern in matched_target[:8])
    if matched_neighbors:
        lines.append("- Patterns already covered by neighboring step files (do NOT duplicate in the target file):")
        lines.append("- Patterns listed under \"already covered\" must be omitted entirely from this file; do not output even an empty block for them.")
        lines.extend(f"  - {pattern}" for pattern in matched_neighbors[:8])
    if unresolved:
        lines.append("- Feature patterns not yet seen in provided step files (safest candidates for this target file):")
        lines.extend(f"  - {pattern}" for pattern in unresolved[:8])

    return "\n".join(lines)


def sanitize_feature_text(txt: str) -> str:
    """Sanitize feature text - preserve backticks in Gherkin docstrings."""
    # Don't replace backticks - they're valid in Gherkin docstrings
    # Only escape if truly needed for prompt injection prevention
    return txt


def _render_prompt_template(
    template_text: str,
    feature_content: str,
    project_files_json: str,
    project_context: str,
    test_execution_context: str,
    target_file_guidance: str,
    multi_file_guidance: str,
    template_file: str,
    target_step_file: str,
    expected_step_count: str,
    expected_step_patterns: str,
    runtime_hints: str,
) -> str:
    return (
        template_text
        .replace("{{feature_content}}", feature_content)
        .replace("{{project_files_json}}", project_files_json)
        .replace("{{project_context}}", project_context)
        .replace("{{existing_step_definitions}}", "")  # Removed to prevent data leakage
        .replace("{{test_execution_context}}", test_execution_context)
        .replace("{{target_file_guidance}}", target_file_guidance)
        .replace("{{multi_file_guidance}}", multi_file_guidance)
        .replace("{{template_file}}", template_file)
        .replace("{{target_step_file}}", target_step_file)
        .replace("{{expected_step_count}}", expected_step_count)
        .replace("{{expected_step_patterns}}", expected_step_patterns)
        .replace("{{runtime_hints}}", runtime_hints)
    )


def render_prompt(entry: dict, template_text: str) -> str:
    """Renderiza o template de prompt substituindo os marcadores pelos dados da entrada."""
    feature_content = sanitize_feature_text(entry.get("feature_content", ""))
    system_code_files = entry.get("system_code_files", [])
    target_step_file_info = resolve_target_step_definition_file(entry)
    step_definitions_files = normalize_step_definition_files(
        entry.get("step_definitions_files", []),
        target_step_file_info,
    )
    commands = entry.get("commands", [])

    # Detect language from step_definitions_file path
    language = str(entry.get("language") or "typescript").lower()
    if language == "nodejs":
        language = "typescript"
    target_step_file = ""
    if target_step_file_info:
        target_step_file = target_step_file_info.get("path") or target_step_file_info.get("abs_path", "")
        language = _infer_step_file_language(target_step_file, language)
    elif entry.get("step_definitions_file"):
        target_step_file = entry.get("step_definitions_file", "")
        language = _infer_step_file_language(target_step_file, language)

    filtered_system_code_files = _filter_files_for_prompt_language(system_code_files, language)
    filtered_step_definition_files = _filter_files_for_prompt_language(
        step_definitions_files,
        language,
        keep_unknown=True,
    )
    metadata_files = _load_project_metadata_files(entry)
    project_context = build_project_context_prompt(filtered_system_code_files, commands, language, metadata_files)
    test_execution_context = build_commands_prompt(commands, language)
    target_file_guidance = build_target_file_guidance_prompt(target_step_file_info, language)
    multi_file_guidance = build_multi_file_guidance_prompt(
        filtered_step_definition_files,
        target_step_file,
        feature_content,
        language,
    )
    template_file = build_template_file_prompt(
        target_step_file_info,
        filtered_step_definition_files,
        filtered_system_code_files,
        language,
    )
    expected_step_count, expected_step_patterns = _build_step_count_target_prompt(feature_content)
    runtime_hints = _build_runtime_reliability_hints(feature_content)
    render_stages = [
        ("default", PROMPT_MAX_FILES, PROMPT_TOTAL_CHARS_BUDGET, PROMPT_FILE_CHAR_BUDGET),
        ("compact", PROMPT_COMPACT_MAX_FILES, PROMPT_COMPACT_TOTAL_CHARS_BUDGET, PROMPT_COMPACT_FILE_CHAR_BUDGET),
        ("minimal", PROMPT_MINIMAL_MAX_FILES, PROMPT_MINIMAL_TOTAL_CHARS_BUDGET, PROMPT_MINIMAL_FILE_CHAR_BUDGET),
    ]

    last_prompt = ""
    for stage_name, max_files, total_budget, file_budget in render_stages:
        project_files_json = build_project_files_prompt(
            filtered_system_code_files,
            language,
            feature_content=feature_content,
            target_step_file=target_step_file,
            max_files=max_files,
            total_chars_budget=total_budget,
            file_char_budget=file_budget,
        )
        prompt = _render_prompt_template(
            template_text,
            feature_content,
            project_files_json,
            project_context,
            test_execution_context,
            target_file_guidance,
            multi_file_guidance,
            template_file,
            target_step_file,
            expected_step_count,
            expected_step_patterns,
            runtime_hints,
        )
        last_prompt = prompt

        if len(prompt) <= PROMPT_FINAL_CHAR_BUDGET:
            if stage_name != "default":
                logging.info(
                    "Prompt compacted to %s chars using %s stage for %s",
                    len(prompt),
                    stage_name,
                    target_step_file or entry.get("feature_file", "unknown_feature"),
                )
            return prompt

    logging.warning(
        "Prompt remains large after minimal compaction: %s chars for %s",
        len(last_prompt),
        target_step_file or entry.get("feature_file", "unknown_feature"),
    )
    return last_prompt


def get_entry_metadata(entry: dict) -> dict:
    target_step_file_info = resolve_target_step_definition_file(entry)
    return {
        "repository": entry.get("repository", "unknown"),
        "language": entry.get("language", "unknown"),
        "feature_file": entry.get("feature_file", "unknown"),
        "step_definitions_file": (
            target_step_file_info.get("path", "unknown")
            if target_step_file_info else entry.get("step_definitions_file", "unknown")
        ),
        "system_code_files_count": len(entry.get("system_code_files", [])),
        "feature_content_length": len(entry.get("feature_content", "")),
        "commands_count": len(entry.get("commands", [])),
    }
