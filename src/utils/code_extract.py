import re
from typing import Optional


_PLACEHOLDER_MARKERS = (
    "[add your code here]",
    "pendingexception",
    "notimplementederror",
    "return 'pending'",
    'return "pending"',
    "this.skip",
)

_PLACEHOLDER_PATTERNS = (
    re.compile(r"^\s*(?:#|//|/\*+|\*+)?\s*TODO\b(?::|\s*$)", re.IGNORECASE | re.MULTILINE),
)


def clean_code(text: Optional[str]) -> str:
    """
    Remove cercas de markdown e espaços indesejados, garantindo string não-nula.
    
    Args:
        text: Texto que pode conter cercas de markdown
        
    Returns:
        Código limpo sem cercas de markdown
    """
    if not text:
        return ""
    
    t = text.strip()
    
    # Remove cercas de markdown no início e fim
    if t.startswith("```"):
        lines = t.splitlines()
        
        # Remove primeira linha se for cerca de markdown
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        
        # Remove última linha se for cerca de markdown
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        
        t = "\n".join(lines).strip()
    
    return t


def _contains_placeholder_markers(code: str) -> bool:
    code_lower = code.lower()
    return any(marker in code_lower for marker in _PLACEHOLDER_MARKERS) or any(
        pattern.search(code) for pattern in _PLACEHOLDER_PATTERNS
    )


def _candidate_looks_incomplete(candidate: str) -> bool:
    candidate = (candidate or "").rstrip()
    if not candidate:
        return False

    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    in_string = False
    string_char = ""
    escaped = False

    for char in candidate:
        if in_string:
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char == string_char:
                in_string = False
            continue

        if char in ('"', "'", "`"):
            in_string = True
            string_char = char
            continue

        if char in pairs:
            stack.append(char)
        elif char in pairs.values():
            if stack and pairs[stack[-1]] == char:
                stack.pop()

    if in_string or stack:
        return True

    if candidate.endswith(("_", ".", ",", ":", "=", "(", "{", "[")):
        return True

    if re.search(
        r"\b(?:let|const|var|import|from|class|def|public|private|protected|package)\s+[A-Za-z_]\w*$",
        candidate,
    ):
        return True

    return False


def _ruby_step_blocks_look_balanced(code: str) -> bool:
    step_openers = len(re.findall(r'^\s*(?:Given|When|Then|Before|After)\b.*\bdo\b', code, flags=re.MULTILINE))
    ruby_block_openers = len(re.findall(r'^\s*(?:def|class|module|if|unless|case|begin)\b', code, flags=re.MULTILINE))
    end_count = len(re.findall(r'^\s*end\b', code, flags=re.MULTILINE))
    return end_count >= (step_openers + ruby_block_openers)


def _candidate_score(code: str, language: str) -> tuple[int, int]:
    code_lower = code.lower()
    step_markers = ["given(", "when(", "then(", "given ", "when ", "then ", "@given", "@when", "@then"]
    structure_markers = ["import ", "require ", "require(", "class ", "def ", "function "]
    score = sum(100 for marker in step_markers if marker in code_lower)
    score += sum(25 for marker in structure_markers if marker in code_lower)
    if language.lower() in {"ruby"} and (" do" in code or "\nend" in code):
        score += 50
    if language.lower() in {"javascript", "typescript", "nodejs"} and "=>" in code:
        score += 25
    return score, len(code)


def _best_candidate(matches: list[str], language: str) -> str:
    return max(matches, key=lambda candidate: _candidate_score(candidate, language))


def _looks_like_executable_code(candidate: str, language: str) -> bool:
    if not candidate or len(candidate.strip()) < 15:
        return False

    candidate_lower = candidate.lower()
    markers = (
        "given(", "when(", "then(", "given ", "when ", "then ",
        "@given", "@when", "@then", "import ", "require ", "require(",
        "class ", "def ", "function ",
    )
    if not any(marker in candidate_lower for marker in markers):
        return False

    if language.lower() == "ruby":
        return any(marker in candidate for marker in ("Given ", "When ", "Then ", "Given(", "When(", "Then("))

    return True


def looks_like_truncated_response(response: str, language: str = "java") -> bool:
    stripped = (response or "").strip()
    if not stripped:
        return False

    if stripped.startswith("```") and stripped.count("```") == 1:
        return True

    candidate = extract_code_from_response(response, language)
    if candidate and _candidate_looks_incomplete(candidate):
        return True

    return False


