from prompts.base_templates import build_one_shot_intro


def build_typescript_one_shot_prompt():
    return build_one_shot_intro("typescript", "TypeScript")


TYPESCRIPT_ONE_SHOT_PROMPT = build_typescript_one_shot_prompt()
