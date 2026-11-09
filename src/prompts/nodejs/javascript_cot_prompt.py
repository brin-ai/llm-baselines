from prompts.base_templates import build_cot_structure


def build_javascript_cot_prompt():
    return build_cot_structure("javascript", "JavaScript")


JAVASCRIPT_COT_PROMPT = build_javascript_cot_prompt()
