"""
Pre-execution validation to catch issues before docker-compose runs.
Detects semantic errors that syntax validators miss.
"""

import os
import re
from typing import Tuple, List, Dict

from utils.syntax_validators import validate_code_syntax


_PLACEHOLDER_PATTERNS = (
    r"\bTODO\b",
    r"\bpending\b",
    r"PendingException",
    r"NotImplementedError",
    r"\[ADD YOUR CODE HERE\]",
    r"return\s+['\"]pending['\"]",
    r"this\.skip",
)


def _append_syntax_issue(code: str, language: str, issues: List[str]) -> None:
    is_valid, error_msg = validate_code_syntax(code, language)
    if not is_valid and error_msg:
        issues.append(f"Syntax validation failed: {error_msg}")


def _append_placeholder_issues(code: str, issues: List[str]) -> None:
    for pattern in _PLACEHOLDER_PATTERNS:
        if re.search(pattern, code, flags=re.IGNORECASE):
            issues.append("Placeholder or pending implementation marker detected")
            return


def validate_typescript_preexecution(code: str, language: str = "typescript") -> Tuple[bool, List[str]]:
    """
    Pre-execution validation for TypeScript/JavaScript step definitions.
    Checks for common issues that prevent Cucumber from loading the file.
    
    Returns:
        (is_valid, list_of_issues)
    """
    issues = []
    _append_syntax_issue(code, language, issues)
    _append_placeholder_issues(code, issues)
    
    # 1. Check imports
    required_imports = {
        "Given": False,
        "When": False,
        "Then": False,
    }
    
    # Check if imports are present
    has_any_import = False
    for import_name in ["Given", "When", "Then", "import"]:
        if import_name in code:
            has_any_import = True
            for req in required_imports:
                if req in code:
                    required_imports[req] = True
    
    if not has_any_import:
        issues.append("No imports found - missing @cucumber/cucumber")
    
    missing_imports = [name for name, present in required_imports.items() if not present and name in code.split("(")]
    if missing_imports:
        issues.append(f"Missing imports: {', '.join(missing_imports)} used but not imported from @cucumber/cucumber")
    
    # 2. Check for DataTable usage
    if "DataTable" in code and "import" in code:
        import_section = code.split("\n")[0:30]  # First 30 lines usually have imports
        if not any("DataTable" in line for line in import_section):
            issues.append("DataTable is used but not imported from @cucumber/cucumber")
    
    # 3. Check for undefined types
    undefined_types = set()
    # Look for type references like: SomeType, EntityPrimitives, etc
    type_refs = re.findall(r': (\w+)[,\n]', code)
    type_refs += re.findall(r'<(\w+)>', code)  # Generic types
    
    defined_types = set()
    # Find type definitions
    for match in re.finditer(r'(type|interface)\s+(\w+)', code):
        defined_types.add(match.group(2))
    
    # Find what looks like undefined types
    for type_ref in type_refs:
        if type_ref not in defined_types and type_ref not in ["string", "number", "boolean", "any", "void"]:
            # Check if it looks like a custom type
            if type_ref[0].isupper():  # Custom types are usually capitalized
                undefined_types.add(type_ref)
    
    if undefined_types:
        issues.append(f"Types used but not defined: {', '.join(sorted(undefined_types))}")
    
    # 4. Check for variable usage without declaration
    var_usage = set(re.findall(r'\b_?\w+\s*(?:\.|\(|\s*=)', code))
    
    # Check specific common patterns
    if "_response" in code:
        # Check if _response is declared
        if not re.search(r'(let|const|var)\s+_response', code):
            issues.append("Variable '_response' is used but not declared")
    
    if "app" in code and not re.search(r'(let|const|var)\s+app', code) and "container.get" not in code:
        if r"app\." in code or "request(app" in code:
            issues.append("Variable 'app' is used but may not be declared in correct scope")
    
    # 5. Check for pattern matching (only warn if Given/When/Then are used but patterns look wrong)
    has_step_keywords = any(kw in code for kw in ['Given(', 'When(', 'Then(', 'Before(', 'After('])
    if has_step_keywords:
        step_patterns = re.findall(
            r'(Given|When|Then)\s*\(\s*(?:["\']([^"\']+)["\']|/((?:\\/|[^/])*)/[a-z]*)',
            code,
        )
        if not step_patterns:
            issues.append("Step keywords found but no valid patterns - check Given/When/Then syntax")
    
    # 6. Check for arrow function issues
    arrow_funcs = re.findall(r'=>\s*\{([^}]*)\}', code)
    for func_body in arrow_funcs:
        if "async" in func_body and "await" not in code.split(func_body)[0]:
            # Async used but may not be on function declaration
            pass
    
    # 7. Check for missing async/await pairs
    if "await " in code:
        await_count = code.count("await ")
        async_count = code.count("async ")
        if async_count == 0:
            issues.append("'await' used without 'async' function declaration")
    
    return len(issues) == 0, issues


