"""贡献者名单（``CREDITS.md``）自动化生成模块。

并行拉取以下三个来源的贡献者名单，并写入本地构建目录及发布仓库的 ``CREDITS.md``：
1. Paratranz 项目中有翻译/校对积分的成员；
2. 中文维基（Miraheze）有编辑记录的用户；
3. 发布仓库 GitHub Issues 反馈者（自动翻页拉取全部历史，修复旧版硬编码 ``pages=3`` 遗漏贡献者的问题）。
"""

from __future__ import annotations

import asyncio
import datetime
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
from lxml import etree

from ..config import Settings
from ..log import logger
from ..paratranz import ParatranzClient


@dataclass(slots=True)
class CreditsData:
    """三类社区贡献者名单汇总（均已去重并按字典序排序）。"""

    paratranz: list[str]  # Paratranz 平台有翻译/校对积分的成员
    wiki: list[str]  # Miraheze 中文维基有编辑记录的贡献者
    github_issues: list[str]  # 发布仓库提交过 Issue 反馈的 GitHub 用户


def filter_paratranz_members(members: list[dict]) -> list[str]:
    """筛选 Paratranz 有贡献积分的成员并排序格式化。

    - 仅保留 ``totalPoints > 0`` 的有效贡献者；
    - 同时设置了昵称时展示为 ``username(nickname)``，否则仅展示 ``username``。
    """
    result: list[str] = []
    for member in members:
        if not member.get("totalPoints"):
            continue
        user = member.get("user") or {}
        username = str(user.get("username") or "").strip()
        nickname = str(user.get("nickname") or "").strip()
        if not username:
            continue
        result.append(f"{username}({nickname})" if nickname else username)
    return sorted(set(result))


def parse_miraheze_users(html_text: str) -> list[str]:
    """从 Miraheze ``特殊:用户列表`` HTML 页面中解析全部 ``<bdi>`` 用户名节点。"""
    tree = etree.HTML(html_text)
    if tree is None:
        return []
    return sorted({str(name).strip() for name in tree.xpath("//bdi/text()") if str(name).strip()})


def render_credits_markdown(data: CreditsData, *, date_str: str | None = None) -> str:
    """将贡献者数据渲染为标准 ``CREDITS.md`` 文档内容。"""
    stamp = date_str or datetime.datetime.now().strftime("%Y%m%d")

    def _fmt(items: list[str]) -> str:
        return "\n".join(f"- {item}" for item in items) if items else "- （暂无）"

    return (
        "## 欲都孤儿 贡献者名单\n"
        f"> {stamp}\n"
        "### 为汉化做出过贡献的诸位（排名不分先后）：\n"
        "<details>\n"
        "<summary>点击展开</summary>\n\n"
        f"{_fmt(data.paratranz)}\n\n"
        "</details>\n\n"
        "### 为建设中文维基提供过贡献的诸位（排名不分先后）：\n"
        "<details>\n"
        "<summary>点击展开</summary>\n\n"
        f"{_fmt(data.wiki)}\n\n"
        "</details>\n\n"
        "### 为改进汉化内容提供过贡献的诸位（排名不分先后）：\n"
        "<details>\n"
        "<summary>点击展开</summary>\n\n"
        f"{_fmt(data.github_issues)}\n\n"
        "</details>\n\n"
        "---\n"
        "本游戏的汉化版制作、维护与更新属实不易，十分感谢以上不吝提供帮助、做出贡献的诸位。\n"
    )


class CreditsGenerator:
    """社区贡献者名单采集与生成器。"""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._external_client = client

    async def _fetch_paratranz(self, client: httpx.AsyncClient) -> list[str]:
        async with ParatranzClient(self.settings, client=client) as pt:
            members = await pt.get_members()
        names = filter_paratranz_members(members)
        logger.info(f"\tParatranz 贡献者采集完成: {len(names)} 人")
        return names

    async def _fetch_wiki(self, client: httpx.AsyncClient) -> list[str]:
        url = f"{self.settings.wiki_base_url}/wiki/{quote('特殊:用户列表')}"
        params = {
            "editsOnly": 1,
            "wpFormIdentifier": "mw-listusers-form",
            "limit": self.settings.wiki_users_limit,
        }
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        names = parse_miraheze_users(resp.text)
        logger.info(f"\t中文维基贡献者采集完成: {len(names)} 人")
        return names

    async def _fetch_github_issues(
        self,
        client: httpx.AsyncClient,
        *,
        max_pages: int = 20,
    ) -> list[str]:
        """自动分页拉取 GitHub Issues 贡献者，直到返回空页或达到上限。"""
        url = f"https://api.github.com/repos/{self.settings.release_repo_slug}/issues"
        logins: set[str] = set()
        for page in range(1, max_pages + 1):
            resp = await client.get(
                url,
                params={"state": "all", "per_page": 100, "page": page},
                headers=self.settings.github_headers,
            )
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            for item in batch:
                user = item.get("user") or {}
                login = user.get("login")
                if login:
                    logins.add(str(login))
            if len(batch) < 100:
                break
        names = sorted(logins)
        logger.info(f"\tGitHub Issue 反馈者采集完成: {len(names)} 人")
        return names

    async def collect(self) -> CreditsData:
        """并行采集全部三个来源的贡献者列表。"""
        logger.info("===== 开始采集社区贡献者名单 ...")
        if self._external_client is not None:
            pt, wiki, gh = await asyncio.gather(
                self._fetch_paratranz(self._external_client),
                self._fetch_wiki(self._external_client),
                self._fetch_github_issues(self._external_client),
            )
        else:
            async with httpx.AsyncClient(
                verify=self.settings.verify_ssl,
                timeout=self.settings.http_timeout,
                follow_redirects=True,
            ) as client:
                pt, wiki, gh = await asyncio.gather(
                    self._fetch_paratranz(client),
                    self._fetch_wiki(client),
                    self._fetch_github_issues(client),
                )
        return CreditsData(paratranz=pt, wiki=wiki, github_issues=gh)

    async def generate(self, *, write_to_release_repo: bool = True) -> list[Path]:
        """采集并写入 ``CREDITS.md``，返回所有写入的目标文件路径。"""
        data = await self.collect()
        content = render_credits_markdown(data)

        written: list[Path] = []
        build_credits = self.settings.build_credits_dir / "CREDITS.md"
        build_credits.parent.mkdir(parents=True, exist_ok=True)
        build_credits.write_text(content, encoding="utf-8")
        written.append(build_credits)

        if write_to_release_repo and self.settings.release_repo_dir is not None:
            repo_credits = self.settings.release_repo_dir / "CREDITS.md"
            repo_credits.parent.mkdir(parents=True, exist_ok=True)
            repo_credits.write_text(content, encoding="utf-8")
            written.append(repo_credits)

        logger.info(f"##### 贡献者名单已更新: {', '.join(str(p) for p in written)}")
        return written


__all__ = [
    "CreditsData",
    "CreditsGenerator",
    "filter_paratranz_members",
    "parse_miraheze_users",
    "render_credits_markdown",
]
