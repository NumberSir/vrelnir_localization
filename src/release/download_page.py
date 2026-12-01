"""GitHub Pages 下载页面（``.github/pwa/download.html``）自动生成模块。

从独立模板 ``data/templates/download.html`` 渲染下载页面：
- 流式计算 ``build_assets_dir`` 中所有发布成品的 SHA256 校验值；
- 自动生成 GitHub 直连与国内镜像加速下载链接表格；
- 自动嵌入发布仓库 ``README.md`` 中最新版本的更新日志。
"""

from __future__ import annotations

import hashlib
import html
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..log import logger
from .changelog import parse_latest_readme_changelog, render_html_changelog


@dataclass(frozen=True, slots=True)
class AssetHashRow:
    """下载页表格中的单个发布文件条目。"""

    filename: str  # 成品文件名（如 DoL-ModLoader-0.5.13.8-v2.16.0.zip）
    sha256: str  # 64 位小写十六进制 SHA256 校验值（供玩家校验文件完整性）
    github_url: str  # GitHub Releases latest 直连下载地址
    mirror_url: str | None  # 拼接加速前缀后的国内镜像下载地址（禁用镜像时为 None）


def compute_file_sha256(filepath: Path, *, chunk_size: int = 65536) -> str:
    """分块流式计算文件 SHA256 哈希，避免大文件占满内存。"""
    digest = hashlib.sha256()
    with filepath.open("rb") as fp:
        while chunk := fp.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def collect_asset_rows(
    assets_dir: Path,
    *,
    release_repo_slug: str,
    mirror_prefix: str = "https://ghfast.top/",
) -> list[AssetHashRow]:
    """扫描构建成品目录，计算每个文件的下载地址与 SHA256。"""
    if not assets_dir.exists():
        raise FileNotFoundError(f"构建成品目录不存在: {assets_dir}")

    rows: list[AssetHashRow] = []
    for filepath in sorted(p for p in assets_dir.rglob("*") if p.is_file()):
        filename = filepath.name
        gh_url = f"https://github.com/{release_repo_slug}/releases/latest/download/{filename}"
        mirror_url = f"{mirror_prefix.rstrip('/')}/{gh_url}" if mirror_prefix else None
        rows.append(
            AssetHashRow(
                filename=filename,
                sha256=compute_file_sha256(filepath),
                github_url=gh_url,
                mirror_url=mirror_url,
            )
        )
    return rows


def render_download_table_html(rows: list[AssetHashRow]) -> str:
    """将成品列表渲染为 ``<tbody>...</tbody>`` HTML 表格片段。"""
    tr_blocks: list[str] = []
    for row in rows:
        links = [f'<a href="{html.escape(row.github_url, quote=True)}">GitHub地址</a>']
        if row.mirror_url:
            links.append(f'<a href="{html.escape(row.mirror_url, quote=True)}">镜像地址</a>')
        links_html = "".join(links)
        tr_blocks.append(
            "                    <tr>\n"
            f'                        <td class="download-links">{links_html}</td>\n'
            f'                        <td class="file-name">{html.escape(row.filename)}</td>\n'
            f'                        <td><span class="hash-value">{html.escape(row.sha256)}</span></td>\n'
            "                    </tr>"
        )
    return "<tbody>\n" + "\n".join(tr_blocks) + "\n                    </tbody>"


def generate_download_html(
    settings: Settings,
    *,
    assets_dir: Path | None = None,
    readme_path: Path | None = None,
    template_path: Path | None = None,
    output_path: Path | None = None,
) -> Path:
    """渲染并写入发布仓库的 ``.github/pwa/download.html``。"""
    resolved_assets = assets_dir or settings.build_assets_dir
    resolved_template = template_path or (settings.templates_dir / "download.html")

    if settings.release_repo_dir is None:
        raise ValueError("未配置发布仓库目录 RELEASE_REPO_DIR。")

    resolved_readme = readme_path or (settings.release_repo_dir / "README.md")
    resolved_output = output_path or (
        settings.release_repo_dir / ".github" / "pwa" / "download.html"
    )

    if not resolved_template.exists():
        raise FileNotFoundError(f"下载页 HTML 模板不存在: {resolved_template}")

    template_text = resolved_template.read_text(encoding="utf-8")
    changelog_entry = parse_latest_readme_changelog(resolved_readme)
    changelog_html = render_html_changelog(changelog_entry, settings.release_repo_slug)

    rows = collect_asset_rows(
        resolved_assets,
        release_repo_slug=settings.release_repo_slug,
        mirror_prefix=settings.mirror_prefix,
    )
    table_html = render_download_table_html(rows)

    rendered = template_text.replace("{{ changelog }}", changelog_html).replace(
        "{{ download_table }}", table_html
    )

    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    resolved_output.write_text(rendered, encoding="utf-8")
    logger.info(f"##### 下载页已生成: {resolved_output} (包含 {len(rows)} 个文件)")
    return resolved_output


__all__ = [
    "AssetHashRow",
    "collect_asset_rows",
    "compute_file_sha256",
    "generate_download_html",
    "render_download_table_html",
]
