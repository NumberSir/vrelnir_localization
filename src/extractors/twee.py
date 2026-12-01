"""通用 Twee3 / SugarCube2 文本提取器。

采用统一的多行块状态机 + 预编译语法正则 + 内存级 ``<<set>>``/``<<run>>`` 分析
+ 声明式 :class:`FileRule` 规则集，彻底取代旧版按目录/文件名复制粘贴 30 余个
定制解析方法与依赖外部全局缓存 ``_set_contents.json`` 的设计。
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import BaseExtractor, FileRule, is_json_kv_line, is_only_marks
from .javascript import JavaScriptExtractor

# ===== 预编译 Twee3 / SugarCube2 语法正则 =====

RE_TAG_SPAN = re.compile(r'<span.*?>["\w.\-+$]')
RE_TAG_LABEL = re.compile(r"<label>[\w\-+]|\w</label>")
RE_TAG_INPUT = re.compile(r'<input.*?value="')
RE_TAG_TD = re.compile(r"<td\s+data-label=")

RE_WIDGET_NOTE = re.compile(r'<<note\s+"')
RE_WIDGET_PRINT = re.compile(r"""<<(?:print|=|-)\s+[^<>]*["'`\w][^<>]*>>""")
RE_WIDGET_CASE = re.compile(r"""<<case\s+[^<>]*["'`\w][^<>]*>>""")
RE_WIDGET_TEXTBOX = re.compile(r'<<textbox\s+"')
RE_WIDGET_NUMBER_STEPPER = re.compile(r'<<numberStepper\s+"')
RE_WIDGET_IF_INLINE_TEXT = re.compile(r"<<if\s[^>]*>>\w")
RE_WIDGET_OPTION = re.compile(r'<<option\s+"')
RE_WIDGET_BUTTON = re.compile(r"<<button\s+")
RE_WIDGET_DIALOG = re.compile(r"<<dialog\s+")
RE_WIDGET_LINK = re.compile(r"""<<link\s*(?:\[\[|["'`_\w])""")
# 自定义区域跳转链接宏，如 <<destinationBeach "Next">> / <<destinationForest "Leave">> / <<destinationMoor "next">>
RE_WIDGET_DESTINATION = re.compile(r"""<<destination\w*\s+["'`]""")

RE_STRIP_WIDGETS = re.compile(r"<<(?:[^<>]*?|run.*?|for.*?)>>")
RE_STRIP_TAGS = re.compile(r"""<[/\s\w"=\-@$+'.]*>""")
RE_STRIP_VARS = re.compile(r"""(?:\$|_)[^_][#;\w.()\[\]"'`]*""")

# 线性时间匹配单行内完整的 <<set ...>> / <<run ...>> 宏（避免嵌套量词回溯）
RE_SET_RUN_MACRO = re.compile(r"<<(run|set)\s+((?:[^>]|\>(?!\>))+?)>>")

# 纯数值/布尔自增或计时器等确定无需翻译的 <<set>> / <<run>> 模式
RE_PURE_NON_TRANSLATABLE_SET_RUN = re.compile(
    r"""^<<(set|run)\s+(?:"""
    r"""[\$_][\w.\[\]]+\s*(?:\+\+|--)|"""
    r"""[\$_][\w.\[\]]+\s*(?:to|=|\+=|-=|\*=|/=|%=)\s*(?:-?\d+(?:\.\d+)?|true|false|null|undefined|\[\s*\]|\{\s*\})"""
    r""")\s*>>$"""
)

