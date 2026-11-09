"""
Prompt scaffolds for generating Cucumber step definitions.

The prompt shape is intentionally explicit:
- Task framing
- Rules
- CoT steps (cot only)
- Project context
- Task context
- Optional one-shot example
- Target file template
- Output contract
"""

PROMPT_INPUT_PLACEHOLDER = "{{prompt_input_section}}"

LANGUAGE_RULES = {
    "typescript": {
        "ecosystem": "Node.js + TypeScript",
        "imports": "Use @cucumber/cucumber, Node built-ins, and project modules already hinted by the context.",
        "state": "Share scenario state with module-level variables or World context used by the project.",
        "assertions": "Use the assertion library found in the project; otherwise use node:assert/assert.",
        "extra_rules": [
            "Keep the module syntax from the target file hints when they are provided (ESM import/export vs CommonJS require/module.exports).",
            "Keep step definitions thin: store shared scenario state only when needed and delegate work to provided app, service, or helper objects.",
            "Do not add hooks, helper functions, or async wrappers unless the feature or provided context actually requires them.",
            "Treat Background steps as normal step definitions; use Before/After hooks only for technical setup or cleanup that is not expressed as feature steps.",
        ],
    },
    "javascript": {
        "ecosystem": "Node.js + JavaScript",
        "imports": "Follow the module style from the project (CommonJS or ESM), using @cucumber/cucumber when available.",
        "state": "Share scenario state with module-level variables or World context used by the project.",
        "assertions": "Use the assertion library found in the project; otherwise use assert.",
        "extra_rules": [
            "Keep the module syntax from the target file hints when they are provided (ESM import/export vs CommonJS require/module.exports).",
            "Keep step definitions thin: store shared scenario state only when needed and delegate work to provided app, service, or helper objects.",
            "Do not add hooks, helper functions, or async wrappers unless the feature or provided context actually requires them.",
            "Treat Background steps as normal step definitions; use Before/After hooks only for technical setup or cleanup that is not expressed as feature steps.",
        ],
    },
    "java": {
        "ecosystem": "Java + Cucumber Java",
        "imports": "Use io.cucumber.java.* plus JUnit/TestNG/assert APIs already present in the project.",
        "state": "Share scenario state with fields in the StepDefinitions class.",
        "assertions": "Use the assertion library found in the project; otherwise use JUnit assertions.",
        "extra_rules": [
            "Keep the package declaration and step definitions class name is the same one provided in the input prompt.",
            "Since the target file is a .java file, keep the public class name aligned with that filename.",
            "Keep step definitions thin: store shared state in fields and delegate work to provided business-layer or service methods when they already exist.",
            "Do not add hooks, constructors, or support methods unless the feature or provided context actually requires them.",
            "Treat Background steps as normal step definitions; use hooks only for technical setup or cleanup that is not expressed as feature steps.",
        ],
    },
    "ruby": {
        "ecosystem": "Ruby + Cucumber",
        "imports": "Use require/require_relative and the Cucumber Ruby DSL already present in the project.",
        "state": "Share scenario state with instance variables initialized in hooks or Given steps.",
        "assertions": "Use the assertion style found in the project; otherwise raise clear failures.",
        "extra_rules": [
            "Start every generated .rb file with # frozen_string_literal: true as the first line.",
            "Keep every generated Ruby comment line at 80 characters or fewer; wrap or shorten comments when needed.",
            "Prefer top-level Given/When/Then blocks and the require style shown by the target file hints.",
            "Prefer single-quoted Ruby strings whenever interpolation or escape sequences are not needed; write step expressions like Given('...'), not Given(\"...\").",
            "Keep step definitions thin: use instance variables only for shared scenario state and delegate work to provided service, page, or helper objects.",
            "Do not add Before/After hooks, helper methods, or framework requires unless the feature or provided context actually requires them.",
            "Treat Background steps as normal step definitions; use Before/After hooks only for technical setup or cleanup that is not expressed as feature steps.",
        ],
    },
}

