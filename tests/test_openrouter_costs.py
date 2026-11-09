import sys
import types
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if "httpx" not in sys.modules:
    sys.modules["httpx"] = types.SimpleNamespace(
        Timeout=object,
        Client=object,
        HTTPStatusError=Exception,
    )

from infra.openrouter_provider import OpenRouterProvider
from models.metrics import ExecutionMetrics


class FakeOpenRouterProvider(OpenRouterProvider):
    def __init__(self, responses):
        self._responses = responses
        super().__init__(api_key="test-key", base_url="https://example.com/api/v1")

    def _request(self, method: str, path: str, payload=None):
        key = (method, path)
        response = self._responses.get(key)
        if response is None:
            raise AssertionError(f"Unexpected request: {key}")
        return response


class OpenRouterCostTests(unittest.TestCase):
    def test_run_chat_uses_exact_usage_cost_and_usage_payload(self) -> None:
        provider = FakeOpenRouterProvider(
            {
                ("POST", "chat/completions"): {
                    "choices": [
                        {
                            "message": {
                                "content": "resposta final",
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 50,
                        "total_tokens": 150,
                        "cost": 0.000321,
                        "prompt_tokens_details": {
                            "cached_tokens": 12,
                            "cache_write_tokens": 0,
                        },
                        "completion_tokens_details": {
                            "reasoning_tokens": 7,
                        },
                    },
                }
            }
        )

        metrics = provider.run_chat("openai/gpt-4o", "prompt de teste")

        self.assertTrue(metrics.success)
        self.assertEqual(metrics.provider, "openrouter")
        self.assertEqual(metrics.input_tokens, 100)
        self.assertEqual(metrics.output_tokens, 50)
        self.assertEqual(metrics.total_tokens, 150)
        self.assertEqual(metrics.output_to_input_ratio, 0.5)
        self.assertEqual(metrics.cost_usd, 0.000321)
        self.assertEqual(metrics.cost_source, "usage.cost")
        self.assertEqual(metrics.provider_usage["attempt_count"], 1)
        self.assertEqual(metrics.provider_usage["aggregated"]["cost"], 0.000321)
        self.assertEqual(
            metrics.provider_usage["aggregated"]["prompt_tokens_details"]["cached_tokens"],
            12,
        )

    def test_run_chat_falls_back_to_model_pricing_when_usage_cost_is_missing(self) -> None:
        provider = FakeOpenRouterProvider(
            {
                ("POST", "chat/completions"): {
                    "choices": [
                        {
                            "message": {
                                "content": "codigo gerado",
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 25,
                        "total_tokens": 125,
                    },
                },
                ("GET", "models"): {
                    "data": [
                        {
                            "id": "openai/gpt-4o",
                            "pricing": {
                                "prompt": "0.000001",
                                "completion": "0.000002",
                                "request": "0.0001",
                            },
                        }
                    ]
                },
            }
        )

        metrics = provider.run_chat("openai/gpt-4o", "prompt de teste")

        self.assertTrue(metrics.success)
        self.assertEqual(metrics.cost_source, "model_pricing_fallback_estimate")
        self.assertAlmostEqual(metrics.cost_usd or 0.0, 0.00025, places=12)
        self.assertEqual(metrics.provider_pricing["prompt"], "0.000001")
        self.assertEqual(metrics.provider_pricing["completion"], "0.000002")
        self.assertEqual(metrics.provider_pricing["request"], "0.0001")

    def test_merge_additional_call_accumulates_tokens_cost_and_usage(self) -> None:
        first = ExecutionMetrics(
            model_name="openai/gpt-4o",
            prompt_type="cot",
            think_mode=False,
            provider="openrouter",
            input_tokens=100,
            output_tokens=20,
            total_tokens=120,
            cost_usd=0.001,
            cost_source="usage.cost",
        )
        first.set_provider_usage(
            {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
                "cost": 0.001,
            }
        )
        first.refresh_derived_metrics()

        retry = ExecutionMetrics(
            model_name="openai/gpt-4o",
            prompt_type="cot",
            think_mode=False,
            provider="openrouter",
            input_tokens=30,
            output_tokens=10,
            total_tokens=40,
            cost_usd=0.0004,
            cost_source="usage.cost",
        )
        retry.set_provider_usage(
            {
                "prompt_tokens": 30,
                "completion_tokens": 10,
                "total_tokens": 40,
                "cost": 0.0004,
            }
        )

        first.merge_additional_call(retry)

        self.assertEqual(first.input_tokens, 130)
        self.assertEqual(first.output_tokens, 30)
        self.assertEqual(first.total_tokens, 160)
        self.assertAlmostEqual(first.cost_usd or 0.0, 0.0014, places=12)
        self.assertEqual(first.cost_source, "usage.cost")
        self.assertEqual(first.output_to_input_ratio, round(30 / 130, 6))
        self.assertEqual(first.provider_usage["attempt_count"], 2)
        self.assertEqual(first.provider_usage["aggregated"]["prompt_tokens"], 130)
        self.assertEqual(first.provider_usage["aggregated"]["completion_tokens"], 30)
        self.assertAlmostEqual(
            first.provider_usage["aggregated"]["cost"],
            0.0014,
            places=12,
        )


if __name__ == "__main__":
    unittest.main()
