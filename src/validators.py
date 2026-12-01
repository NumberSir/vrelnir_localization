"""汉化译文质量校验器。

在将 Paratranz 译文回写到游戏源码或生成 ``i18n.json`` 时，自动检测常见翻译语法错误：
- SugarCube / HTML 尖括号不配对（如 ``<<if ...>`` 漏掉右尖括号）；
- 方括号不配对（如 ``[[文本|事件]``）；
- ``<<link [[文本|事件名]]>>`` 中的事件跳转目标被误翻；
- 半角/全角引号与逗号误用；
- JavaScript 文件经译文替换后的 AST 语法校验（基于 Acorn）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .extractors.base import is_only_marks

# 单尖括号匹配：排除比较运算符 <= / >=、颜文字 <3 / >: 以及双尖括号 << / >>
RE_SINGLE_LT = re.compile(r"[^<=](<)[^<=3]")
RE_SINGLE_GT = re.compile(r"[^>=](>)[^>=:]")
RE_DOUBLE_LT = re.compile(r"(<<)")
RE_DOUBLE_GT = re.compile(r"(>>)")

# 单方括号与双方括号（SugarCube 链接 [[text|passage]]）匹配
RE_SINGLE_LB = re.compile(r"[^\[](\[)[^\[]")
RE_SINGLE_RB = re.compile(r"[^\]](])[^\]]")
RE_DOUBLE_LB = re.compile(r"(\[\[)")
RE_DOUBLE_RB = re.compile(r"(]])")

# 提取 <<link [[显示文本|事件目标名]]>> 中的“事件目标名”（竖线右侧，不可被翻译）
RE_LINK_EVENTS = re.compile(r"<<link\s+\[\[.*?\|(.*?)\]\]")


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """单条译文质量告警记录，可直接用于控制台告警输出或导出校对清单。"""

    filepath: str  # 所属相对词典/源码文件路径
    kind: str  # 问题类别标识：angle_brackets / square_brackets / link_event / fullwidth_punctuation
    message: str  # 人类可读的问题说明
    original: str  # 英文原文
    translation: str  # 中文译文
    paratranz_url: str | None = None  # 便于维护者一键直达 Paratranz 定位该词条的搜索链接


def has_unbalanced_angle_brackets(zh: str, en: str) -> bool:
    """检测译文与原文之间是否存在尖括号（``<``/``>`` 或 ``<<``/``>>``）数量不配对。

    设计说明：
    - 在字符串首尾拼接 ``_`` 哨兵字符，避免位于行首/行尾的 ``<`` 或 ``>`` 无法匹配前后负向字符类；
    - 只有当译文自身左右括号数已经不等、且与原文括号数也不一致时才告警，减少原文刻意不对称导致的误报。
    """
    if not en or not zh or ("<" not in en and ">" not in en) or is_only_marks(en):
        return False

    zh_pad = f"_{zh}_"
    en_pad = f"_{en}_"

    # 分支 1：仅含 HTML 单尖括号（如 <span>...</span>），不含 SugarCube 双尖括号宏
    if "<<" not in en and ">>" not in en:
        lt_zh = RE_SINGLE_LT.findall(zh_pad)
        gt_zh = RE_SINGLE_GT.findall(zh_pad)
        if len(lt_zh) == len(gt_zh):
            return False
        lt_en = RE_SINGLE_LT.findall(en_pad)
        gt_en = RE_SINGLE_GT.findall(en_pad)
        return len(lt_en) != len(lt_zh) or len(gt_en) != len(gt_zh)

    # 分支 2：包含 SugarCube 宏双尖括号（<<...>>）
    dlt_zh = RE_DOUBLE_LT.findall(zh_pad)
    dgt_zh = RE_DOUBLE_GT.findall(zh_pad)
    if len(dlt_zh) == len(dgt_zh):
        return False
    dlt_en = RE_DOUBLE_LT.findall(en_pad)
    dgt_en = RE_DOUBLE_GT.findall(en_pad)
    return len(dlt_en) != len(dlt_zh) or len(dgt_en) != len(dgt_zh)


def has_unbalanced_square_brackets(zh: str, en: str) -> bool:
    """检测译文与原文之间是否存在方括号（``[``/``]`` 或 ``[[``/``]]``）数量不配对。"""
    if not en or not zh or ("[" not in en and "]" not in en):
        return False

    zh_pad = f"_{zh}_"
    en_pad = f"_{en}_"

    if "[[" not in en and "]]" not in en:
        lb_zh = RE_SINGLE_LB.findall(zh_pad)
        rb_zh = RE_SINGLE_RB.findall(zh_pad)
        if len(lb_zh) == len(rb_zh):
            return False
        lb_en = RE_SINGLE_LB.findall(en_pad)
        rb_en = RE_SINGLE_RB.findall(en_pad)
        return len(lb_en) != len(lb_zh) or len(rb_en) != len(rb_zh)

    dlb_zh = RE_DOUBLE_LB.findall(zh_pad)
    drb_zh = RE_DOUBLE_RB.findall(zh_pad)
    if len(dlb_zh) == len(drb_zh):
        return False
    dlb_en = RE_DOUBLE_LB.findall(en_pad)
    drb_en = RE_DOUBLE_RB.findall(en_pad)
    return len(dlb_en) != len(dlb_zh) or len(drb_en) != len(drb_zh)


def has_mismatched_link_event(zh: str, en: str) -> bool:
    """检测 ``<<link [[显示文本|事件名]]>>`` 中的事件名是否被误改。"""
    if "<<link [[" not in en or not zh:
        return False
    events_en = RE_LINK_EVENTS.findall(en)
    if not events_en:
        return False
    events_zh = RE_LINK_EVENTS.findall(zh)
    return events_en != events_zh


def has_fullwidth_code_punctuation(zh: str, en: str) -> bool:
    """检测代码语境下明显的中文全角引号/逗号误用（如行尾 ``"，`` 或 ``: “``）。"""
    if not zh or not en:
        return False
    if zh.endswith('"，'):
        return True
    if '",' in en and "”," in zh:
        return True
    if ': "' in en and ": “" in zh:
        return True
    return False


