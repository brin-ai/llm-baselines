from abc import ABC, abstractmethod
from typing import Optional
from models.metrics import ExecutionMetrics


class LLMProvider(ABC):
    """Interface abstrata para provedores de LLM"""
    
    @abstractmethod
    def run_chat(
        self,
        model_name: str,
        prompt: str,
        think: bool = False,
        timeout_ms: int = 300000
    ) -> ExecutionMetrics:
        """
        Executa um prompt no modelo e retorna métricas.
        
        Args:
            model_name: Nome do modelo
            prompt: Texto do prompt
            think: Se deve incluir raciocínio (quando suportado)
            timeout_ms: Timeout em milissegundos
            
        Returns:
            ExecutionMetrics com resultado e métricas coletadas
        """
        pass
    
    @abstractmethod
    def test_connection(self, model_name: str) -> bool:
        """
        Testa se o modelo está disponível.
        
        Args:
            model_name: Nome do modelo para testar
            
        Returns:
            True se o modelo está disponível, False caso contrário
        """
        pass
    
    @abstractmethod
    def list_available_models(self) -> set[str]:
        """
        Lista os modelos disponíveis neste provider.
        
        Returns:
            Set com nomes dos modelos disponíveis
        """
        pass
    
    @abstractmethod
    def get_provider_name(self) -> str:
        """
        Retorna o nome do provider.
        
        Returns:
            Nome do provider (ex: "ollama", "gemini", "openai")
        """
        pass
