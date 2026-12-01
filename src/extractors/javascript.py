"""语法感知 JavaScript 文本提取器。

采用轻量级逐字符词法扫描器（准确追踪块注释 ``/* ... */``、行注释 ``//``、
单双引号字符串以及跨行模板字符串 `` `...` ``），结合通用翻译上下文判定与
声明式 :class:`FileRule` 规则集，替代原先按文件名逐一硬编码的做法。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .base import BaseExtractor, FileRule, is_only_marks

# 常见包含玩家可见文本的 JS 关键字 / API / 属性上下文
JS_TRANSLATABLE_CONTEXT_TOKENS: tuple[str, ...] = (
    # UI / DOM / SugarCube 渲染与拼接
    "sWikifier(",
    "Wikifier.wikifyEval",
    "fragment.append(",
    "resultArray.push(",
    "reasons.push(",
    "wordList.push(",
    "Template.add(",
    "either(",
    "element(",
    "span(",
    "createElement(",
    "textContent",
    "innerHTML",
    "innerText",
    "outerHTML",
    "statChange",
    "prompt(",
    "confirm(",
    "addfemininityfromfactor(",
    "CombatEditor.create",
    "CombatEditor.Create",
    "formatList(",
    ".html(",
    # 游戏内常见文本输出变量与对象字段
    "T.text_output",
    "result.text",
    "result.options.push",
    "altText.",
    "sentence +=",
    "itemText",
    "newItemProperties",
    "formattedDate",
    "ordinalSuffixOf",
    "versionName:",
    "displayName:",
    "textMap:",
    "strings:",
    "name:",
    "name :",
    "name_cap:",
    "nameCap:",
    "namecap:",
    "name_simple:",
    "description:",
    "desc:",
    "title:",
    "hint:",
    "hint :",
    "text:",
    "text :",
    "text_only:",
    "message:",
    "onTakeMessage:",
    "warning_label:",
    "plural",
    "singular",
    "category",
    "ingredients",
    "altDamage:",
    "pattern_options:",
    "link: [",
    "today:",
    "missing:",
    "missing :",
    "fail:",
    "Description",
    "Output",
    # HTML / SugarCube 内嵌片段
    "<span",
    "<option",
    "<button",
    "<abbr>",
    "<h3>",
    "<br>",
    "<a ",
    "</a>",
    "</div>",
    "<<link `",
    "<<swarminit",
    # 常见逻辑判断/赋值中的文案上下文
    ".replace(/[^a-zA-Z",
    '.join(" and ")',
    "setup.loveAlias",
    "const options",
    "const monthNames",
    "const daysOfWeek",
    "const breastSizes",
    "const breastdesc",
    "const breastsdesc",
    "const sizeList",
    "const wordList",
    "const itemStatus",
    "const itemName",
    "const output = month",
    "DescList",
    "descList",
    "breastdesc =",
    "breastsdesc =",
    "fullDescription =",
    ".name =",
    ".name;",
    "item.name",
    "item.type",
    "toy1.name",
    "targetName",
    "nextDate",
    "ampm = hour",
    "School term ",
    "Degrees of Lewdity.",
    "Pregnant Looking Belly",
    "playerAwareTheyArePregnant()",
    "zh-CN",
)

# 纯空字符串或 br() 的 append 调用（注意保留 fragment.append(" ") 以便中文译者去除英文空格）
JS_TRIVIAL_APPEND_RE = re.compile(
    r"""^\s*fragment\.append\(\s*(?:''|""|``|br\(\))\s*\)\s*;?\s*$"""
)

# 三元表达式分支字符串，如 ? "foo" 或 : 'bar' 或行内 ? "a" : "b"
JS_TERNARY_STRING_RE = re.compile(r"""^\s*[?:]\s*["'`]|\?\s*["'`][^"'`]*["'`]\s*:\s*["'`]""")

# return 字符串字面量
JS_RETURN_STRING_RE = re.compile(r"""\breturn\s+["'`]""")

# 独立字符串数组元素行或字符串元组行，如 "apple", 或 ["orgasm", "Hedonist", "Orgasm Addict"],
JS_ARRAY_STRING_ITEM_RE = re.compile(r"""^\s*(?:\[\s*)?["'`].*["'`]\s*\]?\s*,?\s*$""")

# 多行块容器起点（如 return [, ingredients: [, resultArray.push(, fragment.append(, sWikifier(, element(, either(）
JS_MULTILINE_TEXT_BLOCKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sWikifier(", (");",)),
    ("fragment.append(", (");",)),
    ("resultArray.push(", (");",)),
    ("element(", (");",)),
    ("either(", (")", ");", "),")),
    ("return [", (".random();", ".random()", "];")),
    ("ingredients: [", ("],", "]")),
    ("strings: [", ("],", "]")),
    ("textMap: {", ("},", "}")),
)