# 含有人类可读文本/显示属性的宏或表达式关键字
TWEE_TRANSLATABLE_KEYWORDS: tuple[str, ...] = (
    ">>.",
    '? "',
    'tooltip=',
    "confirm(",
    ".replace(/[^a-zA-Z",
    ".toUpperFirst()",
    ".toLocaleUpperFirst()",
    ".includes(_text_output)",
    "_text_output.includes",
    "$earSlime.event",
    "$earSlimeEvent",
    "$slimePoundTask",
    "$worn.",
    "fullDescription",
    "breastdesc",
    "breastsdesc",
    "penisdesc",
    "$_examine",
    "$_slaps",
    "$_thing.name",
    "$_item.name",
    "$_value2.name",
    "$_tempObjClothing",
    "notEquippedItem.name",
    "config.name",
    "<<optionsfrom ",
    "<<listbox ",
    "<<print",
    "<<= either",
    "<<- either",
    "<<case \"",
    "<<case '",
    "<<case `",
    "<<actionstentacleadvcheckbox",
    "<<wearlink_norefresh",
    "<<clothingicon",
    "<<skill_difficulty ",
    "<<insufficientStat",
    "<<insufficientQuantity",
    "<<moneyStatsTitle",
    "<<recipe_name",
    "<<pluralise",
    "<<hypnosisText",
    "<<gagged_speech",
    "<<wheeze",
    "<<gwylanCommand",
    "<<whitneyRoofRuleBreak",
    "<<startOptionsComplexityButton",
    "<<settingsTabButton",
    "<<subsectionSettingsTabButton",
    "<<takeVirginity",
    "<<takeKissVirginityNamed",
    "<<takeHandholdingVirginity",
    "<<recordSperm ",
    "<<NPCVirginityTakenByOther",
    "<<generateRole",
    "<<swarminit",
    "<<cheatBodyliquidOnPart",
    "<<mirror",
    "<<girlfriend>>?",
    "<<if $NPCList",
    "<<if ($NPCList",
    "<<if $_npc",
    "<<if _args[",
    "<<if $pubtask is",
    "<<if $_mirror is 'mirror'>>",
    "pushUnique",
    "bad.pushUnique",
    "good.pushUnique",
    "$_source.push",
    "$_arousal.push",
    "_smollertext.includes",
    ".desc.includes",
    "fullDesc.includes",
)

# 对象字面量内部常见需要翻译的键名
TWEE_OBJECT_TRANSLATABLE_KEYS: tuple[str, ...] = (
    "name:",
    "name :",
    '"name":',
    "name_cap:",
    "nameCap:",
    "nameCap\t:",
    "description:",
    "desc:",
    "hint:",
    "text:",
    "title:",
    "preText:",
    "message:",
    '"message":',
    "writing:",
    "special:",
    "sprites:",
    "plural:",
    "singular:",
    "museum:",
    "journal:",
    "journalName:",
    "stolen:",
    "recovered:",
    "motion:",
    "legs:",
    '"start"',
    '"joiner"',
    '"end"',
    "level:",
    '":"',
    '": "',
    '" : "',
)

# <<set>> / <<run>> 中即便没有引号也常涉及译文输出的变量/方法特征
SET_RUN_DISPLAY_HINTS: tuple[str, ...] = (
    ".name",
    ".fullDescription",
    ".breastdesc",
    ".breastsdesc",
    ".penisdesc",
    ".desc",
    "formatList",
    "either(",
    ".toUpperFirst",
    ".toLocaleUpperFirst",
    ".replace(",
    "_output",
    "_text_output",
    "_linePool",
    "$_output",
    "$_options",
    "$rebuy_",
    "_smoltext",
    "_targetlist",
    "_article",
    "_highestLevelCovered",
    "_clothes[",
    "_eIndextemNames",
    "_string",
    "push(",
    "pushUnique(",
    "delete(",
    "deleteAt(",
    "hcItemAdd",
)


def is_twee_comment(line: str) -> bool:
    """判断单行是否为 Twee / HTML / JS 注释。"""
    if line.startswith(("*", "*/", "-->")):
        return True
    return (line.startswith("/*") and line.endswith("*/")) or (
        line.startswith("<!--") and line.endswith("-->")
    )


def is_twee_passage_header(line: str) -> bool:
    """判断是否为 Passage 定义头（包含 ``::``）。"""
    return "::" in line


