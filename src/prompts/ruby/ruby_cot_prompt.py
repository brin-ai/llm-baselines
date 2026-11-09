from prompts.base_templates import build_cot_structure


def build_ruby_cot_prompt():
    return build_cot_structure("ruby", "Ruby")


RUBY_COT_PROMPT = build_ruby_cot_prompt()