LANGUAGE_COT_TEMPLATES = {
    "javascript": """
CoT: steps

STEP-BY-STEP REASONING

1. INVENTORY ALL STEPS
   List every unique step found in the feature file, grouped by keyword.
   - Given: [...]
   - When: [...]
   - Then: [...]
   - And/But: resolve each to its effective keyword based on context.
   Flag any duplicate steps that can share a single definition.

2. EXTRACT PARAMETERS
   For each step, identify inline parameters:
   - Quoted strings      -> string args
   - Numbers             -> int or float args
   - Data tables         -> DataTable object
   - Doc strings         -> multiline string
   - Outline placeholders <...> -> regex capture groups
   List each step alongside its expected parameter signature.

3. MAP TO EXPRESSIONS
   For each step, determine the matching annotation expression:
   - Decide between Cucumber Expression and raw regex.
   - Cucumber Expressions: use the most specific typed parameter — {string}, {int}, {float}, {word}.
   - Raw regex: prefer named groups (?<name>...) over positional groups.
   - Verify the pattern is neither too strict nor too greedy.

4. IDENTIFY SHARED STATE
   Determine what state must flow between steps:
   - List which Given steps produce values consumed by When or Then steps.
   - Decide what properties the World object must carry.
   - Identify which steps require async/await due to I/O or browser interaction.
   - List any Before/After hooks needed and their responsibility.

5. PLAN THE IMPLEMENTATION BODY
   For each step definition, describe privately what the body must do:
   - What it reads from the World.
   - What action or assertion it performs.
   - What it writes back to the World.
   - Any error or edge case it must handle.
   If the provided context does not supply enough information to implement a step fully,
   use the best available approximation with the given APIs — never leave the body empty
   or add a placeholder comment.

6. FLAG RISKS AND EDGE CASES
   - Steps with optional words or phrases: note alternation strategy.
   - Steps that appear in multiple scenarios with different parameter types.
   - Steps requiring external resources (DB, API, browser): note async strategy.
   - Missing steps: any step in the feature file with no planned definition.

7. FINAL SELF-CHECK
   Before answering, verify privately:
   - Every canonical feature step has exactly one matching definition.
   - Parameter types and shared state are consistent.
   - No duplicate, pending, or incomplete definitions remain.
   - No step body contains a comment placeholder, empty block, or pending marker.

   Think privately using this checklist. Do not print the reasoning.
""",

    "typescript": """
CoT: steps

STEP-BY-STEP REASONING

1. INVENTORY ALL STEPS
   List every unique step found in the feature file, grouped by keyword.
   - Given: [...]
   - When: [...]
   - Then: [...]
   - And/But: resolve each to its effective keyword based on context.
   Flag any duplicate steps that can share a single definition.

2. EXTRACT PARAMETERS
   For each step, identify inline parameters:
   - Quoted strings      -> string
   - Numbers             -> number (int or float)
   - Data tables         -> DataTable
   - Doc strings         -> string (multiline)
   - Outline placeholders <...> -> typed capture groups
   List each step alongside its expected TypeScript parameter signature.

3. MAP TO EXPRESSIONS
   For each step, determine the matching annotation expression:
   - Decide between Cucumber Expression and raw regex.
   - Cucumber Expressions: use the most specific typed parameter — {string}, {int}, {float}, {word}.
   - Raw regex: prefer named groups (?<name>...).
   - Identify any step requiring a custom ParameterType for domain-specific values.
   - Verify type compatibility between Cucumber parameter types and TypeScript types.

4. IDENTIFY SHARED STATE
   Determine what state must flow between steps:
   - List which Given steps produce values consumed by When or Then steps.
   - Define the shape of the typed World interface: list every property with its TypeScript type.
   - Identify steps that must be async due to I/O or browser interaction.
   - List Before/After hooks needed, their TypeScript hook parameter type, and their responsibility.
   - Note any step that needs `this: AppWorld` typed explicitly to avoid implicit any.

5. PLAN THE IMPLEMENTATION BODY
   For each step definition, describe privately what the body must do:
   - What it reads from the typed World.
   - What action or assertion it performs.
   - What it writes back to the World.
   - Which TypeScript type guards or casts are needed.
   - Any error or edge case it must handle.
   If the provided context does not supply enough information to implement a step fully,
   use the best available approximation with the given APIs — never leave the body empty
   or add a placeholder comment.

6. FLAG RISKS AND EDGE CASES
   - Steps with optional words: note alternation strategy.
   - Steps appearing in multiple scenarios with conflicting TypeScript types.
   - Steps requiring external async resources: note async/await strategy.
   - Potential type mismatches between Cucumber parameter inference and declared types.
   - Missing steps: any step in the feature with no planned definition.
   - Candidates for defineParameterType to keep step text readable.

7. FINAL SELF-CHECK
   Before answering, verify privately:
   - Every canonical feature step has exactly one matching definition.
   - Parameter types and shared state are consistent.
   - No duplicate, pending, or incomplete definitions remain.
   - No step body contains a comment placeholder, empty block, or pending marker.

   Think privately using this checklist. Do not print the reasoning.
""",

    "ruby": """
CoT: steps

STEP-BY-STEP REASONING

1. INVENTORY ALL STEPS
   List every unique step found in the feature file, grouped by keyword.
   - Given: [...]
   - When: [...]
   - Then: [...]
   - And/But: resolve each to its effective keyword based on context.
   Flag any duplicate steps that can share a single definition.

2. EXTRACT PARAMETERS
   For each step, identify inline parameters:
   - Quoted strings      -> captured groups, yielded as String
   - Numbers             -> captured groups, converted with .to_i or .to_f
   - Data tables         -> DataTable argument
   - Doc strings         -> multiline string argument
   - Outline placeholders <...> -> regex capture groups
   List each step alongside its expected block parameter names and Ruby types.

3. MAP TO EXPRESSIONS
   For each step, determine the matching expression:
   - Decide between Cucumber Expression and raw regex.
   - Cucumber Expressions: use {string}, {int}, {float}, {word}.
   - Raw regex: use /^...$/ anchoring and named groups (?<name>...).
   - Identify any step needing a custom ParameterType for domain-specific values.
   - Note where .to_i / .to_f conversion must happen inside the block.

4. IDENTIFY SHARED STATE
   Determine what state must flow between steps:
   - List which Given steps produce instance variables consumed by When or Then steps.
   - Define the World module: list every instance variable and its purpose.
   - Identify Before/After/Around hooks needed and their scope.
   - Note any hook that should be tag-scoped (Before('@tag')) and why.

5. PLAN THE IMPLEMENTATION BODY
   For each step definition, describe privately what the body must do:
   - Which instance variables it reads from the World.
   - What action or assertion it performs.
   - Which instance variables it sets on the World.
   - Any Ruby-specific conversion or coercion needed.
   - Any error or edge case it must handle.
   If the provided context does not supply enough information to implement a step fully,
   use the best available approximation with the given APIs — never leave the body empty
   or add a placeholder comment.

6. FLAG RISKS AND EDGE CASES
   - Steps with optional words: note regex alternation strategy (?:word)?.
   - Steps reused across multiple feature files with different contexts.
   - Steps requiring Capybara, Net::HTTP, or DB access: note setup strategy.
   - ParameterType candidates to keep step text readable.
   - Missing steps: any step in the feature with no planned definition.

7. FINAL SELF-CHECK
   Before answering, verify privately:
   - Every canonical feature step has exactly one matching definition.
   - Parameter types and shared state are consistent.
   - No duplicate, pending, or incomplete definitions remain.
   - No step body contains a comment placeholder, empty block, or pending marker.

   Think privately using this checklist. Do not print the reasoning.
""",

    "java": """
CoT: steps

STEP-BY-STEP REASONING

1. INVENTORY ALL STEPS
   List every unique step found in the feature file, grouped by keyword.
   - Given: [...]
   - When: [...]
   - Then: [...]
   - And/But: resolve each to its effective keyword based on context.
   Flag any duplicate steps that can share a single definition.

2. EXTRACT PARAMETERS
   For each step, identify inline parameters:
   - Quoted strings      -> String
   - Numbers             -> int, long, or double
   - Data tables         -> io.cucumber.datatable.DataTable
   - Doc strings         -> String (multiline)
   - Outline placeholders <...> -> typed capture groups
   List each step alongside its expected Java method signature.

3. MAP TO EXPRESSIONS
   For each step, determine the matching annotation expression:
   - Decide between Cucumber Expression and raw regex.
   - Cucumber Expressions: use {string}, {int}, {double}, {word}, {bigdecimal}.
   - Raw regex: prefer named groups (?<name>...) in the annotation value.
   - Identify any step requiring a custom @ParameterType for domain-specific types.
   - Note the DataTable conversion strategy: asLists(), asMaps(), or convert() to a POJO.

4. IDENTIFY SHARED STATE
   Determine what state must flow between steps:
   - List which Given steps produce values consumed by When or Then steps.
   - Define the ScenarioContext class: list every field with its Java type.
   - Choose the dependency injection mechanism: PicoContainer or Spring.
   - List @Before / @After / @BeforeStep / @AfterStep hooks needed, their order value,
     and their responsibility.
   - Note any hook that should be tag-scoped and why.

5. PLAN THE IMPLEMENTATION BODY
   For each step definition, describe privately what the body must do:
   - Which fields it reads from ScenarioContext.
   - What action or assertion it performs.
   - Which fields it writes back to ScenarioContext.
   - Which Java type casts or conversions are needed.
   - Any checked exception strategy (throw, wrap, or catch).
   - Any error or edge case it must handle.
   If the provided context does not supply enough information to implement a step fully,
   use the best available approximation with the given APIs — never leave the body empty
   or add a placeholder comment.

6. FLAG RISKS AND EDGE CASES
   - Steps with optional words: note regex alternation in annotation.
   - Steps reused across multiple feature files with different parameter types.
   - Steps requiring Spring context, REST-assured, or Selenium: note setup strategy.
   - @ParameterType candidates for enums or value objects.
   - @Before(order=...) sequencing where multiple hooks exist.
   - DataTable conversion edge cases (empty tables, missing columns).
   - Missing steps: any step in the feature with no planned definition.

7. FINAL SELF-CHECK
   Before answering, verify privately:
   - Every canonical feature step has exactly one matching definition.
   - Parameter types and shared state are consistent.
   - No duplicate, pending, or incomplete definitions remain.
   - No step body contains a comment placeholder, empty block, or pending marker.

   Think privately using this checklist. Do not print the reasoning.
""",
}


