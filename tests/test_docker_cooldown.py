import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.entry import (  # noqa: E402
    _DOCKER_RATE_LIMIT_STATE,
    _clear_docker_rate_limit_cooldown,
    _extract_retry_after_seconds,
    _run_command_with_retries,
)


class DockerCooldownTests(unittest.TestCase):
    def setUp(self) -> None:
        _clear_docker_rate_limit_cooldown()

    def tearDown(self) -> None:
        _clear_docker_rate_limit_cooldown()

    def test_extract_retry_after_seconds_supports_hms_format(self) -> None:
        text = "toomanyrequests: retry-after: 6h0m0s"

        seconds = _extract_retry_after_seconds(text)

        self.assertEqual(seconds, 21600)

    def test_run_command_waits_full_retry_after_window_before_retrying(self) -> None:
        fake_now = {"value": 1000.0}
        sleep_calls: list[float] = []
        subprocess_calls = {"count": 0}

        def fake_time() -> float:
            return fake_now["value"]

        def fake_sleep(seconds: float) -> None:
            sleep_calls.append(seconds)
            fake_now["value"] += seconds

        def fake_run(*args, **kwargs):
            subprocess_calls["count"] += 1
            if subprocess_calls["count"] == 1:
                return SimpleNamespace(
                    returncode=1,
                    stdout="",
                    stderr="toomanyrequests: retry-after: 6h0m0s",
                )
            return SimpleNamespace(
                returncode=0,
                stdout="ok",
                stderr="",
            )

        logger = logging.getLogger("docker-cooldown-test")

        with patch("core.entry.time.time", side_effect=fake_time), patch(
            "core.entry.time.sleep", side_effect=fake_sleep
        ), patch("core.entry.subprocess.run", side_effect=fake_run):
            result = _run_command_with_retries(
                "docker compose run app mvn test",
                execution_root=".",
                timeout_ms=1000,
                logger=logger,
            )

        self.assertEqual(result["return_code"], 0)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["rate_limit_retries"], 1)
        self.assertEqual(result["cooldown_waited_seconds"], 21600.0)
        self.assertEqual(sleep_calls, [21600.0])
        self.assertEqual(subprocess_calls["count"], 2)
        self.assertEqual(_DOCKER_RATE_LIMIT_STATE["cooldown_until"], 0.0)


if __name__ == "__main__":
    unittest.main()
