import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from prompts.prompt_selector import get_prompt_templates_for_language


class RubyPromptTests(unittest.TestCase):
    def test_all_ruby_prompts_enforce_file_header_comment_limit_and_single_quotes(self) -> None:
        prompts = get_prompt_templates_for_language("ruby")

        for prompt_name, prompt in prompts.items():
            self.assertIn(
                "Start every generated .rb file with # frozen_string_literal: true as the first line.",
                prompt,
                prompt_name,
            )
            self.assertIn(
                "Keep every generated Ruby comment line at 80 characters or fewer; wrap or shorten comments when needed.",
                prompt,
                prompt_name,
            )
            self.assertIn(
                "Prefer single-quoted Ruby strings whenever interpolation or escape sequences are not needed; write step expressions like Given('...'), not Given(\"...\").",
                prompt,
                prompt_name,
            )
            self.assertIn(
                "Start the file with # frozen_string_literal: true.",
                prompt,
                prompt_name,
            )

    def test_ruby_one_shot_example_models_the_expected_style(self) -> None:
        prompt = get_prompt_templates_for_language("ruby")["one_shot"]

        self.assertIn(
            "features/step_definitions/calculator_steps.rb\n```ruby\n# frozen_string_literal: true\n\ncalculator = nil\nresult = nil",
            prompt,
        )
        self.assertIn(
            "Given('I have the numbers {int} and {int}') do |num1, num2|\n"
            "  calculator = Calculator.new(num1, num2)\n"
            "end",
            prompt,
        )
        self.assertIn(
            "Then('the result should be {int}') do |expected|\n"
            '  raise "Expected #{expected} but got #{result}" unless result == expected\n'
            "end",
            prompt,
        )


if __name__ == "__main__":
    unittest.main()