def validate_java_preexecution(code: str, target_file_path: str = "") -> Tuple[bool, List[str]]:
    issues: List[str] = []
    _append_syntax_issue(code, "java", issues)
    _append_placeholder_issues(code, issues)

    if not re.search(r'@(Given|When|Then)\s*\(', code):
        issues.append("No Cucumber step annotations found")

    if not re.search(r'\bclass\s+\w+', code):
        issues.append("Missing Java class declaration")

    if re.search(r'@(Given|When|Then)', code) and "io.cucumber.java" not in code:
        issues.append("Step annotations are used but io.cucumber.java imports were not found")

    if "DataTable" in code and "import io.cucumber.datatable.DataTable" not in code:
        issues.append("DataTable is used but not imported")

    public_classes = re.findall(r"\bpublic\s+class\s+(\w+)\b", code)
    if len(public_classes) > 1:
        issues.append("More than one public class found; return exactly one target step-definition class")
    elif public_classes and target_file_path:
        expected_filename = f"{public_classes[0]}.java"
        actual_filename = os.path.basename(target_file_path)
        if actual_filename and actual_filename != expected_filename:
            issues.append(
                f"Java public class/file mismatch: public class {public_classes[0]} must be declared in {expected_filename}, but the target file is {actual_filename}"
            )

    return len(issues) == 0, issues


def validate_ruby_preexecution(code: str) -> Tuple[bool, List[str]]:
    issues: List[str] = []
    _append_syntax_issue(code, "ruby", issues)
    _append_placeholder_issues(code, issues)

    if not re.search(r'\b(Given|When|Then)\b', code):
        issues.append("No Ruby Cucumber step definitions found")

    if re.search(r'\b(Given|When|Then)\b', code) and " do" not in code and "\nend" not in code:
        issues.append("Ruby step definitions look incomplete: missing do/end block")

    if re.search(r'@\s*(Given|When|Then|Before|After)\s*\(', code):
        issues.append("Ruby step file appears to mix annotation-based syntax from another ecosystem")
    elif "io.cucumber.java" in code or re.search(r'\bpublic\s+class\b', code):
        issues.append("Ruby step file appears to mix Java-style Cucumber syntax from another ecosystem")

    return len(issues) == 0, issues


def validate_code_preexecution(
    code: str,
    language: str,
    target_file_path: str = "",
) -> Tuple[bool, List[str]]:
    """
    Language-agnostic pre-execution validation.
    
    Returns:
        (is_valid, list_of_issues)
    """
    if language in ["javascript", "typescript", "ts", "js"]:
        return validate_typescript_preexecution(code, language)
    if language == "java":
        return validate_java_preexecution(code, target_file_path=target_file_path)
    if language == "ruby":
        return validate_ruby_preexecution(code)
    
    issues: List[str] = []
    _append_syntax_issue(code, language, issues)
    _append_placeholder_issues(code, issues)
    return len(issues) == 0, issues
