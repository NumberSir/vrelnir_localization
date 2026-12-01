"""更新日志（Changelog）处理模块。

统一处理以下两类更新日志任务：
1. DoL 英文源码 ``DoL Changelog.txt`` 与 Paratranz JSON 的双向转换（取代原 ``process_changelog``）；
2. 发布仓库 ``README.md`` 中最新一次发布更新日志的解析、追加与多渠道渲染
   （GitHub Release Markdown、Discord ``discord.md``、下载页 HTML 片段）。
"""

from __future__ import annotations

import datetime
import html
import re
from dataclasses import dataclass, field
from pathlib import Path

import orjson

from ..config import Settings
from ..log import logger

# 匹配 README 文末的 Markdown 链接定义，如 `[issue/569]: https://...` 或 `[issue-dc/162]: https://...`
RE_LINK_DEF = re.compile(r"^\[(issue(?:-dc)?/\d+)]:\s*(.+?)\s*$")
# 匹配正文中出现的所有 issue / issue-dc 引用键
RE_ISSUE_REF = re.compile(r"\[(issue(?:-dc)?/\d+)]")
# 匹配 Discord 反馈链接引用，形如 `[@issue-dc/162][issue-dc/162]`
RE_ISSUE_DC_PAIR = re.compile(r"\[(@issue-dc/\d+)]\[(issue-dc/\d+)]")
# 匹配 GitHub Issue 链接引用，形如 `[@issue/569][issue/569]`
RE_ISSUE_GH_PAIR = re.compile(r"\[(@issue/\d+)]\[issue/(\d+)]")


@dataclass(slots=True)
class ChangelogEntry:
    """从发布仓库 ``README.md`` 解析出的最新一条更新日志结构。"""

    date: str  # 发布日期字符串，例如 "2026.10.02"
    lines: list[str] = field(default_factory=list)  # 本次更新的各条文本条目（已去除引用符号 `>` 与 `-`）
    link_defs: dict[str, str] = field(default_factory=dict)  # 本条日志实际引用到的 `{ref_key: url}` 映射


def parse_latest_readme_changelog(readme_path: Path) -> ChangelogEntry:
    """从发布仓库 ``README.md`` 的 ``<!-- region Changelog -->`` 提取最新一条更新记录。"""
    if not readme_path.exists():
        raise FileNotFoundError(f"发布仓库 README.md 不存在: {readme_path}")

    raw_lines = readme_path.read_text(encoding="utf-8").splitlines()

    # 1. 收集文末所有 Markdown 引用链接定义 ([issue/123]: https://... / [issue-dc/45]: https://...)
    all_defs: dict[str, str] = {}
    for raw in raw_lines:
        m = RE_LINK_DEF.match(raw.strip())
        if m:
            all_defs[m.group(1)] = m.group(2)

    # 2. 解析首个以 "20" 开头的日期段落（如 > 2026.10.02）
    date_str = ""
    body_lines: list[str] = []
    started = False

    for raw in raw_lines:
        cleaned = raw.strip().lstrip(">").strip().lstrip("-").strip()
        if not cleaned:
            continue
        if not started:
            if re.match(r"^20\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}", cleaned):
                started = True
                date_str = cleaned
            continue

        if re.match(r"^20\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}", cleaned):
            break
        if cleaned.startswith("</details>") or cleaned.startswith("<!--"):
            break
        body_lines.append(cleaned)

    # 3. 过滤本次更新日志中实际引用到的链接定义
    used_refs: dict[str, str] = {}
    joined = "\n".join(body_lines)
    for ref_key in RE_ISSUE_REF.findall(joined):
        if ref_key in all_defs:
            used_refs[ref_key] = all_defs[ref_key]

    return ChangelogEntry(date=date_str, lines=body_lines, link_defs=used_refs)


