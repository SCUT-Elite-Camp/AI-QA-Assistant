from typing import Any

from agent.prompt.language import system_language_instruction
from agent.prompt.templates import ANSWER_RULES, SYSTEM_ROLE
from data_persistence.static_resources import resource


class PromptBuilder:
    def build(self, query: str, context: str = "") -> str:
        return f"""{resource('prompt.legacy.system',SYSTEM_ROLE)}

{system_language_instruction(query)}

用户问题：
{query}

检索上下文：
{context}

严格约束：
{resource('prompt.legacy.rules',ANSWER_RULES)}
"""