@dataclass(slots=True)
class JSLineLexInfo:
    """单行 JavaScript 词法分析摘要。"""

    raw: str  # 原始整行（含缩进与换行）
    stripped: str  # 去除首尾空白后的整行
    code: str  # 剥离块注释与行注释后的有效代码片段
    has_string: bool  # 本行是否包含任意引号/模板字符串
    has_nonempty_string: bool  # 本行是否包含非空（含非空白字符）的字符串字面量
    in_multiline_template: bool  # 本行是否位于跨行反引号模板字符串（`...`）内部或边界
    is_pure_comment: bool  # 本行是否完全由注释构成（如 JSDoc 注释行，绝不应提取）


def lex_javascript_lines(lines: list[str]) -> list[JSLineLexInfo]:
    """对 JS 源码逐行做轻量词法扫描，正确识别注释与跨行模板字符串。

    相比传统按行正则匹配的优点：
    1. 跨行 ``/* ... */`` 块注释与 JSDoc 中的伪代码/关键词不会被误识别为待翻译文本；
    2. 跨行反引号模板字符串 `` `...` `` 内的多行 HTML 片段会自动带上 ``in_multiline_template=True``，
       无需为每个文件手写 ``inner_html_flag`` 状态位。
    """
    results: list[JSLineLexInfo] = []
    # 跨行持久状态：仅块注释与反引号模板字符串允许跨行延续（普通单/双引号在单行内闭合）
    in_block_comment = False
    in_template = False

    for raw_line in lines:
        stripped = raw_line.strip()
        started_in_template = in_template
        code_chars: list[str] = []
        has_string = False
        has_nonempty_string = False

        i = 0
        n = len(raw_line)
        in_quote: str | None = None  # 当前所处的单行引号类型：' 或 "
        current_str_len = 0

        while i < n:
            ch = raw_line[i]
            nxt = raw_line[i + 1] if i + 1 < n else ""

            # 状态 A：位于 /* ... */ 块注释内，忽略所有内容直至遇到闭合符 */
            if in_block_comment:
                if ch == "*" and nxt == "/":
                    in_block_comment = False
                    i += 2
                    continue
                i += 1
                continue

            # 状态 B：位于跨行反引号模板字符串 `...` 内，保留字符并处理转义符 \`
            if in_template:
                has_string = True
                code_chars.append(ch)
                if ch == "\\" and i + 1 < n:
                    code_chars.append(nxt)
                    current_str_len += 2
                    i += 2
                    continue
                if ch == "`":
                    in_template = False
                    if current_str_len > 0:
                        has_nonempty_string = True
                    current_str_len = 0
                elif not ch.isspace():
                    current_str_len += 1
                    has_nonempty_string = True
                i += 1
                continue

            # 状态 C：位于单引号或双引号字符串内，原样保留并跳过转义引号
            if in_quote is not None:
                code_chars.append(ch)
                if ch == "\\" and i + 1 < n:
                    code_chars.append(nxt)
                    current_str_len += 2
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                    if current_str_len > 0:
                        has_nonempty_string = True
                    current_str_len = 0
                elif not ch.isspace():
                    current_str_len += 1
                i += 1
                continue

            # 状态 D：常规代码态——识别注释起点或字符串起点
            if ch == "/" and nxt == "/":
                # 命中行注释 //，本行剩余部分全部丢弃
                break
            if ch == "/" and nxt == "*":
                in_block_comment = True
                i += 2
                continue
            if ch in ("'", '"'):
                in_quote = ch
                has_string = True
                current_str_len = 0
                code_chars.append(ch)
                i += 1
                continue
            if ch == "`":
                in_template = True
                has_string = True
                current_str_len = 0
                code_chars.append(ch)
                i += 1
                continue

            code_chars.append(ch)
            i += 1

        code = "".join(code_chars).strip()
        # 本行原本非空、剥离注释后为空且不在模板字符串内 => 判定为纯注释行
        is_pure_comment = bool(stripped) and not code and not started_in_template
        results.append(
            JSLineLexInfo(
                raw=raw_line,
                stripped=stripped,
                code=code,
                has_string=has_string,
                has_nonempty_string=has_nonempty_string,
                in_multiline_template=started_in_template or in_template,
                is_pure_comment=is_pure_comment,
            )
        )

    return results