def _rules_for(language: str) -> dict:
    return LANGUAGE_RULES.get(language.lower(), LANGUAGE_RULES["typescript"])


def _pending_examples_for(language: str) -> str:
    normalized = language.lower()
    if normalized == "java":
        return "// TODO, throw new io.cucumber.java.PendingException(), throw new PendingException()"
    if normalized == "ruby":
        return "# Implementation would go here, pending, raise Cucumber::Pending.new"
    if normalized == "javascript":
        return "// TODO, throw new Error('pending'), empty step bodies"
    if normalized == "typescript":
        return "// TODO, throw new Error('pending'), empty step bodies"
    return "TODO, pending markers, empty step bodies"


def _build_persona_task(language_display: str) -> str:
    return f"""You are an expert software developer specializing in BDD (Behavior-Driven Development) using Cucumber.
You will be given a Gherkin feature file and must generate the corresponding step definitions file in {language_display}.
"""


def _build_rules_section(ecosystem: str, language: str) -> str:
    rules = _rules_for(language)
    extra_rules = rules.get("extra_rules", [])
    pending_examples = _pending_examples_for(language)
    base_rules = [
        f"- Stay in {ecosystem or rules['ecosystem']}. Do not mix Java, Node.js, and Ruby APIs.",
        f"- Use only project APIs, imports, and libraries shown in the prompt or the standard library for this stack. Imports: {rules['imports']}",
        f"- Preserve the target file's conventions for state and assertions. State: {rules['state']} Assertions: {rules['assertions']}",
        "- Implement exactly one step definition per canonical step pattern. Reuse parameterized definitions for duplicates, Scenario Outline rows, and equivalent And/But lines.",
        "- Prefer Cucumber Expressions when the stack supports them. Match feature parameters correctly: {string}, {int}, {float}, DataTable/table, doc string, and placeholders.",
        "- Reuse provided project methods exactly as declared. If an API is not present in the prompt, do not invent it.",
        "- Keep the target file minimal. Do not add hooks, helpers, support classes, or extra files unless the feature or target-file conventions explicitly require them.",
        "- Return executable code only. Do not output explanations, TODO/pass/pending markers, or duplicate steps.",
        f"- Never output placeholder for step definition. Every step definition must contain a real implementation using only the APIs and context provided.",
    ]
    rule_lines = base_rules + [f"- {rule}" for rule in extra_rules]
    return "Rules:\n" + "\n".join(rule_lines)


