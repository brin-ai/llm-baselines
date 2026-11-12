import logging
import math
import os
import signal
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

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
    """Exception raised when OpenRouter call times out"""


@contextmanager
def timeout_context(seconds: int):
    """
    Context manager para timeout usando signal.alarm.
    Nota: Funciona apenas em Unix/Linux.
    """

    def timeout_handler(signum, frame):
        raise TimeoutException(f"OpenRouter call timed out after {seconds} seconds")

    old_handler = signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(seconds)

    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)


def extract_text(message: Any) -> str:
    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = getattr(message, "content", None)

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") in {"text", "output_text"}:
                    text = item.get("text")
                    if isinstance(text, str) and text:
                        parts.append(text)
                continue

            item_type = getattr(item, "type", None)
            if item_type in {"text", "output_text"}:
                text = getattr(item, "text", None)
                if isinstance(text, str) and text:
                    parts.append(text)

        return "\n".join(parts)

    return ""


class OpenRouterProvider(LLMProvider):
    """Provider para modelos acessados via OpenRouter."""

    def __init__(self, api_key: str = None, base_url: str = None):
        self.api_key = api_key or os.getenv("OPENROUTER_API_KEY")
        if not self.api_key:
            raise ValueError(
                "OPENROUTER_API_KEY não encontrada. "
                "Defina a variável de ambiente ou passe via parâmetro."
            )

        self.base_url = (base_url or os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")).rstrip("/")
        self.app_name = os.getenv("OPENROUTER_APP_NAME")
        self.app_url = os.getenv("OPENROUTER_APP_URL")
        self._model_pricing_cache: dict[str, dict[str, Any]] = {}
        self._pricing_cache_loaded = False
        logger.info("OpenRouter provider configurado para %s", self.base_url)

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        if self.app_name:
            headers["X-Title"] = self.app_name
        if self.app_url:
            headers["HTTP-Referer"] = self.app_url

        return headers

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        request_timeout = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
        with httpx.Client(headers=self._build_headers(), timeout=request_timeout) as client:
            response = client.request(method, f"{self.base_url}/{path.lstrip('/')}", json=payload)

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            details = response.text.strip()
            raise RuntimeError(
                f"OpenRouter retornou HTTP {response.status_code}: {details or exc}"
            ) from exc

        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError("OpenRouter retornou JSON inválido") from exc

    def _load_model_pricing_cache(self):
        if self._pricing_cache_loaded:
            return

        try:
            response = self._request("GET", "models")
        except Exception as exc:
            logger.warning("Nao foi possivel carregar pricing do OpenRouter para fallback: %s", exc)
            self._pricing_cache_loaded = True
            return

        self._pricing_cache_loaded = True
        for model in response.get("data", []):
            if not isinstance(model, dict):
                continue

            model_id = model.get("id")
            pricing = model.get("pricing")
            if isinstance(model_id, str) and model_id and isinstance(pricing, dict):
                self._model_pricing_cache[model_id] = dict(pricing)

    def _get_model_pricing(self, model_name: str) -> dict[str, Any]:
        if model_name not in self._model_pricing_cache:
            self._load_model_pricing_cache()
        return dict(self._model_pricing_cache.get(model_name, {}))

    @staticmethod
    def _to_decimal(value: Any) -> Decimal | None:
        if value is None or value == "":
            return None

        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return None

    @staticmethod
    def _to_float(value: Decimal | None) -> float | None:
        if value is None:
            return None
        return float(value)

    def _estimate_cost_from_pricing(self, usage: dict[str, Any], pricing: dict[str, Any]) -> float | None:
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)

        prompt_rate = self._to_decimal(pricing.get("prompt"))
        completion_rate = self._to_decimal(pricing.get("completion"))
        request_rate = self._to_decimal(pricing.get("request"))

        estimated_cost = Decimal("0")
        has_any_rate = False

        if prompt_rate is not None:
            estimated_cost += Decimal(prompt_tokens) * prompt_rate
            has_any_rate = True
        if completion_rate is not None:
            estimated_cost += Decimal(completion_tokens) * completion_rate
            has_any_rate = True
        if request_rate is not None:
            estimated_cost += request_rate
            has_any_rate = True

        if not has_any_rate:
            return None

        return self._to_float(estimated_cost)

    def run_chat(
        self,
        model_name: str,
        prompt: str,
        think: bool = False,
        timeout_ms: int = 300000,
    ) -> ExecutionMetrics:
        """
        Executa chat via OpenRouter com métricas e timeout real.

        Note: O parâmetro 'think' é ignorado; a ativação de reasoning varia por modelo.
        """
        metrics = ExecutionMetrics(
            model_name=model_name,
            prompt_type="",
            think_mode=False,
            provider=self.get_provider_name(),
        )
        metrics.input_tokens = count_tokens_simple(prompt)

        timeout_seconds = max(1, min(math.ceil(timeout_ms / 1000), 300))
        payload = {
            "model": model_name,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 3000,
            "temperature": 0.1,
        }

        logger.info("Calling OpenRouter %s with %ss timeout...", model_name, timeout_seconds)

        try:
            with timeout_context(timeout_seconds):
                response = self._request("POST", "chat/completions", payload)

            choices = response.get("choices", [])
            message = choices[0].get("message") if choices else None
            text = extract_text(message)
            if not text:
                raise RuntimeError(f"Não foi possível extrair texto da resposta: {response}")

            usage = response.get("usage", {})
            metrics.raw_response = text
            metrics.input_tokens = int(usage.get("prompt_tokens", metrics.input_tokens) or metrics.input_tokens)
            metrics.output_tokens = int(usage.get("completion_tokens", count_tokens_simple(text)) or 0)
            metrics.total_tokens = int(
                usage.get("total_tokens", metrics.input_tokens + metrics.output_tokens)
                or metrics.input_tokens + metrics.output_tokens
            )
            metrics.refresh_derived_metrics()

            if isinstance(usage, dict) and usage:
                metrics.set_provider_usage(usage)

            usage_cost = self._to_decimal(usage.get("cost")) if isinstance(usage, dict) else None
            if usage_cost is not None:
                metrics.cost_usd = self._to_float(usage_cost)
                metrics.cost_source = "usage.cost"
            else:
                pricing = self._get_model_pricing(model_name)
                if pricing:
                    metrics.provider_pricing = pricing
                    estimated_cost = self._estimate_cost_from_pricing(usage, pricing)
                    if estimated_cost is not None:
                        metrics.cost_usd = estimated_cost
                        metrics.cost_source = "model_pricing_fallback_estimate"

            metrics.success = True
            logger.info(
                "✓ OpenRouter response received: %s tokens, cost=%s",
                metrics.output_tokens,
                f"${metrics.cost_usd:.8f}" if metrics.cost_usd is not None else "n/a",
            )
        except TimeoutException as exc:
            metrics.error = f"TIMEOUT: {str(exc)}"
            metrics.success = False
            logger.error("✗ OpenRouter call timed out after %ss", timeout_seconds)
        except Exception as exc:
            metrics.error = str(exc)
            metrics.success = False
            logger.error("✗ OpenRouter call failed: %s", exc)

        return metrics

    def test_connection(self, model_name: str) -> bool:
        """Testa se o modelo está acessível via OpenRouter."""
        try:
            response = self._request(
                "POST",
                "chat/completions",
                {
                    "model": model_name,
                    "messages": [{"role": "user", "content": "Hello"}],
                    "max_tokens": 8,
                },
            )
            return bool(response.get("choices"))
        except Exception as exc:
            print(f"Modelo {model_name} não está disponível via OpenRouter: {exc}")
            return False

    def list_available_models(self) -> set[str]:
        """Lista os modelos expostos pela API do OpenRouter."""
        response = self._request("GET", "models")
        data = response.get("data", [])
        names: set[str] = set()

        for model in data:
            if not isinstance(model, dict):
                continue
            model_id = model.get("id")
            if isinstance(model_id, str) and model_id:
                names.add(model_id)

        return names

    def get_provider_name(self) -> str:
        """Retorna o nome do provider."""
        return "openrouter"