def validate_translation_entry(
    original: str,
    translation: str,
    *,
    filepath: str = "",
    project_id: int | None = None,
    check_punctuation: bool = False,
) -> list[ValidationIssue]:
    """对单条 ``(original, translation)`` 执行全套规则检查。"""
    issues: list[ValidationIssue] = []
    if not translation or original == translation:
        return issues

    pt_url = (
        f"https://paratranz.cn/projects/{project_id}/strings?text={quote(original)}"
        if project_id
        else None
    )

    if has_unbalanced_angle_brackets(translation, original):
        issues.append(
            ValidationIssue(
                filepath=filepath,
                kind="angle_brackets",
                message="可能的尖括号数量不配对",
                original=original,
                translation=translation,
                paratranz_url=pt_url,
            )
        )

    if has_unbalanced_square_brackets(translation, original):
        issues.append(
            ValidationIssue(
                filepath=filepath,
                kind="square_brackets",
                message="可能的方括号数量不配对",
                original=original,
                translation=translation,
                paratranz_url=pt_url,
            )
        )

    if has_mismatched_link_event(translation, original):
        issues.append(
            ValidationIssue(
                filepath=filepath,
                kind="link_event",
                message="可能的 <<link>> 事件目标名被误翻",
                original=original,
                translation=translation,
                paratranz_url=pt_url,
            )
        )

    if check_punctuation and has_fullwidth_code_punctuation(translation, original):
        issues.append(
            ValidationIssue(
                filepath=filepath,
                kind="fullwidth_punctuation",
                message="代码上下文中存在全角引号或逗号",
                original=original,
                translation=translation,
                paratranz_url=pt_url,
            )
        )

    return issues


def validate_js_content(content: str, filepath: Path) -> str | None:
    """使用 Acorn 校验 JS 源码语法；语法通过返回 ``None``，否则返回错误摘要。"""
    from .ast_javascript.acorn import Acorn, JSSyntaxError

    acorn = Acorn()
    try:
        acorn.parse(content)
        return None
    except JSSyntaxError as exc:
        return f"{filepath}: {exc}"


__all__ = [
    "ValidationIssue",
    "has_fullwidth_code_punctuation",
    "has_mismatched_link_event",
    "has_unbalanced_angle_brackets",
    "has_unbalanced_square_brackets",
    "validate_js_content",
    "validate_translation_entry",
]
