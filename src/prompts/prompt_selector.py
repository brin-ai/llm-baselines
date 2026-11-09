import os
from typing import Dict

from prompts.base_templates import (
    PROMPT_INPUT_PLACEHOLDER,
    build_prompt_input_section,
)
from prompts.java.java_cot_prompt import JAVA_COT_PROMPT
from prompts.java.java_one_shot_prompt import JAVA_ONE_SHOT_PROMPT
from prompts.java.java_zero_shot_prompt import JAVA_ZERO_SHOT_PROMPT

from prompts.ruby.ruby_cot_prompt import RUBY_COT_PROMPT
from prompts.ruby.ruby_one_shot_prompt import RUBY_ONE_SHOT_PROMPT
from prompts.ruby.ruby_zero_shot_prompt import RUBY_ZERO_SHOT_PROMPT

from prompts.nodejs.typescript_cot_prompt import TYPESCRIPT_COT_PROMPT
from prompts.nodejs.typescript_one_shot_prompt import TYPESCRIPT_ONE_SHOT_PROMPT
from prompts.nodejs.typescript_zero_shot_prompt import TYPESCRIPT_ZERO_SHOT_PROMPT
from prompts.nodejs.javascript_cot_prompt import JAVASCRIPT_COT_PROMPT
from prompts.nodejs.javascript_one_shot_prompt import JAVASCRIPT_ONE_SHOT_PROMPT
from prompts.nodejs.javascript_zero_shot_prompt import JAVASCRIPT_ZERO_SHOT_PROMPT
from prompts.realistic_examples import (
    JAVA_REALISTIC_EXAMPLE,
    JAVASCRIPT_REALISTIC_EXAMPLE,
    RUBY_REALISTIC_EXAMPLE,
    TYPESCRIPT_REALISTIC_EXAMPLE,
)
from utils.step_definition_target import resolve_target_step_definition_file


def detect_js_or_ts_from_entry(entry: Dict) -> str:
    target_step_file = resolve_target_step_definition_file(entry)
    if target_step_file:
        step_file = target_step_file.get("path") or target_step_file.get("abs_path", "")
        if step_file:
            _, ext = os.path.splitext(step_file)
            if ext.lower() in ['.ts', '.tsx']:
                return 'typescript'
            if ext.lower() in ['.js', '.jsx', '.mjs', '.cjs']:
                return 'javascript'

    step_files = entry.get("step_definitions_files", [])
    for step_file_obj in step_files:
        step_file = step_file_obj.get("path", "")
        if step_file:
            _, ext = os.path.splitext(step_file)
            if ext.lower() in ['.ts', '.tsx']:
                return 'typescript'
            if ext.lower() in ['.js', '.jsx', '.mjs', '.cjs']:
                return 'javascript'

    step_file = entry.get("step_definitions_file", "")
    if step_file:
        _, ext = os.path.splitext(step_file)
        if ext.lower() in ['.ts', '.tsx']:
            return 'typescript'
        if ext.lower() in ['.js', '.jsx', '.mjs', '.cjs']:
            return 'javascript'

    system_files = entry.get("system_code_files", [])
    for file_info in system_files:
        file_path = file_info.get("path", "")
        _, ext = os.path.splitext(file_path)
        if ext.lower() in ['.ts', '.tsx']:
            return 'typescript'

    return 'typescript'


def _format_dependency_policy(allowed: list[str], forbidden: list[str]) -> str:
    allowed_text = "; ".join(allowed)
    return f"- Allowed dependencies/APIs for this stack: {allowed_text}"


def _append_common_constraints(
    base_prompt: str,
    ecosystem: str,
    allowed_dependencies: list[str],
    forbidden_dependencies: list[str],
    oneshot_example: str = "",
) -> str:
    """Inject shared dependency policy and prompt input at the scaffold placeholder."""
    language = "typescript"
    if "Java + Cucumber" in ecosystem:
        language = "java"
    elif "Ruby +" in ecosystem:
        language = "ruby"
    elif "JavaScript" in ecosystem:
        language = "javascript"

    dependency_policy = _format_dependency_policy(allowed_dependencies, forbidden_dependencies)
    prompt_input_section = build_prompt_input_section(
        language,
        ecosystem,
        dependency_policy=dependency_policy,
        oneshot_example=oneshot_example,
    ).strip()
    scaffold = base_prompt.rstrip()
    if PROMPT_INPUT_PLACEHOLDER in scaffold:
        return scaffold.replace(PROMPT_INPUT_PLACEHOLDER, prompt_input_section)
    return scaffold + "\n\n" + prompt_input_section


