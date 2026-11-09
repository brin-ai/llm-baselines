from prompts.base_templates import build_zero_shot_structure


def build_typescript_zero_shot_prompt():
    return build_zero_shot_structure("typescript", "TypeScript")


TYPESCRIPT_ZERO_SHOT_PROMPT = build_typescript_zero_shot_prompt()