def is_only_widgets(line: str) -> bool:
    """判断一行是否仅由 SugarCube 宏 ``<<...>>``、HTML 标签 ``<...>`` 与变量构成。"""
    if "<" not in line and "$" not in line and not line.startswith("_"):
        return False

    if line in {
        "<<print either(",
        "<<= either(",
        "<<- either(",
        "<<print [",
        "<<= [",
        "<<- [",
    }:
        return True

    stripped = RE_STRIP_WIDGETS.sub("", line)
    if "<" not in stripped and "$" not in stripped and not stripped.startswith("_"):
        s = stripped.strip()
        return (not s) or is_twee_comment(s) or is_only_marks(s)

    stripped = RE_STRIP_TAGS.sub("", stripped)
    if "$" not in stripped and not stripped.startswith("_"):
        s = stripped.strip()
        return (not s) or is_twee_comment(s) or is_only_marks(s)

    stripped = RE_STRIP_VARS.sub("", stripped)
    s = stripped.strip()
    return (not s) or is_twee_comment(s) or is_only_marks(s)


def has_translatable_widget_or_tag(line: str) -> bool:
    """判断一行是否包含显式产生玩家可见文本的 HTML 标签或 SugarCube 宏。"""
    if "<" not in line:
        return False
    return bool(
        RE_TAG_SPAN.search(line)
        or RE_TAG_LABEL.search(line)
        or RE_TAG_INPUT.search(line)
        or RE_TAG_TD.search(line)
        or RE_WIDGET_NOTE.search(line)
        or RE_WIDGET_PRINT.search(line)
        or RE_WIDGET_CASE.search(line)
        or RE_WIDGET_OPTION.search(line)
        or RE_WIDGET_BUTTON.search(line)
        or RE_WIDGET_DIALOG.search(line)
        or RE_WIDGET_LINK.search(line)
        or RE_WIDGET_DESTINATION.search(line)
        or RE_WIDGET_TEXTBOX.search(line)
        or RE_WIDGET_NUMBER_STEPPER.search(line)
        or RE_WIDGET_IF_INLINE_TEXT.search(line)
    )


def is_translatable_set_or_run_line(line: str, *, filter_pure_logic: bool = False) -> bool:
    """在内存中判定单行 ``<<set>>`` / ``<<run>>`` 宏是否需要提取。

    彻底替代旧版依赖外部 ``_set_contents.json`` 全局缓存的 ``pre_parse_set_run``：
    - 无跨运行脏缓存问题，无需每次手动先跑 ``process_variables``；
    - 修复旧版单文件不足 2 条宏就被跳过的缺陷；
    - 默认 ``filter_pure_logic=False``（全量提取所有非注释 ``<<set>>`` / ``<<run>>``），
      与旧版 ``process_variables`` 保持一致，便于汉化组直接在任意逻辑赋值行注入
      ``_CN`` 并行变量、字典映射或 ``setup.*`` 汉化补丁；
    - 若调用方希望降噪过滤纯数值/无引号逻辑赋值，可显式传 ``filter_pure_logic=True``。
    """
    if is_twee_comment(line):
        return False
    if "<<set " not in line and "<<run " not in line:
        return False

    matches = list(RE_SET_RUN_MACRO.finditer(line))
    if not matches:
        # 可能是跨行 <<set / <<run 的首行，交给块状态机处理
        return False

    if not filter_pure_logic:
        return True

    for match in matches:
        macro_text = match.group(0)
        if RE_PURE_NON_TRANSLATABLE_SET_RUN.match(macro_text):
            continue
        if "Time.set" in macro_text:
            continue
        # 包含字符串字面量，或引用了常见显示文本/描述属性
        if any(q in macro_text for q in ('"', "'", "`")):
            return True
        if any(hint in macro_text for hint in SET_RUN_DISPLAY_HINTS):
            return True
    return False


