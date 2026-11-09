import os
from typing import Literal
from infra.llm_provider import LLMProvider
from infra.ollama_provider import OllamaProvider
from infra.gemini_provider import GeminiProvider
from infra.openrouter_provider import OpenRouterProvider

ProviderType = Literal["ollama", "gemini", "openrouter", "openai", "claude"]

# Instâncias globais dos providers (singleton pattern)
_providers: dict[str, LLMProvider] = {}


def get_provider(provider_type: ProviderType) -> LLMProvider:
    """
    Retorna uma instância do provider solicitado.
    Usa singleton pattern para reutilizar instâncias.
    
    Args:
        provider_type: Tipo do provider ("ollama", "gemini", etc)
        
    Returns:
        Instância do provider correspondente
        
    Raises:
        ValueError: Se o provider não for suportado
    """
    # Se já existe, retorna a instância existente
    if provider_type in _providers:
        return _providers[provider_type]
    
    # Criar nova instância baseado no tipo
    if provider_type == "ollama":
        reconnect_interval = int(os.getenv("OLLAMA_RECONNECT_INTERVAL_SECONDS", "300"))
        provider = OllamaProvider(reconnect_interval_seconds=reconnect_interval)
    elif provider_type == "gemini":
        provider = GeminiProvider()
    elif provider_type == "openrouter":
        provider = OpenRouterProvider()
    elif provider_type == "openai":
        raise NotImplementedError(
            "OpenAI provider ainda não implementado. "
            "Para adicionar: crie OpenAIProvider similar ao GeminiProvider"
        )
    elif provider_type == "claude":
        raise NotImplementedError(
            "Claude provider ainda não implementado. "
            "Para adicionar: crie ClaudeProvider similar ao GeminiProvider"
        )
    else:
        raise ValueError(f"Provider não suportado: {provider_type}")
    
    # Armazenar para reutilização
    _providers[provider_type] = provider
    return provider


def reset_provider(provider_type: ProviderType):
    """
    Remove a instância cached de um provider, forçando recriação na próxima chamada.
    Útil para reiniciar conexões ou aplicar novas configurações.
    
    Args:
        provider_type: Tipo do provider a resetar
    """
    if provider_type in _providers:
        del _providers[provider_type]
        print(f"Provider {provider_type} resetado")


def list_configured_providers() -> list[str]:
    """
    Lista os providers que foram configurados (instâncias criadas).
    
    Returns:
        Lista com nomes dos providers ativos
    """
    return list(_providers.keys())
