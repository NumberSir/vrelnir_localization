"""文本提取引擎核心抽象、规则模型与注册表。

提供与具体文件格式解耦的接口与数据结构：
- :class:`ExtractedLine`：单条提取结果（含行号、原文、所属 Passage、字符偏移 ``pos``）；
- :class:`FileRule`：基于相对路径 glob 匹配的声明式文件级规则；
- :class:`BaseExtractor`：提取器抽象基类；
- :class:`ExtractorRegistry`：按文件后缀分发提取器的可扩展注册表。
"""

from __future__ import annotations

import fnmatch
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# 判断字符串中是否存在任意英文字母或数字（用于过滤仅含符号/缩进的无效行）
RE_ALNUM = re.compile(r"[A-Za-z0-9]")
# 粗略识别形如 `key: value,` 的纯对象键值属性行（用于区分数据字段与剧情文本）
RE_JSON_KV = re.compile(r'^[\w"]*\s*:\s*[ `\'/\$\.\w":,\|\(\)\{\}\[\]]+,*$')


@dataclass(frozen=True, slots=True)
class BlockRange:
    """声明文件中需要按起止标记提取的区间。

    常见于纯数据表文件（如 ``ez-thesaurus.twee`` 的词库数组、``color-namer.js`` 的颜色映射对象）。
    """

    start: str  # 区间起始行匹配文本
    end: str  # 区间结束行匹配文本
    include_boundaries: bool = False  # 起止行本身是否也纳入提取结果
    match_mode: Literal["equals", "startswith", "contains"] = "equals"  # 起止行匹配方式

    def matches_start(self, line: str) -> bool:
        """判断去空白后的单行是否命中区间起点。"""
        return _match_text(line, self.start, self.match_mode)

    def matches_end(self, line: str) -> bool:
        """判断去空白后的单行是否命中区间终点。"""
        return _match_text(line, self.end, self.match_mode)


def _match_text(line: str, needle: str, mode: Literal["equals", "startswith", "contains"]) -> bool:
    if mode == "equals":
        return line == needle
    if mode == "startswith":
        return line.startswith(needle)
    return needle in line


