from prompts.base_templates import build_cot_structure


def build_typescript_cot_prompt():
    return build_cot_structure("typescript", "TypeScript")


TYPESCRIPT_COT_PROMPT = build_typescript_cot_prompt()
