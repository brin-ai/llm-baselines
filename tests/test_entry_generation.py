import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.entry import _extract_code_from_single_response  # noqa: E402
from models.metrics import ExecutionMetrics  # noqa: E402


class EntryGenerationTests(unittest.TestCase):
    def test_single_response_extraction_keeps_one_attempt_for_truncated_output(self) -> None:
        metrics = ExecutionMetrics(
            model_name="minimax/minimax-m2.5",
            prompt_type="one_shot",
            think_mode=False,
            provider="openrouter",
            raw_response=(
                "```java\n"
                "import io.cucumber.java.en.Given;\n\n"
                "public class LoginSteps {\n"
                "  @Given(\"the app is running\")\n"
                "  public void theAppIsRunning() {\n"
                "    startApp();\n"
                "  }\n"
            ),
        )

        extracted = _extract_code_from_single_response(metrics, {"language": "java"})

        self.assertIsNone(extracted)
        self.assertEqual(metrics.generation_diagnostics["attempts"], 1)
        self.assertFalse(metrics.generation_diagnostics["retry_used"])
        self.assertTrue(metrics.generation_diagnostics["response_looks_truncated"])


if __name__ == "__main__":
    unittest.main()
