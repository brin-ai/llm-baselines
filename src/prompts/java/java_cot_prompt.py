from prompts.base_templates import build_cot_structure


def build_java_cot_prompt():
    return build_cot_structure("java", "Java")


JAVA_COT_PROMPT = build_java_cot_prompt()
