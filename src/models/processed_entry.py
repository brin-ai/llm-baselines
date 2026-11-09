from typing import Dict, List
from dataclasses import dataclass

from models.metrics import ExecutionMetrics


@dataclass
class ProcessedEntry:
    """Extended entry with all LLM metrics results"""
    repository: str
    language: str
    normalized_repo_path: str
    feature_file: str
    glue_code_test_file: str
    feature_content: str
    glue_code_content: str
    bla_project_files: List[Dict]
    step_definitions_files: List[Dict]
    commands: List[str]
    metrics_results: List[ExecutionMetrics]

    @property
    def llm_results(self) -> List[Dict]:
        results = []
        for metrics in self.metrics_results:
            result = {
                "model_name": metrics.model_name,
                "prompt_type": metrics.prompt_type,
                "think_mode": metrics.think_mode,
                "provider": metrics.provider,
                "prompt": metrics.prompt,
                "raw_response": metrics.raw_response,
                "extracted_code": metrics.extracted_code,
                "error": metrics.error,
                "input_tokens": metrics.input_tokens,
                "output_tokens": metrics.output_tokens,
                "total_tokens": metrics.total_tokens,
                "output_to_input_ratio": metrics.output_to_input_ratio,
                "cost_usd": metrics.cost_usd,
                "cost_source": metrics.cost_source,
                "provider_usage": metrics.provider_usage,
                "provider_pricing": metrics.provider_pricing,
                "success": metrics.success,
                "evaluation": metrics.evaluation,
                "step_count_validation": metrics.step_count_validation,
                "test_execution": metrics.test_execution,
                "effectiveness": metrics.effectiveness,
            }
            results.append(result)
        return results
