from prompts.base_templates import build_zero_shot_structure


def build_java_zero_shot_prompt():
    return build_zero_shot_structure("java", "Java")


JAVA_ZERO_SHOT_PROMPT = build_java_zero_shot_prompt()