def render_github_release_note(entry: ChangelogEntry) -> str:
    """渲染 GitHub Release 正文（含本次更新日志、引用链接定义与致谢名单）。"""
    parts: list[str] = []
    if entry.lines:
        parts.append("\n".join(f"- {line}" for line in entry.lines))
    if entry.link_defs:
        parts.append("\n".join(f"[{k}]: {v}" for k, v in entry.link_defs.items()))
    parts.append("## 致谢名单\n[CREDITS.md](CREDITS.md)")
    return "\n\n".join(parts) + "\n"


def render_discord_release_note(entry: ChangelogEntry) -> str:
    """渲染适用于 Discord 公告的 Markdown 更新日志（展开内联链接）。"""
    rendered_lines: list[str] = []
    for line in entry.lines:
        out = line
        for key, url in entry.link_defs.items():
            if key.startswith("issue-dc/"):
                issue_id = key.split("/", 1)[1]
                out = out.replace(f"[@issue-dc/{issue_id}][issue-dc/{issue_id}]", url)
            elif key.startswith("issue/"):
                issue_id = key.split("/", 1)[1]
                out = out.replace(f"[issue/{issue_id}]", f"({url})")
        rendered_lines.append(f"- {out}")
    return "\n".join(rendered_lines) + "\n"


def render_html_changelog(entry: ChangelogEntry, release_repo_slug: str) -> str:
    """渲染下载页 ``download.html`` 使用的 ``<p>...</p>`` 更新日志 HTML 片段。"""
    html_lines: list[str] = []
    if entry.date:
        html_lines.append(html.escape(entry.date))

    for line in entry.lines:
        escaped = html.escape(line)

        def _replace_dc(m: re.Match[str]) -> str:
            label, ref_key = m.group(1), m.group(2)
            url = entry.link_defs.get(ref_key)
            if not url:
                return m.group(0)
            return f'<a class="highlight" href="{html.escape(url, quote=True)}">{label}</a>'

        def _replace_gh(m: re.Match[str]) -> str:
            label, num = m.group(1), m.group(2)
            url = f"https://github.com/{release_repo_slug}/issues/{num}"
            return f'<a class="highlight" href="{html.escape(url, quote=True)}">{label}</a>'

        escaped = RE_ISSUE_DC_PAIR.sub(_replace_dc, escaped)
        escaped = RE_ISSUE_GH_PAIR.sub(_replace_gh, escaped)
        html_lines.append(escaped)

    return "<p>" + "<br>\n".join(html_lines) + "</p>"


def prepend_readme_changelog(
    readme_path: Path,
    *,
    game_version: str,
    chs_version: str,
    items: list[str] | None = None,
    date_str: str | None = None,
    issue_links: dict[str, str] | None = None,
) -> Path:
    """在发布仓库 ``README.md`` 的 Changelog 顶部自动插入一条新版本更新日志。

    插入位置紧邻 ``<summary>点击展开</summary>`` 之后；如果提供了 ``issue_links``，
    同时自动追加到 ``<!-- endregion -->`` 之前，避免手动编辑超长 README 出错。
    """
    content = readme_path.read_text(encoding="utf-8")
    today = date_str or datetime.datetime.now().strftime("%Y.%m.%d")
    bullets = items or [f"游戏本体更新至 v{game_version}", "修复了一些其它已知问题"]

    block_lines = [
        f"> {today}",
        f"> - 发布 `dol-{game_version}-chs-{chs_version}` 版",
        *(f">   - {item}" for item in bullets),
        "> ",
        "> ",
    ]
    new_block = "\n".join(block_lines) + "\n"

    anchor = "<summary>点击展开</summary>"
    idx = content.find(anchor)
    if idx == -1:
        raise ValueError(f"在 {readme_path} 中未找到更新日志锚点 `{anchor}`")

    insert_pos = idx + len(anchor)
    # 跳过锚点后原有空行，保持排版一致
    rest = content[insert_pos:].lstrip("\r\n")
    updated = content[:insert_pos] + "\n\n" + new_block + rest

    if issue_links:
        end_marker = "<!-- endregion -->"
        def_block = "\n".join(f"[{k}]: {v}" for k, v in issue_links.items()) + "\n"
        if end_marker in updated:
            updated = updated.replace(end_marker, def_block + end_marker, 1)
        else:
            updated = updated.rstrip("\n") + "\n" + def_block

    readme_path.write_text(updated, encoding="utf-8")
    logger.info(f"已向 {readme_path} 顶部写入新版本更新日志 ({today} / dol-{game_version}-chs-{chs_version})")
    return readme_path


