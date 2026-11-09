from prompts.base_templates import build_zero_shot_structure


def build_javascript_zero_shot_prompt():
    return build_zero_shot_structure("javascript", "JavaScript")


JAVASCRIPT_ZERO_SHOT_PROMPT = build_javascript_zero_shot_prompt()
