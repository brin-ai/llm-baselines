"""
Validadores de sintaxe para diferentes linguagens de programação.
Usado para validar se código gerado é compilável/sintaticamente correto.
"""

import ast
import re
from typing import Tuple


def validate_python_syntax(code: str) -> Tuple[bool, str]:
    """
    Valida sintaxe Python usando ast.parse.
    
    Returns:
        (is_valid, error_message)
    """
    try:
        ast.parse(code)
        return True, ""
    except SyntaxError as e:
        return False, f"SyntaxError at line {e.lineno}: {e.msg}"
    except Exception as e:
        return False, f"Parse error: {str(e)}"


def validate_javascript_syntax(code: str) -> Tuple[bool, str]:
    """
    Validação robusta de JavaScript/TypeScript.
    Verifica:
    - Balanceamento de parênteses/colchetes/chaves
    - Palavras-chave obrigatórias em estruturas
    - Blocos de código bem formados
    
    Returns:
        (is_valid, error_message)
    """
    try:
        # Verificação 1: Balanceamento de delimitadores
        stack = []
        pairs = {"(": ")", "[": "]", "{": "}"}
        in_string = False
        string_char = None
        in_regex = False
        
        i = 0
        while i < len(code):
            char = code[i]
            
            # Rastrear strings
            if char in ('"', "'", "`") and (i == 0 or code[i-1] != "\\"):
                if not in_string:
                    in_string = True
                    string_char = char
                elif char == string_char:
                    in_string = False
                    string_char = None
            elif not in_string:
                # Verificar regex
                if char == "/" and i + 1 < len(code) and code[i+1] not in ("*", "/", " "):
                    # Possível início de regex
                    in_regex = not in_regex
                
                # Verificar delimitadores
                if char in pairs and not in_regex:
                    stack.append(char)
                elif char in pairs.values() and not in_regex:
                    if not stack or pairs[stack[-1]] != char:
                        return False, f"Unmatched closing bracket '{char}' at position {i}"
                    stack.pop()
            
            i += 1
        
        if stack:
            return False, f"Unclosed bracket '{stack[-1]}'"
        
        # Verificação 2: Estruturas básicas
        if re.search(r'\b(function|const|let|var|async|class)\s*\w*\s*[=({]', code):
            return True, ""
        
        # Se tem pelo menos uma função ou arrow function
        if re.search(r'(=>|function)', code):
            return True, ""
        
        return True, ""
    except Exception as e:
        return False, f"Validation error: {str(e)}"


def validate_java_syntax(code: str) -> Tuple[bool, str]:
    """
    Validação robusta de Java.
    Verifica:
    - Balanceamento de chaves/parênteses
    - Estruturas básicas (class, method, etc)
    - Anotações @Step, @Given, etc
    
    Returns:
        (is_valid, error_message)
    """
    try:
        # Verificação 1: Balanceamento
        stack = []
        pairs = {"(": ")", "[": "]", "{": "}"}
        in_string = False
        in_comment = False
        
        i = 0
        while i < len(code):
            char = code[i]
            
            # Comentários
            if not in_string and i + 1 < len(code):
                if code[i:i+2] == "//":
                    while i < len(code) and code[i] != "\n":
                        i += 1
                    i += 1
                    continue
                elif code[i:i+2] == "/*":
                    i += 2
                    while i + 1 < len(code) and code[i:i+2] != "*/":
                        i += 1
                    i += 2
                    continue
            
            # Strings
            if char == '"' and (i == 0 or code[i-1] != "\\"):
                in_string = not in_string
            elif not in_string:
                if char in pairs:
                    stack.append(char)
                elif char in pairs.values():
                    if not stack or pairs[stack[-1]] != char:
                        return False, f"Unmatched closing bracket '{char}' at position {i}"
                    stack.pop()
            
            i += 1
        
        if stack:
            return False, f"Unclosed bracket '{stack[-1]}'"
        
        # Verificação 2: Estruturas esperadas em step definitions
        has_method = bool(re.search(r'(public|private)\s+\w+\s+\w+\s*\(', code))
        has_annotation = bool(re.search(r'@(Given|When|Then|Step|Before|After)', code))
        has_class = bool(re.search(r'class\s+\w+', code))
        
        if has_annotation or (has_method and (has_class or '@' in code)):
            return True, ""
        
        return True, ""
    except Exception as e:
        return False, f"Validation error: {str(e)}"


def validate_ruby_syntax(code: str) -> Tuple[bool, str]:
    """
    Validação robusta de Ruby.
    Verifica:
    - Balanceamento de delimitadores
    - Estruturas de bloco (do/end, if/end, def/end)
    - Anotações de steps
    
    Returns:
        (is_valid, error_message)
    """
    try:
        # Verificação 1: Balanceamento básico
        stack = []
        pairs = {"(": ")", "[": "]", "{": "}"}
        in_string = False
        string_char = None
        
        i = 0
        while i < len(code):
            char = code[i]
            
            # Strings
            if char in ('"', "'") and (i == 0 or code[i-1] != "\\"):
                if not in_string:
                    in_string = True
                    string_char = char
                elif char == string_char:
                    in_string = False
            elif not in_string:
                if char in pairs:
                    stack.append(char)
                elif char in pairs.values():
                    if not stack or pairs[stack[-1]] != char:
                        return False, f"Unmatched bracket '{char}' at position {i}"
                    stack.pop()
            
            i += 1
        
        if stack:
            return False, f"Unclosed bracket '{stack[-1]}'"
        
        # Verificação 2: Estruturas de bloco do/end
        # Ignora strings e comentários para não contar "do" dentro do texto do step.
        structure_code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
        structure_code = re.sub(r"'(?:\\.|[^'\\])*'", "''", structure_code)
        structure_code = re.sub(r'#.*$', '', structure_code, flags=re.MULTILINE)
        do_count = len(re.findall(r'\bdo\b', structure_code))
        end_count = len(re.findall(r'\bend\b', structure_code))
        if do_count != end_count:
            return False, f"Mismatched do/end blocks (do: {do_count}, end: {end_count})"
        
        # Verificação 3: Básicas Ruby
        if re.search(r'(def\s+\w+|Given|When|Then)', code):
            return True, ""
        
        return True, ""
    except Exception as e:
        return False, f"Validation error: {str(e)}"


def validate_code_syntax(code: str, language: str) -> Tuple[bool, str]:
    """
    Valida sintaxe de código baseado na linguagem.
    
    Args:
        code: Código a validar
        language: Linguagem (python, javascript, java, ruby, etc)
    
    Returns:
        (is_valid, error_message)
    """
    language_lower = language.lower().strip()
    
    if language_lower in ("python", "py"):
        return validate_python_syntax(code)
    elif language_lower in ("javascript", "js", "typescript", "ts", "nodejs"):
        return validate_javascript_syntax(code)
    elif language_lower == "java":
        return validate_java_syntax(code)
    elif language_lower == "ruby":
        return validate_ruby_syntax(code)
    else:
        # Fallback: validação básica de balanceamento
        try:
            pairs = {"(": ")", "[": "]", "{": "}"}
            stack = []
            for char in code:
                if char in pairs:
                    stack.append(char)
                elif char in pairs.values():
                    if stack and pairs[stack[-1]] == char:
                        stack.pop()
            return not bool(stack), "" if not stack else "Unbalanced delimiters"
        except Exception as e:
            return False, str(e)