# ===== DoL 官方 DoL Changelog.txt <-> Paratranz JSON 双向转换 =====


def export_dol_changelog_to_paratranz(
    settings: Settings,
    *,
    version: str | None = None,
    out_dir: Path | None = None,
) -> Path:
    """提取 ``DoL Changelog.txt`` 中当前大版本（如 ``0.5.13.*``）条目，导出为 Paratranz JSON。"""
    changelog_file = settings.game_dir / "DoL Changelog.txt"
    if not changelog_file.exists():
        raise FileNotFoundError(f"未找到游戏更新日志文件: {changelog_file}")

    lines = changelog_file.read_text(encoding="utf-8").splitlines(keepends=True)
    current_version = version or lines[0].strip().strip(":").split(",")[0]
    major_prefix = ".".join(current_version.split(".")[:-1])

    selected: list[str] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped and stripped[0].isnumeric():
            ver_token = stripped.split(",")[0].split(":")[0].strip()
            in_section = ".".join(ver_token.split(".")[:-1]) == major_prefix
        if in_section and stripped:
            selected.append(stripped)

    payload = [{"key": s, "original": s, "translation": ""} for s in selected]
    target_dir = out_dir or (settings.data_dir / "changelog")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_file = target_dir / f"{current_version}.json"
    out_file.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
    logger.info(f"已导出 DoL Changelog 至 Paratranz JSON: {out_file} ({len(payload)} 条)")
    return out_file


def apply_paratranz_to_dol_changelog(
    settings: Settings,
    *,
    version: str | None = None,
    out_dir: Path | None = None,
) -> Path | None:
    """将 Paratranz 已翻译的 ``更新日志/<version>.json.json`` 回填生成中文 ``<version>.txt``。"""
    changelog_file = settings.game_dir / "DoL Changelog.txt"
    if not changelog_file.exists():
        raise FileNotFoundError(f"未找到游戏更新日志文件: {changelog_file}")

    lines = changelog_file.read_text(encoding="utf-8").splitlines(keepends=True)
    current_version = version or lines[0].strip().strip(":").split(",")[0]
    major_prefix = ".".join(current_version.split(".")[:-1])

    pt_file = (
        settings.paratranz_export_dir() / "raw" / "更新日志" / f"{current_version}.json.json"
    )
    if not pt_file.exists():
        logger.warning(f"未找到 Paratranz 更新日志译文文件: {pt_file}")
        return None

    pt_items: list[dict[str, str]] = orjson.loads(pt_file.read_bytes())
    trans_map = {
        item["original"].strip(): item["translation"].strip()
        for item in pt_items
        if item.get("translation", "").strip()
    }

    out_lines: list[str] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped and stripped[0].isnumeric():
            ver_token = stripped.split(",")[0].split(":")[0].strip()
            in_section = ".".join(ver_token.split(".")[:-1]) == major_prefix
        if in_section:
            translated = trans_map.get(stripped)
            out_lines.append(f"{translated}\n" if translated else line)

    target_dir = out_dir or (settings.data_dir / "changelog")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_file = target_dir / f"{current_version}.txt"
    out_file.write_text("".join(out_lines), encoding="utf-8")
    logger.info(f"已生成中文 DoL Changelog: {out_file}")
    return out_file


__all__ = [
    "ChangelogEntry",
    "apply_paratranz_to_dol_changelog",
    "export_dol_changelog_to_paratranz",
    "parse_latest_readme_changelog",
    "prepend_readme_changelog",
    "render_discord_release_note",
    "render_github_release_note",
    "render_html_changelog",
]
