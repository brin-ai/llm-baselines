from prompts.base_templates import build_one_shot_intro


def build_java_one_shot_prompt():
    return build_one_shot_intro("java", "Java")


JAVA_ONE_SHOT_PROMPT = build_java_one_shot_prompt()