def get_prompt_templates_for_language(language: str, entry: Dict = None) -> Dict[str, str]:
    language_lower = language.lower()

    if language_lower == "java":
        allowed = [
            "io.cucumber.java.en.* and other io.cucumber.java.* types already used in project",
            "org.junit.* or org.junit.jupiter.* assertions when present in project",
            "java.* standard library",
            "project classes from provided implementation files",
        ]
        forbidden = [
            "Node.js packages (e.g., @cucumber/cucumber, chai, jest, playwright, cypress)",
            "Ruby DSL and gems (e.g., Given do ... end, rspec, capybara)",
        ]
        return {
            "cot": _append_common_constraints(JAVA_COT_PROMPT, "Java + Cucumber Java + JUnit/assert APIs already present in project", allowed, forbidden),
            "one_shot": _append_common_constraints(JAVA_ONE_SHOT_PROMPT, "Java + Cucumber Java + JUnit/assert APIs already present in project", allowed, forbidden, JAVA_REALISTIC_EXAMPLE),
            "zero_shot": _append_common_constraints(JAVA_ZERO_SHOT_PROMPT, "Java + Cucumber Java + JUnit/assert APIs already present in project", allowed, forbidden),
        }

    if language_lower == "ruby":
        allowed = [
            "Cucumber Ruby DSL: Given/When/Then blocks",
            "Ruby standard library",
            "require/require_relative for project files",
            "assertions idiomatically used in project (e.g., raise, expect when already present)",
        ]
        forbidden = [
            "Java imports/annotations (e.g., io.cucumber.java.en.*, @Given)",
            "Node.js packages (e.g., @cucumber/cucumber, chai, jest, playwright, cypress)",
        ]
        return {
            "cot": _append_common_constraints(RUBY_COT_PROMPT, "Ruby + Cucumber Ruby DSL and project requires", allowed, forbidden),
            "one_shot": _append_common_constraints(RUBY_ONE_SHOT_PROMPT, "Ruby + Cucumber Ruby DSL and project requires", allowed, forbidden, RUBY_REALISTIC_EXAMPLE),
            "zero_shot": _append_common_constraints(RUBY_ZERO_SHOT_PROMPT, "Ruby + Cucumber Ruby DSL and project requires", allowed, forbidden),
        }

    if language_lower in ["nodejs", "typescript", "javascript", "ts", "js"]:
        detected_lang = detect_js_or_ts_from_entry(entry) if entry is not None else (
            "javascript" if language_lower in ["javascript", "js"] else "typescript"
        )

        if detected_lang == "typescript":
            allowed = [
                "@cucumber/cucumber (or existing preprocessor APIs already used in project files)",
                "Node.js built-ins (assert, path, fs, etc.)",
                "TypeScript language features and types",
                "project modules from provided implementation files",
            ]
            forbidden = [
                "Java imports/annotations (io.cucumber.java.*, @Given/@When/@Then annotations)",
                "Ruby DSL/gems (Given do ... end, rspec, capybara)",
            ]
            return {
                "cot": _append_common_constraints(TYPESCRIPT_COT_PROMPT, "Node.js + TypeScript + Cucumber and built-in assert", allowed, forbidden),
                "one_shot": _append_common_constraints(TYPESCRIPT_ONE_SHOT_PROMPT, "Node.js + TypeScript + Cucumber and built-in assert", allowed, forbidden, TYPESCRIPT_REALISTIC_EXAMPLE),
                "zero_shot": _append_common_constraints(TYPESCRIPT_ZERO_SHOT_PROMPT, "Node.js + TypeScript + Cucumber and built-in assert", allowed, forbidden),
            }
        allowed = [
            "@cucumber/cucumber (or existing preprocessor APIs already used in project files)",
            "Node.js built-ins (assert, path, fs, etc.)",
            "CommonJS or ES module syntax already used in project",
            "project modules from provided implementation files",
        ]
        forbidden = [
            "Java imports/annotations (io.cucumber.java.*, @Given/@When/@Then annotations)",
            "Ruby DSL/gems (Given do ... end, rspec, capybara)",
        ]
        return {
            "cot": _append_common_constraints(JAVASCRIPT_COT_PROMPT, "Node.js + JavaScript + Cucumber and built-in assert", allowed, forbidden),
            "one_shot": _append_common_constraints(JAVASCRIPT_ONE_SHOT_PROMPT, "Node.js + JavaScript + Cucumber and built-in assert", allowed, forbidden, JAVASCRIPT_REALISTIC_EXAMPLE),
            "zero_shot": _append_common_constraints(JAVASCRIPT_ZERO_SHOT_PROMPT, "Node.js + JavaScript + Cucumber and built-in assert", allowed, forbidden),
        }

    raise ValueError(
        f"Linguagem não suportada: {language}. "
        f"Linguagens suportadas: java, ruby, nodejs/typescript/javascript"
    )


def get_supported_languages() -> list[str]:
    return ["java", "ruby", "nodejs", "typescript", "javascript", "js", "ts"]


def get_language_display_name(language: str, entry: Dict = None) -> str:
    language_lower = language.lower()

    if language_lower in ["nodejs", "typescript", "javascript", "ts", "js"]:
        if entry is not None:
            detected = detect_js_or_ts_from_entry(entry)
            return f"nodejs ({detected})"
        return f"nodejs ({language_lower})"

    return language_lower