def _build_cot_section(mode: str, language: str) -> str:
    if mode == "detailed":
        normalized_language = language.lower()
        return LANGUAGE_COT_TEMPLATES.get(
            normalized_language,
            LANGUAGE_COT_TEMPLATES["typescript"],
        )

    return ""


def _build_output_section(language: str) -> str:
    lang = language.lower()
    stack_hint = "Keep every import used and every block closed."
    if lang == "java":
        stack_hint = "Return one complete step-definition class with matching class/file naming, used imports only, and all braces closed."
    elif lang == "ruby":
        stack_hint = "Return one complete Ruby step-definition file with # frozen_string_literal: true, matching end keywords, and used requires only. Start the file with # frozen_string_literal: true."
    elif lang in {"typescript", "javascript", "nodejs", "js", "ts"}:
        stack_hint = "Return one complete step-definition module with used imports only and no unfinished declarations or unclosed blocks."

    return f"""Output:
- Return exactly one fenced code block: ```{language}\\n...\\n```
- Include only the target step-definition file.
- Every step body must be fully implemented. A step with an empty body, a comment placeholder, or a pending marker is a hard failure.
- {stack_hint}
"""


def _compose_prompt(
    language: str,
    language_display: str,
    cot_mode: str,
) -> str:
    ecosystem = _rules_for(language)["ecosystem"]
    sections = [
        _build_persona_task(language_display).rstrip(),
        _build_rules_section(ecosystem, language).rstrip(),
    ]
    cot_section = _build_cot_section(cot_mode, language).rstrip()
    if cot_section:
        sections.append(cot_section)
    sections.append(PROMPT_INPUT_PLACEHOLDER)
    sections.append(_build_output_section(language).rstrip())
    return "\n\n".join(section for section in sections if section) + "\n"


