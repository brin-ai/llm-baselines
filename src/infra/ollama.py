import signal
from datetime import datetime, timedelta

from models.ollama_models import ModelName
from models.metrics import ExecutionMetrics
from models.models_config import ModelConfig
from infra.provider_factory import get_provider


def run_chat(
    model_name: ModelName,
    prompt: str,
    think: bool = False,
    timeout_ms: int = 300000,
    provider: str = "ollama"
) -> ExecutionMetrics:
    """
    Interface principal para executar chat com timeout e métricas.
    Suporta múltiplos providers (ollama, gemini, openrouter, openai, claude).
    
    Args:
        model_name: Nome do modelo
        prompt: Texto do prompt
        think: Modo de raciocínio (suportado apenas em alguns modelos)
        timeout_ms: Timeout em milissegundos
        provider: Provider a usar ("ollama", "gemini", etc)
    
    Returns:
        ExecutionMetrics com resultado e métricas
    """
    llm_provider = get_provider(provider)
    return llm_provider.run_chat(model_name, prompt, think, timeout_ms)


def run_chat_with_config(
    config: ModelConfig,
    prompt: str,
    timeout_ms: int = 300000
) -> ExecutionMetrics:
    """
    Executa chat usando uma ModelConfig.
    Extrai automaticamente provider, model_name e think da config.
    
    Args:
        config: Configuração do modelo
        prompt: Texto do prompt
        timeout_ms: Timeout em milissegundos
    
    Returns:
        ExecutionMetrics com resultado e métricas
    """
    return run_chat(
        model_name=config.model_name,
        prompt=prompt,
        think=config.think,
        timeout_ms=timeout_ms,
        provider=config.provider
    )


# ============================================================================
# FUNÇÕES DE COMPATIBILIDADE E UTILIDADES
# ============================================================================

def test_connection(model_name: ModelName, provider: str = "ollama") -> bool:
    """
    Testa se o modelo está disponível.
    
    Args:
        model_name: Nome do modelo
        provider: Provider a usar
    
    Returns:
        True se disponível, False caso contrário
    """
    try:
        llm_provider = get_provider(provider)
        return llm_provider.test_connection(model_name)
    except Exception as e:
        print(f"Erro ao testar conexão com {provider}/{model_name}: {e}")
        return False


def list_available_models(provider: str = "ollama") -> set[str]:
    """
    Lista os modelos disponíveis em um provider.
    
    Args:
        provider: Provider a consultar
    
    Returns:
        Set com nomes dos modelos disponíveis
    """
    llm_provider = get_provider(provider)
    return llm_provider.list_available_models()


# Funções legacy do Ollama - mantidas para compatibilidade
def force_reconnect():
    """Força reconexão do provider Ollama (legacy)"""
    from infra.provider_factory import reset_provider
    reset_provider("ollama")


def set_reconnect_interval(seconds: int):
    """Ajusta intervalo de reconexão do Ollama (legacy)"""
    llm_provider = get_provider("ollama")
    if hasattr(llm_provider, 'set_reconnect_interval'):
        llm_provider.set_reconnect_interval(seconds)
