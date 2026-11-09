import os
import time
import signal
import math
import logging
from contextlib import contextmanager
from google import genai
from google.genai import types

from infra.llm_provider import LLMProvider
from models.metrics import ExecutionMetrics

logger = logging.getLogger(__name__)


def count_tokens_simple(text: str) -> int:
    """
    Contagem simples de tokens baseada em espaços e pontuação.
    Para contagem mais precisa, seria necessário usar um tokenizer específico do modelo.
    """
    words = len(text.split())
    return int(words * 1.3)


class TimeoutException(Exception):
    """Exception raised when LLM call times out"""
    pass


@contextmanager
def timeout_context(seconds: int):
    """
    Context manager para timeout usando signal.alarm.
    Nota: Funciona apenas em Unix/Linux.
    """
    def timeout_handler(signum, frame):
        raise TimeoutException(f"Gemini call timed out after {seconds} seconds")
    
    # Salvar handler anterior
    old_handler = signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(seconds)
    
    try:
        yield
    finally:
        # Restaurar e cancelar alarme
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)


class GeminiProvider(LLMProvider):
    """Provider para modelos Google Gemini"""
    
    # Mapeamento de nomes amigáveis para nomes da API
    MODEL_MAPPING = {
        "gemini-2.5-flash": "gemini-2.5-flash",
        "gemini-2.5-pro": "gemini-2.5-pro",
        "gemini-2.0-flash": "gemini-2.0-flash",
        "gemini-1.5-flash": "gemini-1.5-flash",
        "gemini-1.5-pro": "gemini-1.5-pro",
    }
    
    def __init__(self, api_key: str = None):
        """
        Inicializa o provider Gemini.
        
        Args:
            api_key: Chave da API do Gemini. Se None, busca da variável GEMINI_API_KEY
        """
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY não encontrada. "
                "Defina a variável de ambiente ou passe via parâmetro."
            )
        
        self.client = genai.Client(api_key=self.api_key)
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Gemini provider configurado")
    
    def _get_api_model_name(self, model_name: str) -> str:
        """Converte nome amigável para nome da API"""
        return self.MODEL_MAPPING.get(model_name, model_name)
    
    def run_chat(
        self,
        model_name: str,
        prompt: str,
        think: bool = False,
        timeout_ms: int = 300000
    ) -> ExecutionMetrics:
        """
        Executa chat no Gemini com métricas e timeout real.
        
        Note: O parâmetro 'think' é ignorado pois o Gemini não suporta
        modo de raciocínio explícito como alguns modelos Ollama.
        """
        metrics = ExecutionMetrics(
            model_name=model_name,
            prompt_type="",
            think_mode=False,  # Gemini não tem modo think
            provider=self.get_provider_name(),
        )
        
        metrics.input_tokens = count_tokens_simple(prompt)
        
        # Converter timeout para segundos preservando timeouts curtos.
        timeout_seconds = max(1, min(math.ceil(timeout_ms / 1000), 300))
        
        logger.info(f"Calling Gemini {model_name} with {timeout_seconds}s timeout...")
        
        try:
            api_model_name = self._get_api_model_name(model_name)
            
            # Configuração de geração com limite de tokens
            config = types.GenerateContentConfig(
                temperature=0.7,
                top_p=0.95,
                top_k=40,
                max_output_tokens=3000,
            )
            
            # Usar timeout context para forçar timeout real
            with timeout_context(timeout_seconds):
                response = self.client.models.generate_content(
                    model=api_model_name,
                    contents=prompt,
                    config=config
                )
            
            # Extrair texto da resposta
            final_response = response.text
            
            metrics.raw_response = final_response
            metrics.output_tokens = count_tokens_simple(metrics.raw_response)
            metrics.total_tokens = metrics.input_tokens + metrics.output_tokens
            metrics.refresh_derived_metrics()
            
            # Validar tamanho da resposta
            if metrics.output_tokens > 5000:
                logger.warning(f"⚠️  Large response from {model_name}: {metrics.output_tokens} tokens")
            
            metrics.success = True
            logger.info(f"✓ Gemini response received: {metrics.output_tokens} tokens")
            
        except TimeoutException as e:
            metrics.error = f"TIMEOUT: {str(e)}"
            metrics.success = False
            logger.error(f"✗ Gemini call timed out after {timeout_seconds}s")
            
        except Exception as e:
            metrics.error = str(e)
            metrics.success = False
            logger.error(f"✗ Gemini call failed: {e}")
        
        return metrics
    
    def test_connection(self, model_name: str) -> bool:
        """Testa se o modelo está disponível no Gemini"""
        try:
            api_model_name = self._get_api_model_name(model_name)
            
            response = self.client.models.generate_content(
                model=api_model_name,
                contents="Hello"
            )
            
            return True
        except Exception as e:
            print(f"Modelo {model_name} não está disponível: {e}")
            return False
    
    def list_available_models(self) -> set[str]:
        """
        Lista os modelos disponíveis no Gemini.
        
        Retorna os nomes amigáveis configurados no MODEL_MAPPING.
        """
        try:
            # Listar modelos da API
            models = self.client.models.list()
            available = set()
            
            # Verificar quais dos nossos modelos mapeados estão disponíveis
            for friendly_name, api_name in self.MODEL_MAPPING.items():
                for model in models:
                    model_name = getattr(model, 'name', str(model))
                    if api_name in model_name:
                        available.add(friendly_name)
                        break
            
            return available
        except Exception as e:
            print(f"Erro ao listar modelos Gemini: {e}")
            # Retornar lista padrão se falhar
            return set(self.MODEL_MAPPING.keys())
    
    def get_provider_name(self) -> str:
        """Retorna o nome do provider"""
        return "gemini"
