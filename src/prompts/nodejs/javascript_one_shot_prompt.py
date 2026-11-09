from prompts.base_templates import build_one_shot_intro


def build_javascript_one_shot_prompt():
    return build_one_shot_intro("javascript", "JavaScript")


JAVASCRIPT_ONE_SHOT_PROMPT = build_javascript_one_shot_prompt()
