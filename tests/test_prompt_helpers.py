import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from prompts.helpers import (  # noqa: E402
    build_commands_prompt,
    build_multi_file_guidance_prompt,
    build_target_file_guidance_prompt,
    build_template_file_prompt,
    render_prompt,
)
from prompts.prompt_selector import get_prompt_templates_for_language  # noqa: E402


class PromptHelperTests(unittest.TestCase):
    def test_prompt_templates_follow_new_section_order(self) -> None:
        prompt = get_prompt_templates_for_language("java")["one_shot"]

        rules_index = prompt.index("Rules:")
        project_index = prompt.index("Project context:")
        feature_index = prompt.index("Feature:")
        relevant_index = prompt.index("Relevant project code excerpts:")
        example_index = prompt.index("One-shot example:")
        template_index = prompt.index("Template file:")
        output_index = prompt.index("Output:")

        self.assertTrue(prompt.startswith("You are an expert software developer"))
        self.assertNotIn("Persona / task:", prompt)
        self.assertNotIn("CoT: steps:", prompt)
        self.assertLess(rules_index, project_index)
        self.assertLess(project_index, feature_index)
        self.assertLess(feature_index, relevant_index)
        self.assertLess(relevant_index, example_index)
        self.assertLess(example_index, template_index)
        self.assertLess(template_index, output_index)

    def test_cot_section_exists_only_for_cot_prompts(self) -> None:
        prompts = get_prompt_templates_for_language("java")

        self.assertIn("# CoT: steps:", prompts["cot"])
        self.assertNotIn("# CoT: steps:", prompts["one_shot"])
        self.assertNotIn("# CoT: steps:", prompts["zero_shot"])

    def test_cot_prompts_are_language_specific(self) -> None:
        java_prompt = get_prompt_templates_for_language("java")["cot"]
        ruby_prompt = get_prompt_templates_for_language("ruby")["cot"]
        js_prompt = get_prompt_templates_for_language("javascript")["cot"]
        ts_prompt = get_prompt_templates_for_language("typescript")["cot"]

        self.assertIn("ScenarioContext class", java_prompt)
        self.assertIn("PicoContainer or Spring", java_prompt)
        self.assertIn("World module", ruby_prompt)
        self.assertIn("Before('@tag')", ruby_prompt)
        self.assertIn("World object", js_prompt)
        self.assertIn("async/await", js_prompt)
        self.assertIn("typed World interface", ts_prompt)
        self.assertIn("AppWorld typed explicitly", ts_prompt)
        self.assertIn("best available approximation with the given APIs", java_prompt)
        self.assertIn("no step body contains a comment placeholder, empty block, or pending marker", ruby_prompt)

    def test_rules_and_output_reject_placeholder_bodies_with_stack_specific_examples(self) -> None:
        java_prompt = get_prompt_templates_for_language("java")["zero_shot"]
        ruby_prompt = get_prompt_templates_for_language("ruby")["zero_shot"]
        js_prompt = get_prompt_templates_for_language("javascript")["zero_shot"]

        self.assertIn("throw new io.cucumber.java.PendingException()", java_prompt)
        self.assertIn("# Implementation would go here", ruby_prompt)
        self.assertIn("throw new Error('pending')", js_prompt)
        self.assertIn(
            "Every step body must be fully implemented. A step with an empty body, a comment placeholder, or a pending marker is a hard failure.",
            java_prompt,
        )

    def test_build_commands_prompt_omits_docker_noise(self) -> None:
        summary = build_commands_prompt([
            "docker compose run app mvn test",
            "docker-compose run web cucumber-js --publish-quiet",
        ])

        self.assertNotIn("docker", summary.lower())
        self.assertIn("mvn", summary)
        self.assertIn("cucumber-js", summary)

    def test_target_guidance_and_template_hide_absolute_path(self) -> None:
        target_step_file = {
            "name": "LoginSteps.java",
            "abs_path": "/very/private/workdir/src/test/java/com/example/LoginSteps.java",
            "content": (
                "package com.example.steps;\n\n"
                "import io.cucumber.java.en.Given;\n\n"
                "public class LoginSteps {\n}\n"
            ),
        }

        guidance = build_target_file_guidance_prompt(target_step_file, "java")
        template = build_template_file_prompt(target_step_file, [target_step_file], [], "java")

        self.assertIn("LoginSteps.java", guidance)
        self.assertIn("package com.example.steps;", template)
        self.assertIn("public class LoginSteps {}", template)
        self.assertNotIn("/very/private/workdir", guidance)
        self.assertNotIn("/very/private/workdir", template)

    def test_template_file_preserves_commonjs_style_when_target_uses_require(self) -> None:
        target_step_file = {
            "name": "login.steps.js",
            "content": "const { Given } = require('@cucumber/cucumber');\n",
        }

        template = build_template_file_prompt(target_step_file, [target_step_file], [], "javascript")

        self.assertIn("const { Given } = require('@cucumber/cucumber');", template)
        self.assertNotIn("import { Given, When, Then } from '@cucumber/cucumber';", template)

    def test_render_prompt_includes_template_and_sanitized_context(self) -> None:
        entry = {
            "language": "java",
            "feature_content": (
                "Feature: Login\n\n"
                "  Scenario: successful login\n"
                "    Given the application is running\n"
                "    When I login with valid credentials\n"
                "    Then I should see the dashboard\n"
            ),
            "commands": ["docker compose run app mvn test"],
            "snapshot_step_definition_file": {
                "name": "LoginSteps.java",
                "abs_path": "/very/private/workdir/src/test/java/com/example/LoginSteps.java",
                "content": (
                    "package com.example.steps;\n\n"
                    "public class LoginSteps {\n}\n"
                ),
            },
            "step_definitions_files": [],
            "system_code_files": [
                {
                    "path": "src/main/java/com/example/service/AuthService.java",
                    "content": (
                        "package com.example.service;\n\n"
                        "public class AuthService {\n"
                        "  public boolean login(String username, String password) {\n"
                        "    return true;\n"
                        "  }\n"
                        "}\n"
                    ),
                }
            ],
        }

        prompt = render_prompt(
            entry,
            get_prompt_templates_for_language("java")["zero_shot"],
        )

        self.assertIn("# Template file:", prompt)
        self.assertIn("public class LoginSteps {}", prompt)
        self.assertNotIn("/very/private/workdir", prompt)
        self.assertNotIn("docker compose", prompt.lower())
        self.assertNotIn("docker-compose", prompt.lower())
        self.assertTrue(prompt.startswith("You are an expert software developer"))
        self.assertIn("# Project context:", prompt)
        self.assertIn("# Relevant project code excerpts:", prompt)
        self.assertEqual(prompt.count("# Relevant project code excerpts:"), 1)
        self.assertNotIn("Relevant project symbols:", prompt)
        self.assertIn("# Template file:", prompt)
        self.assertIn("# Output:", prompt)
        self.assertIn("// File: AuthService.java", prompt)
        self.assertNotIn("src/main/java/com/example/service/AuthService.java", prompt)
        self.assertNotIn("### Import Guidance", prompt)
        self.assertNotIn("Import/library hints:", prompt)
        self.assertNotIn("Target runtime result:", prompt)
        self.assertNotIn("Task context:", prompt)
        self.assertNotIn("Strict step coverage target:", prompt)
        self.assertNotIn("Runtime reliability target:", prompt)

    def test_render_prompt_filters_project_context_to_target_language(self) -> None:
        entry = {
            "language": "javascript",
            "feature_content": (
                "Feature: Login\n\n"
                "  Scenario: successful login\n"
                "    Given the API is running\n"
                "    When I login with valid credentials\n"
                "    Then I should see the dashboard\n"
            ),
            "commands": ["npm test", "bundle exec cucumber", "mvn test"],
            "snapshot_step_definition_file": {
                "name": "login.steps.js",
                "abs_path": "/very/private/workdir/features/step_definitions/login.steps.js",
                "content": "const { Given } = require('@cucumber/cucumber');\n",
            },
            "step_definitions_files": [],
            "system_code_files": [
                {
                    "path": "src/services/AuthService.js",
                    "content": (
                        "class AuthService {\n"
                        "  async login(username, password) {\n"
                        "    return { username };\n"
                        "  }\n"
                        "}\n"
                        "module.exports = { AuthService };\n"
                    ),
                },
                {
                    "path": "src/main/java/com/example/AuthService.java",
                    "content": (
                        "package com.example;\n"
                        "public class AuthService {}\n"
                    ),
                },
                {
                    "path": "lib/auth_service.rb",
                    "content": (
                        "class AuthService\n"
                        "end\n"
                    ),
                },
            ],
        }

        prompt = render_prompt(
            entry,
            get_prompt_templates_for_language("javascript", entry)["zero_shot"],
        )

        self.assertIn("// File: AuthService.js", prompt)
        self.assertNotIn("// File: AuthService.java", prompt)
        self.assertNotIn("// File: auth_service.rb", prompt)
        self.assertIn("Detected test/tool commands: cucumber, npm", prompt)
        self.assertNotIn("mvn", prompt)
        self.assertNotIn("bundle", prompt)
        self.assertNotIn("Java imports/annotations", prompt)
        self.assertNotIn("Ruby DSL/gems", prompt)

    def test_multi_file_guidance_for_already_covered_patterns_is_explicit(self) -> None:
        feature_content = (
            "Feature: Login\n\n"
            "  Scenario: successful login\n"
            "    Given I am logged in\n"
            "    Then I should see the dashboard\n"
        )
        step_definitions_files = [
            {
                "path": "features/step_definitions/current_steps.rb",
                "content": "Given('I am logged in') do\nend\n",
            },
            {
                "path": "features/step_definitions/neighbor_steps.rb",
                "content": "Then('I should see the dashboard') do\nend\n",
            },
        ]

        guidance = build_multi_file_guidance_prompt(
            step_definitions_files,
            "features/step_definitions/current_steps.rb",
            feature_content,
            "ruby",
        )

        self.assertIn('Patterns listed under "already covered" must be omitted entirely from this file; do not output even an empty block for them.', guidance)


if __name__ == "__main__":
    unittest.main()