def extract_code_from_response(response: str, language: str = "java") -> Optional[str]:
    """
    Extract code block from LLM response with improved detection.
    Handles multiple formats of code blocks and edge cases.
    
    Args:
        response: Raw response from LLM
        language: Expected language (java, ruby, javascript, typescript, etc.)
        
    Returns:
        Extracted code or None if no code found
    """
    if not response or not response.strip():
        return None
    
    # Normalizar linguagem para match
    language_lower = language.lower()
    
    # Mapear variações de linguagem
    language_variants = {
        "java": ["java"],
        "ruby": ["ruby", "rb"],
        "javascript": ["javascript", "js"],
        "typescript": ["typescript", "ts"],
        "nodejs": ["javascript", "js", "typescript", "ts"],
    }
    
    # Obter variantes da linguagem
    variants = language_variants.get(language_lower, [language_lower])
    
    # 1. Tentar extrair com especificador de linguagem específico
    for variant in variants:
        # Tentar com case-insensitive
        pattern = rf'```{variant}\s*(.*?)```'
        matches = re.findall(pattern, response, re.DOTALL | re.IGNORECASE)
        if matches:
            code = _best_candidate(matches, language)
            return clean_code(code)

    # 1.5 Tentar blocos do tipo [java] ... [/java]
    for variant in variants:
        pattern = rf'\[{variant}\]\s*(.*?)\s*\[/{variant}\]'
        matches = re.findall(pattern, response, re.DOTALL | re.IGNORECASE)
        if matches:
            code = _best_candidate(matches, language)
            return clean_code(code)
    
    # 2. Tentar extrair bloco genérico com ```
    pattern = r'```\s*[a-zA-Z]*\s*(.*?)```'
    matches = re.findall(pattern, response, re.DOTALL | re.IGNORECASE)
    if matches:
        code = _best_candidate(matches, language)
        cleaned = clean_code(code)
        if cleaned and len(cleaned) > 50:  # Mínimo razoável
            return cleaned

    # 2.5 Resposta começou com fence mas não fechou; tentar aproveitar o corpo
    stripped_response = response.strip()
    if stripped_response.startswith("```") and stripped_response.count("```") == 1:
        lines = stripped_response.splitlines()
        if len(lines) > 1:
            candidate = "\n".join(lines[1:]).strip()
            if len(candidate) > 15 and _looks_like_executable_code(candidate, language):
                return clean_code(candidate)
    
    # 3. Tentar detectar código sem cercas de markdown
    # Procurar por padrões característicos de código
    code_patterns = {
        "java": [
            r'(public\s+class\s+\w+.*?(?:}\s*){2,})',
            r'(@Given|@When|@Then).*?(?=\n\n|\Z)',
        ],
        "ruby": [
            r"((?:Given|When|Then)\(['\"].*?['\"].*?end\s*)+",
            r"((?:Given|When|Then)\s+['\"/].*?end\s*)+",
            r'(class\s+\w+.*?end)',
        ],
        "javascript": [
            r"((?:const|let|var)\s+\{[^}]+\}\s*=\s*require.*?(?:\n\n|\Z))",
            r"(Given\(['\"].*?(?:}\);?\s*)+)",
        ],
        "typescript": [
            r"(import\s+\{[^}]+\}.*?(?:\n\n|\Z))",
            r"(Given\(['\"].*?(?:}\);?\s*)+)",
        ],
    }
    
    patterns = code_patterns.get(language_lower, [])
    for pattern in patterns:
        matches = re.findall(pattern, response, re.DOTALL | re.MULTILINE)
        if matches:
            # Pegar o maior bloco
            code = max(matches, key=len)
            if len(code) > 100:  # Mínimo razoável para código completo
                return clean_code(code)
    
    # 4. Último recurso: procurar por blocos de código estruturado
    # Quando encontramos um começo plausível de código, preservar o restante da resposta
    # evita perder arquivos inteiros sem fences por causa de linhas em branco intermediárias.
    lines = response.split('\n')
    code_blocks = []
    current_block = []
    in_code = False
    
    for line in lines:
        stripped = line.strip()
        
        # Indicadores de início de código
        if not in_code and stripped and (
            stripped.startswith(('class ', 'def ', 'function ', 'const ', 'let ', 'var ',
                               'public ', 'private ', 'import ', 'require(', 'Given(',
                               'When(', 'Then(', 'Given ', 'When ', 'Then ',
                               '@Given', '@When', '@Then'))
        ):
            in_code = True
            current_block = [line]
        
        # Se estamos em código, continuar acumulando
        elif in_code:
            current_block.append(line)

    # Adicionar último bloco se houver
    if current_block and len(current_block) > 5:
        code_blocks.append('\n'.join(current_block))
    
    if code_blocks:
        # Pegar o maior bloco
        code = max(code_blocks, key=len)
        if len(code) > 100:
            return clean_code(code)
    
    # 5. Se nada funcionou, retornar None
    return None


