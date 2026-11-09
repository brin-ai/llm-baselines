from datetime import datetime
import math
from ollama import Client
import signal
from contextlib import contextmanager
import logging

from infra.llm_provider import LLMProvider
from models.metrics import ExecutionMetrics

logger = logging.getLogger(__name__)


class OllamaConnectionManager:
    """Gerencia conexões com Ollama, recriando o cliente periodicamente."""
    
    def __init__(self, reconnect_interval_seconds: int = 300):
        self.reconnect_interval = reconnect_interval_seconds
        self.client = None
        self.last_connection_time = None
        self._create_client()
    
    def _create_client(self):
        """Cria um novo cliente Ollama"""
        if self.client:
            try:
                del self.client
            except:
                pass
        
        self.client = Client()
        self.last_connection_time = datetime.now()
        logger.info("[%s] Nova conexão Ollama criada", self.last_connection_time)
    
    def _should_reconnect(self) -> bool:
        """Verifica se deve recriar a conexão"""
        if self.last_connection_time is None:
            return True
        
        elapsed = (datetime.now() - self.last_connection_time).total_seconds()
        return elapsed >= self.reconnect_interval
    
    def get_client(self) -> Client:
        """Retorna o cliente atual, recriando se necessário."""
        if self._should_reconnect():
            self._create_client()
        
        return self.client
    
    def force_reconnect(self):
        """Força uma reconexão imediata"""
        self._create_client()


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
        raise TimeoutException(f"LLM call timed out after {seconds} seconds")
    
    # Salvar handler anterior
    old_handler = signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(seconds)
    
    try:
        yield
    finally:
        # Restaurar e cancelar alarme
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)


class OllamaProvider(LLMProvider):
    """Provider para modelos Ollama locais"""
    
    def __init__(self, reconnect_interval_seconds: int = 300):
        self.connection_manager = OllamaConnectionManager(reconnect_interval_seconds)
    
    def run_chat(
        self,
        model_name: str,
        prompt: str,
        think: bool = False,
        timeout_ms: int = 300000
    ) -> ExecutionMetrics:
        """Executa chat no Ollama com métricas e timeout real"""
        metrics = ExecutionMetrics(
            model_name=model_name,
            prompt_type="",
            think_mode=think,
            provider=self.get_provider_name(),
        )
        
        metrics.input_tokens = count_tokens_simple(prompt)
        
        # Converter timeout para segundos preservando timeouts curtos.
        timeout_seconds = max(1, min(math.ceil(timeout_ms / 1000), 300))
        
        logger.info(f"Calling LLM {model_name} with {timeout_seconds}s timeout...")
        
        try:
            client = self.connection_manager.get_client()
            
            # Usar timeout context para forçar timeout real
            with timeout_context(timeout_seconds):
                resp = client.chat(
                    model=model_name,
                    messages=[{"role": "user", "content": prompt}],
                    think=think,
                    stream=False,
                    options={
                        "num_predict": 3000,
                        "temperature": 0.7,
                    }
                )
            
            if think:
                final_response = (
                    "Thinking:\n"
                    + resp["message"].get("thinking", "")
                    + "\n\nAnswer:\n"
                    + resp["message"]["content"]
                )
            else:
                final_response = resp["message"]["content"]
            
            metrics.raw_response = final_response
            metrics.output_tokens = count_tokens_simple(metrics.raw_response)
            metrics.total_tokens = metrics.input_tokens + metrics.output_tokens
            metrics.refresh_derived_metrics()
            
            # Validar tamanho da resposta
            if metrics.output_tokens > 5000:
                logger.warning(f"⚠️  Large response from {model_name}: {metrics.output_tokens} tokens")
            
            metrics.success = True
            logger.info(f"✓ LLM response received: {metrics.output_tokens} tokens")
            
        except TimeoutException as e:
            metrics.error = f"TIMEOUT: {str(e)}"
            metrics.success = False
            logger.error(f"✗ LLM call timed out after {timeout_seconds}s")
            self.connection_manager.force_reconnect()
            
        except Exception as e:
            metrics.error = str(e)
            metrics.success = False
            logger.error(f"✗ LLM call failed: {e}")
            self.connection_manager.force_reconnect()
        
        return metrics
    
    def test_connection(self, model_name: str) -> bool:
        """Testa se o modelo está disponível no Ollama"""
        try:
            client = self.connection_manager.get_client()
            response = client.chat(
                model=model_name,
                messages=[{"role": "user", "content": "Hello"}],
                stream=False
            )
            return True
        except Exception as e:
            print(f"Modelo {model_name} não está disponível: {e}")
            return False
    
    def list_available_models(self) -> set[str]:
        """Lista os modelos disponíveis no Ollama local"""
        client = self.connection_manager.get_client()
        payload = client.list()
        names: set[str] = set()
        
        if isinstance(payload, dict):
            models = payload.get("models", [])
        else:
            models = getattr(payload, "models", [])
        
        for model in models:
            if isinstance(model, dict):
                name = model.get("model") or model.get("name")
            else:
                name = getattr(model, "model", None) or getattr(model, "name", None)
            
            if not name:
                continue
            
            names.add(name)
            if ":" in name:
                names.add(name.split(":", 1)[0])
            else:
                names.add(f"{name}:latest")
        
        return names
    
    def get_provider_name(self) -> str:
        """Retorna o nome do provider"""
        return "ollama"
    
    def force_reconnect(self):
        """Força uma reconexão imediata"""
        self.connection_manager.force_reconnect()
    
    def set_reconnect_interval(self, seconds: int):
        """Ajusta o intervalo de reconexão"""
        self.connection_manager.reconnect_interval = seconds
        logger.info("Intervalo de reconexão ajustado para %s segundos", seconds)