class JavaScriptExtractor(BaseExtractor):
    """通用 JavaScript 可翻译行提取器。"""

    supported_suffixes = (".js",)
    track_passages = False

    def __init__(self, rules: list[FileRule] | None = None) -> None:
        super().__init__(rules)

    def extract_mask(self, lines: list[str], filepath: Path) -> list[bool]:
        matched_rules = self.match_rules(filepath)
        if any(r.mode == "skip" for r in matched_rules):
            return [False] * len(lines)

        lexed = lex_javascript_lines(lines)

        only_rules = [r for r in matched_rules if r.mode == "only"]
        if only_rules:
            mask = [False] * len(lines)
            for rule in only_rules:
                inc = rule.evaluate_include(lines)
                exc = rule.evaluate_exclude(lines)
                for idx in range(len(lines)):
                    if inc[idx] and not exc[idx] and not lexed[idx].is_pure_comment:
                        mask[idx] = True
            return mask

        # 通用语法感知提取
        mask = self._extract_generic(lexed)

        # 叠加 extend 类型的声明式规则
        for rule in matched_rules:
            if rule.mode != "extend":
                continue
            inc = rule.evaluate_include(lines)
            exc = rule.evaluate_exclude(lines)
            for idx in range(len(lines)):
                if inc[idx] and not lexed[idx].is_pure_comment:
                    mask[idx] = True
                if exc[idx]:
                    mask[idx] = False
        return mask

    def _extract_generic(self, lexed: list[JSLineLexInfo]) -> list[bool]:
        results: list[bool] = []
        active_block_ends: tuple[str, ...] | None = None
        next_line_value_flag = False

        for info in lexed:
            code = info.code
            if not info.stripped or info.is_pure_comment or not code:
                results.append(False)
                continue

            # 前一行是形如 `description:` 的折行属性键
            if next_line_value_flag:
                next_line_value_flag = False
                results.append(info.has_nonempty_string or not is_only_marks(code))
                continue

            # 处于多行文本数组/调用块中（如 sWikifier(..., fragment.append(..., return [...]）
            if active_block_ends is not None:
                if any(code == end or code.endswith(end) for end in active_block_ends):
                    active_block_ends = None
                    results.append(info.has_nonempty_string and not is_only_marks(code))
                    continue
                if is_only_marks(code) or code in {
                    "Wikifier.wikifyEval(",
                    "span(",
                    "altText.selectedToy",
                    "altText.toys =",
                }:
                    results.append(False)
                    continue
                results.append(True)
                continue

            # 检测是否进入多行文本块
            entered_block = False
            for start_marker, end_markers in JS_MULTILINE_TEXT_BLOCKS:
                if code == start_marker or (
                    code.startswith(start_marker)
                    and not any(code.endswith(em) for em in end_markers)
                    and ")" not in code[len(start_marker) :]
                ):
                    active_block_ends = end_markers
                    entered_block = True
                    # 块首行本身包含字符串内容或属于特定块起点时也保留
                    results.append(
                        start_marker in {"ingredients: [", "either("}
                        or info.has_nonempty_string
                    )
                    break
            if entered_block:
                continue

            # 跨行模板字符串内部：只要有可读内容就提取
            if info.in_multiline_template:
                if is_only_marks(code):
                    results.append(False)
                else:
                    results.append(True)
                continue

            # 忽略空 append
            if JS_TRIVIAL_APPEND_RE.match(code):
                results.append(False)
                continue

            # 折行属性定义或 DOM 文本赋值（例如 `description:` 或 `.outerHTML =` 独占一行，值在下一行）
            if any(
                code.endswith(f"{k}:")
                for k in ("name", "description", "onTakeMessage", "warning_label", "text", "hint")
            ):
                next_line_value_flag = True
                results.append(False)
                continue
            if any(
                code.endswith(f"{k} =")
                for k in ("outerHTML", "innerHTML", "innerText", "textContent")
            ):
                next_line_value_flag = True
                results.append(True)
                continue

            # 命中显式可翻译上下文
            if any(token in code for token in JS_TRANSLATABLE_CONTEXT_TOKENS):
                results.append(True)
                continue

            # return "..." / 三元分支 ? "..." / : "..."
            if JS_RETURN_STRING_RE.search(code) or JS_TERNARY_STRING_RE.search(code):
                results.append(True)
                continue

            # 字符串字面量数组元素行（如多行文本表）
            if info.has_nonempty_string and JS_ARRAY_STRING_ITEM_RE.match(code):
                results.append(True)
                continue

            results.append(False)

        return results


__all__ = ["JSLineLexInfo", "JavaScriptExtractor", "lex_javascript_lines"]