@dataclass(frozen=True, slots=True)
class FileRule:
    """面向特定路径模式的声明式提取规则。

    Attributes:
        pattern: 相对于 ``game/`` 目录的 POSIX 风格 glob 模式，例如
            ``"base-clothing/clothing-*.js"`` 或 ``"base-system/persistent-npcs.twee"``。
        mode:
            - ``"extend"``：在通用语法提取器的基础上叠加增补/排除规则（默认）；
            - ``"only"``：仅提取命中本规则白名单条件的行（适合纯数据定义文件）；
            - ``"skip"``：跳过整个文件。
        include_contains: 包含任一子串即视为可提取行。
        include_prefixes: 以任一前缀开头即视为可提取行。
        include_regexes: 命中任一正则即视为可提取行。
        exclude_contains: 包含任一子串即排除。
        exclude_regexes: 命中任一正则即排除。
        block_ranges: 区间提取规则（起止行之间全部提取）。
        include_set_run_macros: Twee 提取器是否启用内置 ``<<set>>``/``<<run>>`` 扫描。
        description: 规则用途说明，便于后续维护者理解背景。
    """

    pattern: str
    mode: Literal["extend", "only", "skip"] = "extend"
    include_contains: tuple[str, ...] = ()
    include_prefixes: tuple[str, ...] = ()
    include_regexes: tuple[str, ...] = ()
    exclude_contains: tuple[str, ...] = ()
    exclude_regexes: tuple[str, ...] = ()
    block_ranges: tuple[BlockRange, ...] = ()
    include_set_run_macros: bool = True
    description: str = ""

    def matches_path(self, rel_posix_path: str) -> bool:
        """判断相对路径是否命中本规则的 glob 模式。

        同时尝试三种匹配方式，增强对 DoL 上游目录重组的抗性：
        1. 完整相对路径匹配（如 ``base-clothing/clothing-*.js``）；
        2. 后缀子路径匹配（如 ``external/color-namer.js`` 也能命中 ``03-JavaScript/external/color-namer.js``）；
        3. 纯文件名匹配（如 ``*.min.js``）。
        """
        return (
            fnmatch.fnmatch(rel_posix_path, self.pattern)
            or fnmatch.fnmatch(rel_posix_path, f"*/{self.pattern}")
            or fnmatch.fnmatch(Path(rel_posix_path).name, self.pattern)
        )

    def evaluate_include(self, lines: list[str]) -> list[bool]:
        """计算单条规则在 ``lines`` 上的白名单命中掩码（区间 + 前缀 + 子串 + 正则取并集）。"""
        compiled_regexes = [re.compile(pat) for pat in self.include_regexes]
        # 为每条 block_range 独立维护当前是否位于区间内的状态位
        in_ranges = [False] * len(self.block_ranges)
        mask: list[bool] = []

        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                mask.append(False)
                continue

            hit = False
            # 先推进所有区间状态机（即使某条已命中，也要更新其他区间的开闭状态）
            for idx, br in enumerate(self.block_ranges):
                if not in_ranges[idx] and br.matches_start(line):
                    in_ranges[idx] = True
                    if br.include_boundaries:
                        hit = True
                elif in_ranges[idx] and br.matches_end(line):
                    in_ranges[idx] = False
                    if br.include_boundaries:
                        hit = True
                elif in_ranges[idx]:
                    hit = True

            # 再按开销由低到高依次检查前缀、子串与正则表达式
            if not hit and self.include_prefixes and any(line.startswith(p) for p in self.include_prefixes):
                hit = True
            if not hit and self.include_contains and any(sub in line for sub in self.include_contains):
                hit = True
            if not hit and compiled_regexes and any(rx.search(line) for rx in compiled_regexes):
                hit = True

            mask.append(hit)
        return mask

    def evaluate_exclude(self, lines: list[str]) -> list[bool]:
        """计算单条规则在 ``lines`` 上的排除掩码。"""
        if not self.exclude_contains and not self.exclude_regexes:
            return [False] * len(lines)
        compiled_regexes = [re.compile(pat) for pat in self.exclude_regexes]
        mask: list[bool] = []
        for raw_line in lines:
            line = raw_line.strip()
            excluded = False
            if line:
                if self.exclude_contains and any(sub in line for sub in self.exclude_contains):
                    excluded = True
                elif compiled_regexes and any(rx.search(line) for rx in compiled_regexes):
                    excluded = True
            mask.append(excluded)
        return mask


@dataclass(slots=True)
class ExtractedLine:
    """单条已提取的待翻译文本记录。"""

    line_number: int  # 1-based 行号
    text: str  # 去除首尾空白后的单行原文
    passage: str | None  # 所属 Twee Passage 名称（JS 等非 Twee 文件为 None）
    pos: int  # 相对 Passage 正文起始（Twee）或文件起始（JS）的字符偏移


def normalize_game_relative_path(filepath: Path) -> str:
    """将文件路径规整为相对于 ``game/`` 的 POSIX 路径，便于跨平台规则匹配。"""
    posix = filepath.as_posix()
    marker = "/game/"
    if marker in posix:
        return posix.split(marker, 1)[1]
    return posix.lstrip("/")


def is_only_marks(line: str) -> bool:
    """判断行内容是否仅包含标点符号、空白等非字母数字字符。"""
    return RE_ALNUM.search(line) is None


def is_json_kv_line(line: str) -> bool:
    """判断行内容是否形如普通对象键值属性 ``key: value``。"""
    return RE_JSON_KV.match(line) is not None