class TweeExtractor(BaseExtractor):
    """通用 Twee3 / SugarCube2 文本提取器。"""

    supported_suffixes = (".twee",)
    track_passages = True

    def __init__(
        self,
        rules: list[FileRule] | None = None,
        js_extractor: JavaScriptExtractor | None = None,
    ) -> None:
        super().__init__(rules)
        self._js_extractor = js_extractor or JavaScriptExtractor()

    def extract_mask(self, lines: list[str], filepath: Path) -> list[bool]:
        """按「skip -> only -> generic + set/run + extend」优先级计算每行是否提取。"""
        matched_rules = self.match_rules(filepath)
        # 1. 任意 skip 规则命中则整文件跳过（例如纯内部映射表）
        if any(r.mode == "skip" for r in matched_rules):
            return [False] * len(lines)

        include_set_run = all(r.include_set_run_macros for r in matched_rules)

        # 2. 若命中 only 白名单规则，则只提取规则显式放行的行（适用于数据表型 Twee 文件）
        only_rules = [r for r in matched_rules if r.mode == "only"]
        if only_rules:
            mask = [False] * len(lines)
            for rule in only_rules:
                inc = rule.evaluate_include(lines)
                exc = rule.evaluate_exclude(lines)
                for idx in range(len(lines)):
                    if inc[idx] and not exc[idx]:
                        mask[idx] = True
            if include_set_run:
                self._merge_set_run_mask(lines, mask)
            return mask

        # 3. 常规路径：通用 Twee 状态机提取 -> 合并内存级 <<set>>/<<run>> 扫描 -> 叠加 extend 规则
        mask = self._extract_generic(lines, filepath)

        if include_set_run:
            self._merge_set_run_mask(lines, mask)

        for rule in matched_rules:
            if rule.mode != "extend":
                continue
            inc = rule.evaluate_include(lines)
            exc = rule.evaluate_exclude(lines)
            for idx in range(len(lines)):
                if inc[idx]:
                    mask[idx] = True
                if exc[idx]:
                    mask[idx] = False

        return mask

    @staticmethod
    def _merge_set_run_mask(lines: list[str], mask: list[bool]) -> None:
        """将当前文件中包含可翻译内容的 <<set>>/<<run>> 行并入掩码（跳过多行注释/style/script）。"""
        in_comment = False
        in_style = False
        in_script = False

        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                continue

            if not in_comment and (
                line in ("/*", "<!--")
                or (
                    line.startswith(("/*", "<!--"))
                    and "*/" not in line
                    and "-->" not in line
                )
            ):
                in_comment = True
                continue
            if in_comment:
                if line in ("*/", "-->") or line.endswith(("*/", "-->")):
                    in_comment = False
                continue

            if line == "<style>":
                in_style = True
                continue
            if in_style:
                if line == "</style>":
                    in_style = False
                continue

            if line == "<<script>>":
                in_script = True
                continue
            if in_script:
                if line == "<</script>>":
                    in_script = False
                continue

            if not mask[idx] and not is_twee_comment(line) and is_translatable_set_or_run_line(line):
                mask[idx] = True

    def _extract_generic(self, lines: list[str], filepath: Path) -> list[bool]:
        """通用 Twee3 / SugarCube2 块级状态机。

        逐行追踪多行结构（注释、CSS、内嵌 JS、报错块、跨行宏）并回退到单行语法判定：
        - 块级状态在遇到新的 Passage 标题（``::``）时统一重置，防止异常未闭合语法波及后续段落；
        - ``<<script>>...<</script>>`` 内的代码会暂存至 ``script_buffer``，闭合后整体交给
          :class:`JavaScriptExtractor` 分析再回填对应行号，避免两套 JS 逻辑重复维护。
        """
        results: list[bool] = []

        # ===== 多行块级状态标志 =====
        in_comment = False  # /* ... */ 或 <!-- ... --> 注释块
        in_style = False  # <style> ... </style> 样式块（不翻译）
        in_script = False  # <<script>> ... <</script>> 内嵌 JS 块
        script_buffer: list[tuple[int, str]] = []  # 缓存当前 <<script>> 块的 (行索引, 原始行)
        in_error = False  # 跨行 <<error ...>> 调试报错块（不翻译）
        in_multiline_if = False  # 跨行 <<if ...>> 纯条件判断头（不翻译）
        in_multiline_print = False  # 跨行 <<print either(...) / formatList({...}) 文本输出块
        in_multiline_run = False  # 跨行 <<run ...>> 调用块
        in_multiline_set_obj = False  # 跨行 <<set ...>> 对象/数组字面量块
        in_switch_text_block = False  # <<switch $earSlime / _material>> 含大量字符串 case 块

        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                if in_script:
                    script_buffer.append((idx, raw_line))
                results.append(False)
                continue

            # 遇到新的 Passage 定义头时，强制重置所有未闭合的块级状态，防止异常语法污染后续段落
            if raw_line.startswith("::"):
                in_comment = False
                in_style = False
                in_script = False
                script_buffer = []
                in_error = False
                in_multiline_if = False
                in_multiline_print = False
                in_multiline_run = False
                in_multiline_set_obj = False
                in_switch_text_block = False
                results.append(False)
                continue

            # 1. 多行注释块 /* ... */ 与 <!-- ... -->
            if not in_script and not in_style:
                if not in_comment and (
                    line in ("/*", "<!--")
                    or (
                        line.startswith(("/*", "<!--"))
                        and "*/" not in line
                        and "-->" not in line
                    )
                ):
                    in_comment = True
                    results.append(False)
                    continue
                if in_comment:
                    if line in ("*/", "-->") or line.endswith(("*/", "-->")):
                        in_comment = False
                    results.append(False)
                    continue

            # 2. <style> ... </style> 块：跳过 CSS
            if line == "<style>":
                in_style = True
                results.append(False)
                continue
            if in_style:
                if line == "</style>":
                    in_style = False
                results.append(False)
                continue

            # 3. <<script>> ... <</script>> 块：交由 JS 提取器统一分析
            if line == "<<script>>":
                in_script = True
                script_buffer = []
                results.append(False)
                continue
            if in_script:
                if line == "<</script>>":
                    in_script = False
                    results.append(False)
                    if script_buffer:
                        js_lines = [raw for _, raw in script_buffer]
                        js_mask = self._js_extractor.extract_mask(
                            js_lines, filepath.with_suffix(".js")
                        )
                        for (line_idx, _), keep in zip(script_buffer, js_mask):
                            if keep:
                                results[line_idx] = True
                        script_buffer = []
                    continue
                script_buffer.append((idx, raw_line))
                results.append(False)
                continue

            # 4. 跨行 <<error ...>> 块：跳过调试报错信息
            if line.startswith("<<error ") and ">>" not in line:
                in_error = True
                results.append(False)
                continue
            if in_error:
                if ">>" in line:
                    in_error = False
                results.append(False)
                continue

            # 5. 跨行 <<if ...>> 条件块：跳过纯逻辑条件
            if line.startswith("<<if ") and ">>" not in line:
                in_multiline_if = True
                results.append(False)
                continue
            if in_multiline_if:
                if ">>" in line:
                    in_multiline_if = False
                results.append(False)
                continue

            # 6. 跨行 <<print either( / <<= either( / formatList({ 块
            if (
                line.endswith(("<<print either(", "<<= either(", "<<- either(", "<<= either", "<<- either"))
                or (line.startswith("<<print formatList") and line.endswith("{"))
            ):
                in_multiline_print = True
                results.append(True)
                continue
            if in_multiline_print:
                if (
                    line.startswith(")>>")
                    or line.endswith((')>></span>"', '")>>', '")>>"', ")>>"))
                ):
                    in_multiline_print = False
                results.append(not is_only_marks(line))
                continue

            # 7. 特殊 switch 文本块（earSlime / material）
            if "<<switch $earSlime" in line or "<<switch _material" in line:
                in_switch_text_block = True
                results.append(True)
                continue
            if in_switch_text_block:
                if "<</switch>>" in line:
                    in_switch_text_block = False
                results.append(True)
                continue

            # 8. 跨行 <<run ...>> 块
            if line.startswith("<<run ") and ">>" not in line:
                in_multiline_run = True
                results.append(
                    any(q in line for q in ('"', "'", "`"))
                    or "_linePool" in line
                    or "hcItemAdd" in line
                )
                continue
            if in_multiline_run:
                # 兼容行尾为 `}>>` / `$neckuse = 0; }>>` 等闭合写法，防止跨行 <<run 粘滞吞掉后续文案
                ends_run = (
                    (">>" in line and not line.startswith("<<"))
                    or line in {"})>>", "}>>", ")>>", "]>>", "});>>"}
                    or line.endswith((";>>", ")>>", "}>>", "]>>"))
                    or "Enable indexedDB" in line
                )
                if ends_run:
                    in_multiline_run = False
                if is_twee_comment(line) or is_only_marks(line):
                    results.append(False)
                else:
                    results.append(
                        any(q in line for q in ('"', "'", "`"))
                        or any(k in line for k in TWEE_OBJECT_TRANSLATABLE_KEYS)
                        or ".replace(/[^a-zA-Z" in line
                        or "notEquippedItem.name" in line
                    )
                continue

            # 9. 跨行 <<set ...>> 对象/数组字面量块（仅限明确以 <<set 开头且本行未闭合 >> 的跨行宏）
            if line.startswith("<<set ") and ">>" not in line:
                in_multiline_set_obj = True
                # 若首行本身已含字符串字面量（如 social.twee 中的 preText: '...' , states: [），必须保留首行
                results.append(
                    any(
                        k in line
                        for k in (
                            "<<set _hairColorByName",
                            "<<set _fringeColorByName",
                            "<<set $savedHairStyles",
                            "<<numberStepper",
                            "set _d to",
                            "setup.breastsizes",
                        )
                    )
                    or any(q in line for q in ('"', "'", "`"))
                )
                continue
            if in_multiline_set_obj:
                ends_set = ">>" in line and not line.startswith("<<")
                if ends_set:
                    in_multiline_set_obj = False
                    if is_only_marks(line) or line in {"]>>", "}>>", "})>>", ")>>", "];>>"}:
                        results.append(False)
                        continue
                    results.append(
                        any(q in line for q in ('"', "'", "`"))
                        or any(k in line for k in TWEE_OBJECT_TRANSLATABLE_KEYS)
                    )
                    continue
                if is_twee_comment(line) or is_only_marks(line):
                    results.append(False)
                    continue
                if (
                    any(k in line for k in TWEE_OBJECT_TRANSLATABLE_KEYS)
                    or line.startswith(('"', "'", "`"))
                    or any(k in line for k in ("$worn.", "<<numberStepper", ".replace(/[^a-zA-Z", "notEquippedItem.name"))
                ):
                    results.append(True)
                    continue
                if is_json_kv_line(line) or is_only_widgets(line):
                    results.append(False)
                    continue
                # 兜底：若对象块内部含带引号的文本值也保留
                results.append(any(q in line for q in ('"', "'", "`")))
                continue

            # 10. 常规单行判定
            if is_twee_comment(line) or is_twee_passage_header(line) or is_only_marks(line):
                results.append(False)
                continue

            if has_translatable_widget_or_tag(line):
                results.append(True)
                continue

            if any(kw in line for kw in TWEE_TRANSLATABLE_KEYWORDS):
                results.append(True)
                continue

            if "<" in line and is_only_widgets(line):
                results.append(False)
                continue

            results.append(True)

        return results


__all__ = [
    "RE_SET_RUN_MACRO",
    "TweeExtractor",
    "has_translatable_widget_or_tag",
    "is_only_widgets",
    "is_translatable_set_or_run_line",
    "is_twee_comment",
    "is_twee_passage_header",
]
