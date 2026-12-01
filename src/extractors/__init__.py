"""可扩展文本提取引擎入口。

提供默认注册表工厂 :func:`create_default_registry`，预注册 ``.twee`` 与 ``.js`` 提取器；
支持外部按需追加自定义 :class:`FileRule` 或注册新的文件格式提取器。
"""

from __future__ import annotations

from .base import (
    BaseExtractor,
    BlockRange,
    ExtractedLine,
    ExtractorRegistry,
    FileRule,
    build_extracted_lines,
    is_json_kv_line,
    is_only_marks,
    normalize_game_relative_path,
)
from .javascript import JavaScriptExtractor, JSLineLexInfo, lex_javascript_lines
from .rules import DEFAULT_JS_RULES, DEFAULT_TWEE_RULES
from .twee import (
    RE_SET_RUN_MACRO,
    TweeExtractor,
    has_translatable_widget_or_tag,
    is_only_widgets,
    is_translatable_set_or_run_line,
    is_twee_comment,
    is_twee_passage_header,
)


def create_default_registry(
    *,
    extra_twee_rules: list[FileRule] | None = None,
    extra_js_rules: list[FileRule] | None = None,
) -> ExtractorRegistry:
    """创建包含默认 Twee 与 JS 规则的提取器注册表。"""
    js_rules = [*DEFAULT_JS_RULES, *(extra_js_rules or [])]
    twee_rules = [*DEFAULT_TWEE_RULES, *(extra_twee_rules or [])]

    js_extractor = JavaScriptExtractor(rules=js_rules)
    twee_extractor = TweeExtractor(rules=twee_rules, js_extractor=js_extractor)

    registry = ExtractorRegistry()
    registry.register(twee_extractor)
    registry.register(js_extractor)
    return registry


__all__ = [
    "BaseExtractor",
    "BlockRange",
    "DEFAULT_JS_RULES",
    "DEFAULT_TWEE_RULES",
    "ExtractedLine",
    "ExtractorRegistry",
    "FileRule",
    "JSLineLexInfo",
    "JavaScriptExtractor",
    "RE_SET_RUN_MACRO",
    "TweeExtractor",
    "build_extracted_lines",
    "create_default_registry",
    "has_translatable_widget_or_tag",
    "is_json_kv_line",
    "is_only_marks",
    "is_only_widgets",
    "is_translatable_set_or_run_line",
    "is_twee_comment",
    "is_twee_passage_header",
    "lex_javascript_lines",
    "normalize_game_relative_path",
]
