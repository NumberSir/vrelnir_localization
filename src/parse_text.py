"""向后兼容文本提取导出层。

旧版硬编码 ``ParseTextTwee`` / ``ParseTextJS`` 已重构为 :mod:`src.extractors` 中的
语法感知提取引擎与声明式规则系统。本模块提供兼容类包装，确保既有测试与脚本可直接工作。
"""

from __future__ import annotations

from pathlib import Path

from .extractors import (
    DEFAULT_JS_RULES,
    DEFAULT_TWEE_RULES,
    JavaScriptExtractor,
    TweeExtractor,
    is_json_kv_line,
    is_only_marks,
    is_only_widgets,
    is_translatable_set_or_run_line,
    is_twee_comment,
    is_twee_passage_header,
)


class ParseTextTwee:
    """兼容旧版 ``ParseTextTwee(lines, filepath)`` 接口的薄封装。"""

    def __init__(self, lines: list[str], filepath: Path) -> None:
        self._lines = lines
        self._filepath = Path(filepath)
        self._extractor = TweeExtractor(rules=list(DEFAULT_TWEE_RULES))
        self._set_run_bool_list: list[bool] = []

    def pre_parse_set_run(self, debug: bool = False) -> list[bool]:
        """在内存中直接扫描当前文件的 ``<<set>>``/``<<run>>`` 行（不再依赖外部脏缓存）。"""
        self._set_run_bool_list = [
            is_translatable_set_or_run_line(line.strip()) for line in self._lines
        ]
        if debug:
            for idx, flag in enumerate(self._set_run_bool_list):
                if flag:
                    print(f"{idx + 1}: {self._lines[idx].rstrip()}")
        return self._set_run_bool_list

    @property
    def pre_bool_list(self) -> list[bool]:
        return self._set_run_bool_list

    def parse(self) -> list[bool]:
        return self._extractor.extract_mask(self._lines, self._filepath)

    @staticmethod
    def is_comment(line: str) -> bool:
        return is_twee_comment(line)

    @staticmethod
    def is_json_line(line: str) -> bool:
        return is_json_kv_line(line)

    @staticmethod
    def is_only_marks(line: str) -> bool:
        return is_only_marks(line)

    @staticmethod
    def is_event(line: str) -> bool:
        return is_twee_passage_header(line)

    @staticmethod
    def is_only_widgets(line: str) -> bool:
        return is_only_widgets(line)


class ParseTextJS:
    """兼容旧版 ``ParseTextJS(lines, filepath)`` 接口的薄封装。"""

    def __init__(self, lines: list[str], filepath: Path) -> None:
        self._lines = lines
        self._filepath = Path(filepath)
        self._extractor = JavaScriptExtractor(rules=list(DEFAULT_JS_RULES))

    def parse(self) -> list[bool]:
        return self._extractor.extract_mask(self._lines, self._filepath)

    @staticmethod
    def is_json_line(line: str) -> bool:
        return is_json_kv_line(line)

    @staticmethod
    def is_only_marks(line: str) -> bool:
        return is_only_marks(line)

    @staticmethod
    def is_only_widgets(line: str) -> bool:
        return is_only_widgets(line)


__all__ = ["ParseTextJS", "ParseTextTwee"]