def build_extracted_lines(
    lines: list[str],
    mask: list[bool],
    *,
    track_passages: bool = False,
) -> list[ExtractedLine]:
    """根据布尔掩码构建带 ``passage`` 与精准字符偏移 ``pos`` 的提取结果列表。

    ``pos`` 计算口径与 DoL-I18n-Mod 保持完全一致：
    - 对 ``.twee`` 文件：记录行首首个非空白字符距离当前 Passage 正文起始（``::`` 行之后）的字符偏移；
    - 对 ``.js`` 等非 Twee 文件：记录行首首个非空白字符距离文件开头的字符偏移。
    """
    results: list[ExtractedLine] = []
    passage_name: str | None = None
    # pos_relative 为当前行相对最近一个 Passage 标题行（`:: ...`）之后的累计字符偏移；
    # 在首个 `::` 出现之前（或非 Twee 文件中）为 None，此时回退使用全局偏移 pos_global。
    pos_relative: int | None = None
    pos_global = 0

    for idx, line in enumerate(lines):
        # 解析 Twee Passage 标题行，形如 `:: Passage Name [widget nobr]`
        if track_passages and line.startswith("::"):
            pos_relative = 0
            header = line.lstrip(":: ")
            # 去掉方括号内的标签列表，仅保留纯 Passage 名称作为 DoL-I18n-Mod 的 `pN`
            if "[" in header:
                passage_name = header.split("[", 1)[0].strip()
            else:
                passage_name = header.strip()

        if idx < len(mask) and mask[idx]:
            stripped = line.strip()
            if stripped:
                # 计入行首缩进（\t / 空格），使 pos 精确指向原文首字符位置
                pos_start = len(line) - len(line.lstrip())
                pos_value = (
                    pos_relative + pos_start
                    if pos_relative is not None
                    else pos_global + pos_start
                )
                results.append(
                    ExtractedLine(
                        line_number=idx + 1,
                        text=stripped,
                        passage=passage_name,
                        pos=pos_value,
                    )
                )

        # Passage 标题行本身不计入正文偏移，其余每行按原始长度（含换行符）累加
        if pos_relative is not None and not line.startswith("::"):
            pos_relative += len(line)
        pos_global += len(line)

    return results


class BaseExtractor(ABC):
    """文本提取器抽象基类。"""

    supported_suffixes: tuple[str, ...] = ()
    track_passages: bool = False

    def __init__(self, rules: list[FileRule] | None = None) -> None:
        self._rules: list[FileRule] = list(rules) if rules else []

    def add_rule(self, rule: FileRule) -> None:
        """动态追加一条文件级声明式规则。"""
        self._rules.append(rule)

    def match_rules(self, filepath: Path) -> list[FileRule]:
        """查找命中当前文件路径的所有规则。"""
        rel_path = normalize_game_relative_path(filepath)
        return [rule for rule in self._rules if rule.matches_path(rel_path)]

    @abstractmethod
    def extract_mask(self, lines: list[str], filepath: Path) -> list[bool]:
        """返回与 ``lines`` 等长的布尔列表，标记每行是否需要提取。"""

    def extract_entries(self, lines: list[str], filepath: Path) -> list[ExtractedLine]:
        """提取文件中所有待翻译条目，并附带 ``passage`` 与 ``pos`` 定位信息。"""
        mask = self.extract_mask(lines, filepath)
        return build_extracted_lines(lines, mask, track_passages=self.track_passages)


@dataclass
class ExtractorRegistry:
    """按文件扩展名管理提取器的注册表，方便扩展新文件类型。"""

    _extractors: dict[str, BaseExtractor] = field(default_factory=dict)

    def register(self, extractor: BaseExtractor, suffixes: tuple[str, ...] | None = None) -> None:
        targets = suffixes or extractor.supported_suffixes
        for suffix in targets:
            self._extractors[suffix.lower()] = extractor

    def get(self, filepath: Path) -> BaseExtractor | None:
        return self._extractors.get(filepath.suffix.lower())

    def supports(self, filepath: Path) -> bool:
        return filepath.suffix.lower() in self._extractors

    @property
    def supported_suffixes(self) -> tuple[str, ...]:
        return tuple(sorted(self._extractors.keys()))


__all__ = [
    "BaseExtractor",
    "BlockRange",
    "ExtractedLine",
    "ExtractorRegistry",
    "FileRule",
    "build_extracted_lines",
    "is_json_kv_line",
    "is_only_marks",
    "normalize_game_relative_path",
]
