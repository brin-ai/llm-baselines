from typing import Optional, Dict, Any
from dataclasses import dataclass, field
from models.ollama_models import ModelName


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _merge_numeric_dicts(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(base)

    for key, value in extra.items():
        current = merged.get(key)

        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _merge_numeric_dicts(current, value)
            continue

        if _is_numeric(current) and _is_numeric(value):
            merged[key] = current + value
            continue

        if key not in merged or merged[key] in (None, "", [], {}):
            merged[key] = value

    return merged


def _merge_labels(current: Optional[str], incoming: Optional[str]) -> Optional[str]:
    labels = [label for label in (current, incoming) if label]
    if not labels:
        return None

    unique_labels: list[str] = []
    seen: set[str] = set()
    for label in labels:
        if label in seen:
            continue
        unique_labels.append(label)
        seen.add(label)

    return "+".join(unique_labels)


@dataclass
class ExecutionMetrics:
    """Métricas detalhadas de execução do LLM com foco em efetividade"""

    model_name: ModelName
    prompt_type: str
    think_mode: bool

    provider: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    output_to_input_ratio: Optional[float] = None
    cost_usd: Optional[float] = None
    cost_source: Optional[str] = None
    provider_usage: Dict[str, Any] = field(default_factory=dict)
    provider_pricing: Dict[str, Any] = field(default_factory=dict)

    prompt: str = ""
    raw_response: str = ""
    extracted_code: Optional[str] = None

    success: bool = False
    error: Optional[str] = None

    evaluation: Dict[str, Any] = field(default_factory=dict)
    step_count_validation: Optional[Dict[str, Any]] = None
    test_execution: Optional[Dict[str, Any]] = None
    effectiveness: Dict[str, Any] = field(default_factory=dict)
    generation_diagnostics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "model_name": self.model_name,
            "prompt_type": self.prompt_type,
            "think_mode": self.think_mode,
            "provider": self.provider,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "output_to_input_ratio": self.output_to_input_ratio,
            "cost_usd": self.cost_usd,
            "cost_source": self.cost_source,
            "provider_usage": self.provider_usage,
            "provider_pricing": self.provider_pricing,
            "prompt": self.prompt,
            "raw_response": self.raw_response,
            "extracted_code": self.extracted_code,
            "success": self.success,
            "error": self.error,
            "evaluation": self.evaluation,
            "step_count_validation": self.step_count_validation,
            "test_execution": self.test_execution,
            "effectiveness": self.effectiveness,
            "generation_diagnostics": self.generation_diagnostics,
        }

    def refresh_derived_metrics(self):
        """Recalcula métricas derivadas de tokens."""
        if self.input_tokens > 0:
            self.output_to_input_ratio = round(self.output_tokens / self.input_tokens, 6)
        else:
            self.output_to_input_ratio = None

    def set_provider_usage(self, usage: Optional[Dict[str, Any]]):
        """Armazena o payload de uso do provider em um container consistente."""
        normalized_usage = dict(usage or {})
        if not normalized_usage:
            self.provider_usage = {}
            return

        self.provider_usage = {
            "attempt_count": 1,
            "attempts": [normalized_usage],
            "aggregated": normalized_usage,
        }

    def merge_additional_call(self, other: "ExecutionMetrics"):
        """Acumula tokens, custos e uso detalhado quando há retries internos."""
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.total_tokens += other.total_tokens

        if self.cost_usd is None:
            self.cost_usd = other.cost_usd
        elif other.cost_usd is not None:
            self.cost_usd = round(self.cost_usd + other.cost_usd, 12)

        self.cost_source = _merge_labels(self.cost_source, other.cost_source)

        incoming_attempts = other.provider_usage.get("attempts", [])
        if incoming_attempts:
            if not self.provider_usage:
                self.provider_usage = {
                    "attempt_count": 0,
                    "attempts": [],
                    "aggregated": {},
                }

            current_attempts = list(self.provider_usage.get("attempts", []))
            aggregated_usage = dict(self.provider_usage.get("aggregated", {}))

            for attempt_usage in incoming_attempts:
                if not isinstance(attempt_usage, dict):
                    continue
                current_attempts.append(dict(attempt_usage))
                aggregated_usage = _merge_numeric_dicts(aggregated_usage, attempt_usage)

            self.provider_usage = {
                "attempt_count": len(current_attempts),
                "attempts": current_attempts,
                "aggregated": aggregated_usage,
            }

        if not self.provider_pricing and other.provider_pricing:
            self.provider_pricing = dict(other.provider_pricing)

        self.refresh_derived_metrics()
    
    def init_effectiveness(self):
        """Inicializa estrutura de efetividade com padrões"""
        self.effectiveness = {
            "compilation": None,
            "execution": {
                "status": "not_run",
                "started": False,
                "metrics_available": False,
                "legacy_success": False,
                "command_success": False,
                "functional_success": False,
                "steps_passed": 0,
                "steps_total": 0,
                "scenarios_passed": 0,
                "scenarios_total": 0,
            },
            "reproduction": {
                "step_definitions": [],
                "avg_precision": 0.0,
                "avg_recall": 0.0,
                "avg_f1": 0.0,
            }
        }
    
    def get_all_scenarios_pass(self) -> bool:
        """
        Retorna True apenas se todos os 3 cenários passarem:
        - compilation: True
        - execution: sucesso funcional por steps ou cenários
        - reproduction: avg_f1 >= 0.5 (heurística)
        """
        if not self.effectiveness:
            return False
        
        # Cenário 1: Compilação
        if self.effectiveness.get("compilation") is not True:
            return False
        
        # Cenário 2: Execução
        exec_status = self.effectiveness.get("execution", {})
        functional_success = exec_status.get("functional_success")
        if functional_success is None:
            steps_total = exec_status.get("steps_total", 0)
            steps_passed = exec_status.get("steps_passed", 0)
            scenarios_total = exec_status.get("scenarios_total", 0)
            scenarios_passed = exec_status.get("scenarios_passed", 0)
            functional_success = (
                (steps_total > 0 and steps_passed == steps_total)
                or (scenarios_total > 0 and scenarios_passed == scenarios_total)
            )
        if not functional_success:
            return False

        # Cenário 3: Reprodução
        repro = self.effectiveness.get("reproduction", {})
        if repro.get("avg_f1", 0.0) < 0.5:
            return False
        
        return True
