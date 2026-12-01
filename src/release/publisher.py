"""发布仓库同步与 GitHub Release 发布模块。

承担 Stage 6 的收尾与发布职责：
1. 生成 GitHub Release 日志与 Discord 公告文本（``discord.md``）；
2. （可选）自动将本地发布仓库中更新后的 ``README.md``、``CREDITS.md`` 与
   ``.github/pwa/download.html`` 执行 ``git commit`` 与 ``git push``；
3. 创建 GitHub Release（默认草稿模式，防止误发布）并逐一上传 ``build_assets_dir`` 中的成品。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from github import Auth, Github

from ..config import Settings
from ..log import logger
from .changelog import (
    parse_latest_readme_changelog,
    render_discord_release_note,
    render_github_release_note,
)


@dataclass(slots=True)
class PublishResult:
    """GitHub Release 发布结果摘要。"""

    tag: str  # 本次发布的版本 Tag，例如 "v0.5.13.8-chs-1.0.2a"
    draft: bool  # True 表示草稿发布（需在网页端人工复核后点击 Publish）
    dry_run: bool  # True 表示仅本地演练预览，未实际调用 GitHub API
    release_url: str = ""  # 成功创建后由 GitHub 返回的 Release 页面地址
    uploaded_assets: list[str] = None  # type: ignore[assignment]  # 已上传（或拟上传）的成品文件名清单
    discord_note_path: Path | None = None  # 生成的 Discord 公告文件 discord.md 路径

    def __post_init__(self) -> None:
        if self.uploaded_assets is None:
            self.uploaded_assets = []


class ReleasePublisher:
    """GitHub Release 与本地发布仓库提交发布器。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate_notes(self, *, readme_path: Path | None = None) -> tuple[str, Path]:
        """根据发布仓库 ``README.md`` 生成 GitHub Release 正文与 Discord 公告文件。"""
        if readme_path is None:
            if self.settings.release_repo_dir is None:
                raise ValueError("未配置发布仓库目录 RELEASE_REPO_DIR。")
            readme_path = self.settings.release_repo_dir / "README.md"

        entry = parse_latest_readme_changelog(readme_path)
        github_note = render_github_release_note(entry)
        discord_note = render_discord_release_note(entry)

        self.settings.build_dir.mkdir(parents=True, exist_ok=True)
        discord_path = self.settings.build_dir / "discord.md"
        discord_path.write_text(discord_note, encoding="utf-8")
        logger.info(f"已生成 Discord 发布公告: {discord_path}")
        return github_note, discord_path

    def commit_release_repo(
        self,
        *,
        message: str,
        push: bool = False,
        dry_run: bool = False,
    ) -> bool:
        """提交发布仓库中的 ``README.md``、``CREDITS.md`` 与 ``.github/pwa/download.html``。"""
        repo_dir = self.settings.release_repo_dir
        if repo_dir is None or not (repo_dir / ".git").exists():
            logger.warning(f"发布仓库目录不存在或非 Git 仓库，跳过提交: {repo_dir}")
            return False

        git_bin = shutil.which("git")
        if not git_bin:
            raise RuntimeError("未检测到 git 命令，无法提交发布仓库变更。")

        targets = [
            "README.md",
            "CREDITS.md",
            ".github/pwa/download.html",
        ]
        existing_targets = [t for t in targets if (repo_dir / t).exists()]
        if not existing_targets:
            return False

        status = subprocess.run(
            [git_bin, "status", "--porcelain", "--", *existing_targets],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        if not status.stdout.strip():
            logger.info("发布仓库无待提交变更。")
            return False

        if dry_run:
            logger.info(f"[DRY-RUN] 将在 {repo_dir} 提交: {existing_targets} (msg={message!r}, push={push})")
            return True

        subprocess.run([git_bin, "add", "--", *existing_targets], cwd=str(repo_dir), check=True)
        subprocess.run([git_bin, "commit", "-m", message], cwd=str(repo_dir), check=True)
        if push:
            subprocess.run([git_bin, "push"], cwd=str(repo_dir), check=True)
        logger.info(f"##### 发布仓库变更已提交 (push={push})")
        return True

    def create_github_release(
        self,
        *,
        tag: str,
        release_note: str | None = None,
        draft: bool = True,
        prerelease: bool = False,
        dry_run: bool = False,
        assets_dir: Path | None = None,
    ) -> PublishResult:
        """在目标发布仓库创建 GitHub Release 并上传全部构建资产。"""
        resolved_assets_dir = assets_dir or self.settings.build_assets_dir
        assets = (
            sorted(p for p in resolved_assets_dir.iterdir() if p.is_file())
            if resolved_assets_dir.exists()
            else []
        )

        discord_path: Path | None = None
        if release_note is None:
            release_note, discord_path = self.generate_notes()

        if dry_run:
            logger.info(
                f"[DRY-RUN] 将创建 GitHub Release: repo={self.settings.release_repo_slug}, "
                f"tag={tag}, draft={draft}, prerelease={prerelease}, assets={[a.name for a in assets]}"
            )
            return PublishResult(
                tag=tag,
                draft=draft,
                dry_run=True,
                uploaded_assets=[a.name for a in assets],
                discord_note_path=discord_path,
            )

        if not self.settings.github_token:
            raise RuntimeError("未配置 GITHUB_ACCESS_TOKEN，无法创建 GitHub Release。")

        logger.info(
            f"===== 正在创建 GitHub Release: {self.settings.release_repo_slug} @ {tag} "
            f"(draft={draft}, prerelease={prerelease}) ..."
        )
        with Github(auth=Auth.Token(self.settings.github_token)) as gh:
            repo = gh.get_repo(self.settings.release_repo_slug)
            git_release = repo.create_git_release(
                tag=tag,
                name=tag,
                message=release_note,
                draft=draft,
                prerelease=prerelease,
            )
            uploaded: list[str] = []
            for asset in assets:
                logger.info(f"\t正在上传 Release 资产: {asset.name} ...")
                git_release.upload_asset(path=str(asset))
                uploaded.append(asset.name)

            url = git_release.html_url
        logger.info(f"##### GitHub Release 发布完成: {url}")
        return PublishResult(
            tag=tag,
            draft=draft,
            dry_run=False,
            release_url=url,
            uploaded_assets=uploaded,
            discord_note_path=discord_path,
        )


__all__ = ["PublishResult", "ReleasePublisher"]