def validate_extracted_code(code: Optional[str], language: str) -> bool:
    """
    Valida se o código extraído parece válido para a linguagem.
    Args:
        code: Código extraído
        language: Linguagem esperada
    Returns:
        True se o código parece válido, False caso contrário
    """
    if not code or len(code) < 15:  # reduzir o limite para ruby/steps
        return False

    if _contains_placeholder_markers(code):
        return False

    language_lower = language.lower()
    incomplete = _candidate_looks_incomplete(code)

    # Verificações específicas por linguagem
    if language_lower == "java":
        if incomplete:
            return False
        # Java deve ter imports Cucumber e anotações
        has_cucumber = any(marker in code for marker in ['@Given', '@When', '@Then', 'io.cucumber'])
        has_class_or_method = 'public' in code or 'class' in code
        return has_cucumber and has_class_or_method

    elif language_lower == "ruby":
        # Ruby deve ter Given/When/Then e blocos do/end
        has_cucumber = any(marker in code for marker in ['Given(', 'When(', 'Then(',
                                                          'Given ', 'When ', 'Then '])
        has_do_or_end = ' do' in code or 'end' in code
        if incomplete and not _ruby_step_blocks_look_balanced(code):
            return False
        # Não exige ambos
        return has_cucumber and has_do_or_end

    elif language_lower == "javascript":
        if incomplete:
            return False
        # JavaScript deve ter require e Given/When/Then
        has_require = 'require(' in code
        has_cucumber = any(marker in code for marker in ['Given(', 'When(', 'Then('])
        return has_require and has_cucumber

    elif language_lower == "typescript":
        if incomplete:
            return False
        # TypeScript deve ter import e Given/When/Then com tipos
        has_import = 'import' in code and 'from' in code
        has_cucumber = any(marker in code for marker in ['Given(', 'When(', 'Then('])
        return has_import and has_cucumber

    elif language_lower == "nodejs":
        if incomplete:
            return False
        # Node.js pode ser JS ou TS, aceitar qualquer um
        has_import_or_require = 'import' in code or 'require(' in code
        has_cucumber = any(marker in code for marker in ['Given(', 'When(', 'Then('])
        return has_import_or_require and has_cucumber

    # Para outras linguagens, aceitar se tiver conteúdo razoável
    return not incomplete


def extract_and_validate_code(response: str, language: str) -> Optional[str]:
    """
    Extrai e valida código da resposta do LLM.
    
    Args:
        response: Resposta bruta do LLM
        language: Linguagem esperada
        
    Returns:
        Código extraído e validado, ou None se inválido
    """
    code = extract_code_from_response(response, language)
    
    if code and validate_extracted_code(code, language):
        return code
    
    return None


def get_file_extension(language: str) -> str:
    """
    Retorna a extensão de arquivo apropriada para a linguagem.
    
    Args:
        language: Nome da linguagem
        
    Returns:
        Extensão do arquivo (com ponto)
    """
    extensions = {
        "java": ".java",
        "ruby": ".rb",
        "javascript": ".js",
        "typescript": ".ts",
        "nodejs": ".js",  # Default para Node.js
        "js": ".js",
        "ts": ".ts",
    }
    
    return extensions.get(language.lower(), ".txt")


def detect_actual_language(code: str) -> str:
    """
    Detecta a linguagem real do código extraído.
    Útil para Node.js onde pode ser JS ou TS.
    
    Args:
        code: Código extraído
        
    Returns:
        Linguagem detectada ('javascript' ou 'typescript' para Node.js)
    """
    if not code:
        return "unknown"
    
    # Indicadores de TypeScript
    typescript_indicators = [
        ': string',
        ': number',
        ': boolean',
        ': void',
        'interface ',
        'type ',
        '<T>',
        'as ',
    ]
    
    # Indicadores de JavaScript
    javascript_indicators = [
        'require(',
        'module.exports',
        'exports.',
    ]
    
    # Contar indicadores
    ts_score = sum(1 for indicator in typescript_indicators if indicator in code)
    js_score = sum(1 for indicator in javascript_indicators if indicator in code)
    
    # Decidir baseado nos scores
    if ts_score > js_score:
        return 'typescript'
    elif js_score > 0:
        return 'javascript'
    
    # Se ambos são zero, verificar import vs require
    if 'import ' in code and ' from ' in code:
        return 'typescript'
    elif 'require(' in code:
        return 'javascript'
    
    return 'unknown'
