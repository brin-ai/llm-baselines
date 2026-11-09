from prompts.base_templates import build_zero_shot_structure


def build_ruby_zero_shot_prompt():
    return build_zero_shot_structure("ruby", "Ruby")


RUBY_ZERO_SHOT_PROMPT = build_ruby_zero_shot_prompt()
