from dataclasses import dataclass
from typing import Literal
from models.ollama_models import ModelName

ProviderType = Literal["ollama", "gemini", "openrouter", "openai", "claude"]

@dataclass(frozen=True)
class ModelConfig:
    """Configuração de um modelo LLM"""
    model_name: ModelName
    think: bool = False
    provider: ProviderType = "ollama"  # Default para compatibilidade com código existente


# ============================================================================
# MODELOS PEQUENOS (7b) - Mais rápidos, menor consumo de recursos
# Foco em modelos locais para execuções rápidas via Ollama
# ============================================================================


OLLAMA_SMALL_MODELS: list[ModelConfig] = [
    ModelConfig(model_name="qwen2.5-coder:7b", think=False),
    ModelConfig(model_name="codellama:7b", think=False),
    #ModelConfig(model_name="deepseek-coder:6.7b", think=False)
]

# ============================================================================
# MODELOS MÉDIOS (14b-16b) - Balanceamento entre velocidade e qualidade
# ============================================================================
OLLAMA_MEDIUM_MODELS: list[ModelConfig] = [
    ModelConfig(model_name="qwen2.5-coder:14b", think=False),
    ModelConfig(model_name="codellama:13b", think=False)
]

# ============================================================================
# MODELOS GRANDES (30b+) - Maior qualidade, mais lentos
# ============================================================================
OLLAMA_LARGE_MODELS: list[ModelConfig] = [
    ModelConfig(model_name="qwen2.5-coder:32b", think=False),
    ModelConfig(model_name="codellama:34b", think=False),
    #ModelConfig(model_name="deepseek-coder:33b", think=False)
]

# ============================================================================
# MODELOS GEMINI - Google Gemini (cloud-based)
# Via API direta do Google
# ============================================================================
TEST_GEMINI_MODELS: list[ModelConfig] = [
    ModelConfig(model_name="gemini-2.5-flash", think=False, provider="gemini"),
]

SMALL_MODELS: list[ModelConfig] = [
]

# ============================================================================
# MODELOS MÉDIOS (14b-16b) - Balanceamento entre velocidade e qualidade
# ============================================================================
MEDIUM_MODELS: list[ModelConfig] = [
    #ModelConfig(model_name="qwen3:14b", think=False),
]

# ============================================================================
# MODELOS GRANDES (30b+) - Maior qualidade, mais lentos
# ============================================================================
LARGE_MODELS: list[ModelConfig] = [
   
]

# ============================================================================
# MODELOS GEMINI - Google Gemini (cloud-based)
# Via API direta do Google
# ============================================================================
GEMINI_MODELS: list[ModelConfig] = [
]

# ============================================================================
# MODELOS OPENROUTER - Modelos cloud roteados via OpenRouter
# ============================================================================
OPENROUTER_MODELS: list[ModelConfig] = [
    ModelConfig(model_name="minimax/minimax-m2.5", think=False, provider="openrouter"),
    ModelConfig(model_name="openai/gpt-5-mini", think=False, provider="openrouter")
]

# ============================================================================
# LISTA CONSOLIDADA - Todos os modelos disponíveis
# ============================================================================
MODEL_CONFIGS = SMALL_MODELS + MEDIUM_MODELS + LARGE_MODELS + OPENROUTER_MODELS

# ============================================================================
# ESTATÍSTICAS DOS MODELOS
# ============================================================================
def get_model_stats():
    """Retorna estatísticas sobre os modelos configurados"""
    return {
        "total_models": len(MODEL_CONFIGS),
        "small_models": len(SMALL_MODELS),
        "medium_models": len(MEDIUM_MODELS),
        "large_models": len(LARGE_MODELS),
        "gemini_models": len(GEMINI_MODELS),
        "openrouter_models": len(OPENROUTER_MODELS),
        "models_by_size": {
            "small": [m.model_name for m in SMALL_MODELS],
            "medium": [m.model_name for m in MEDIUM_MODELS],
            "large": [m.model_name for m in LARGE_MODELS]
        },
        "models_by_provider": {
            "ollama": [m.model_name for m in MODEL_CONFIGS if m.provider == "ollama"],
            "gemini": [m.model_name for m in MODEL_CONFIGS if m.provider == "gemini"],
            "openrouter": [m.model_name for m in MODEL_CONFIGS if m.provider == "openrouter"],
        }
    }

# ============================================================================
# FUNÇÕES AUXILIARES
# ============================================================================
def get_models_by_prefix(prefix: str) -> list[ModelConfig]:
    """Retorna todos os modelos que começam com o prefixo especificado"""
    return [m for m in MODEL_CONFIGS if m.model_name.startswith(prefix)]

def get_qwen_models() -> list[ModelConfig]:
    """Retorna apenas modelos Qwen"""
    return get_models_by_prefix("qwen")

def get_deepseek_models() -> list[ModelConfig]:
    """Retorna apenas modelos DeepSeek"""
    return get_models_by_prefix("deepseek")

def get_gemini_models() -> list[ModelConfig]:
    """Retorna apenas modelos Gemini"""
    return [m for m in MODEL_CONFIGS if m.provider == "gemini"]

def get_openrouter_models() -> list[ModelConfig]:
    """Retorna apenas modelos OpenRouter"""
    return [m for m in MODEL_CONFIGS if m.provider == "openrouter"]

def get_models_by_provider(provider: ProviderType) -> list[ModelConfig]:
    """Retorna modelos de um provider específico"""
    return [m for m in MODEL_CONFIGS if m.provider == provider]