def build_common_constraints(ecosystem: str, language: str) -> str:
    """Backward-compatible compact constraints used by existing prompt modules."""
    rules = _rules_for(language)
    extra_rules = rules.get("extra_rules", [])
    pending_examples = _pending_examples_for(language)
    extra_rules_text = "\n".join(f"- {rule}" for rule in extra_rules)
    if extra_rules_text:
        extra_rules_text = "\n" + extra_rules_text
    return f"""# Rules:
- Stay in {ecosystem or rules["ecosystem"]}. Do not mix Java, Node.js, and Ruby APIs.
- Use only project APIs, imports, and libraries shown in the prompt or standard library for this stack. Imports: {rules["imports"]}
- Preserve the target file's conventions for shared state and assertions. State: {rules["state"]} Assertions: {rules["assertions"]}
- Coverage gate: implement exactly one step definition per canonical feature-step pattern. Reuse one parameterized definition across duplicate steps, Scenario Outline rows, and equivalent And/But lines.
- Matching gate: avoid catch-all patterns that merge unrelated steps. Match feature parameters correctly: {{int}}, {{float}}, {{string}}, DataTable/table, doc string.
- Implementation gate: reuse provided project methods exactly as declared. If an API is not in the context, do not invent it. Keep Given/When focused on setup/actions and Then focused on assertions.
- Runtime gate: do not return TODO/pass/pending/NotImplemented placeholders, and keep step matching deterministic.
- Anti-placeholder gate: never output placeholder bodies. Examples for this stack: {pending_examples}. Every step definition must contain a real implementation using only the APIs and context provided.
- File gate: return the smallest complete target file that satisfies the feature, keep imports minimal, and do not duplicate canonical patterns already owned by sibling step files.
- Output gate: return exactly one complete step-definition file inside exactly one fenced code block: ```{language}\\n...\\n``` and nothing else.
- Final self-check: verify exact step count, duplicated definitions, imports, placeholders, block closure, and that the last non-empty line is complete code.{extra_rules_text}
"""


def build_zero_shot_structure(language: str, language_display: str) -> str:
    return _compose_prompt(language, language_display, cot_mode="")


def build_cot_structure(language: str, language_display: str) -> str:
    return _compose_prompt(language, language_display, cot_mode="detailed")


def build_one_shot_intro(language: str, language_display: str) -> str:
    return _compose_prompt(language, language_display, cot_mode="")


def build_prompt_input_section(
    language: str,
    ecosystem: str = "",
    dependency_policy: str = "",
    oneshot_example: str = "",
) -> str:
    dependency_section = dependency_policy.strip()
    if dependency_section:
        dependency_section = dependency_section + "\n"

    oneshot_section = ""
    if oneshot_example.strip():
        oneshot_section = f"""
Example:
Use this example only to copy the mapping style and output shape. Do not copy literal business logic, names, or values into the real answer.

{oneshot_example.strip()}
"""

    return f"""
Project context:
- Stack: {ecosystem or _rules_for(language)["ecosystem"]}
- Runtime, dependency, and execution hints:
{{{{project_context}}}}
{{{{test_execution_context}}}}
{dependency_section}{{{{target_file_guidance}}}}
{{{{multi_file_guidance}}}}

Feature:
```gherkin
{{{{feature_content}}}}
```

Relevant project code excerpts:
{{{{project_files_json}}}}
{oneshot_section}

Template file:
{{{{template_file}}}}
"""
