from prompts.base_templates import build_one_shot_intro


def build_ruby_one_shot_prompt():
    return build_one_shot_intro("ruby", "Ruby")


RUBY_ONE_SHOT_PROMPT = build_ruby_one_shot_prompt()
