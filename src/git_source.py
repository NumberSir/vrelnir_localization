"""基于 Git 的游戏源码同步与增量差异管理模块。

取代旧版 ``project_dol.py`` 中直接下载整包 ZIP 的方式，改用原生 ``git`` 指令进行：
1. 首次克隆与后续增量拉取（``git clone`` / ``git fetch`` / ``git pull --ff-only``）；
2. 版本号与提交记录持久化（按 ``common`` / ``dev`` 分支分别记录）；
3. 基于 ``git diff --name-status`` 的精准增量变更识别（新增 / 修改 / 删除 / 重命名），
   供后续文本提取与 Paratranz 增量上传阶段直接复用。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import orjson

from .config import Settings
from .log import logger

# 纳入增量 diff 追踪的游戏源码扩展名（其余图片、样式、配置等不进入词典提取）
TRACKED_SUFFIXES = (".twee", ".js")


class GitSourceError(RuntimeError):
    """Git 源码管理操作异常（如未安装 git、拉取冲突、目录非 Git 仓库等）。"""


@dataclass(slots=True)
class SourceDiff:
    """两次提交之间游戏文本文件（``game/**/*.twee`` 与 ``game/**/*.js``）的增量差异。

    字段中的路径均为相对于游戏仓库根目录的相对路径，例如 ``Path("game/overworld-town/park.twee")``。
    """

    base_commit: str | None = None  # 对比基准（旧提交 SHA）
    head_commit: str | None = None  # 对比目标（新提交 SHA）
    added: list[Path] = field(default_factory=list)  # 新增文件列表 (git status A)
    modified: list[Path] = field(default_factory=list)  # 修改文件列表 (git status M)
    deleted: list[Path] = field(default_factory=list)  # 删除文件列表 (git status D)
    renamed: list[tuple[Path, Path]] = field(default_factory=list)  # 重命名映射 [(旧路径, 新路径)]
    is_full_sync: bool = False  # 首次克隆或基准提交缺失时为 True，表示应回退全量处理

    @property
    def changed_files(self) -> list[Path]:
        """所有需要重新提取的相对路径（新增 + 修改 + 重命名后的目标路径）。"""
        paths = [*self.added, *self.modified, *(dst for _, dst in self.renamed)]
        return sorted(set(paths))

    @property
    def removed_files(self) -> list[Path]:
        """所有已移除或被重命名走的旧相对路径（用于归档到「移除文件」）。"""
        paths = [*self.deleted, *(src for src, _ in self.renamed)]
        return sorted(set(paths))

    @property
    def has_changes(self) -> bool:
        """是否存在任意文件变更或需全量同步。"""
        return self.is_full_sync or bool(self.changed_files or self.removed_files)


@dataclass(slots=True)
class SyncResult:
    """单次 Git 源码同步的结果摘要。"""

    game_dir: Path  # 本地游戏仓库路径
    branch: str  # 同步的目标分支名
    version: str  # 同步完成后从 version 文件读取的游戏版本号
    previous_commit: str | None  # 同步前的提交 SHA（首次克隆时为上次记录值或 None）
    current_commit: str | None  # 同步后的当前 HEAD 提交 SHA
    updated: bool  # 本地 HEAD 相对上次是否发生了前进更新
    diff: SourceDiff  # 两次提交之间的游戏文本增量差异


class GitSourceManager:
    """Degrees-of-Lewdity 源码 Git 管理器。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def game_dir(self) -> Path:
        return self.settings.game_dir

    @property
    def branch(self) -> str:
        return self.settings.source_branch

    @property
    def is_git_repo(self) -> bool:
        return (self.game_dir / ".git").exists()

    @staticmethod
    def ensure_git_available() -> str:
        """确认系统中已安装 ``git`` 可执行文件。"""
        git_bin = shutil.which("git")
        if not git_bin:
            raise GitSourceError("未检测到 git 命令，请先安装 Git 并确保其位于系统 PATH 中。")
        return git_bin

    def _run_git(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        git_bin = self.ensure_git_available()
        cmd = [git_bin, *args]
        result = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and result.returncode != 0:
            raise GitSourceError(
                f"Git 命令执行失败: {' '.join(cmd)}\n"
                f"stdout: {result.stdout.strip()}\n"
                f"stderr: {result.stderr.strip()}"
            )
        return result

    def read_recorded_commit(self) -> str | None:
        """读取 ``commits.json`` 中当前分支上次记录的 commit SHA。"""
        commits_file = self.settings.commits_file
        if not commits_file.exists():
            return None
        try:
            data = orjson.loads(commits_file.read_bytes())
        except Exception:
            return None

        if not isinstance(data, dict):
            return None

        # 兼容新版按分支存储结构: {"branches": {"common": {"id": ...}}}
        branches = data.get("branches")
        if isinstance(branches, dict):
            branch_info = branches.get(self.settings.source_type.value)
            if isinstance(branch_info, dict) and branch_info.get("id"):
                return str(branch_info["id"])

        # 兼容旧版单 commit 对象结构: {"id": "..."}
        if data.get("id") and self.settings.source_type.value == "common":
            return str(data["id"])
        return None

    def save_recorded_commit(self, commit_sha: str, version: str, message: str = "") -> None:
        """将当前分支的最新 commit 信息写入 ``commits.json``。"""
        commits_file = self.settings.commits_file
        commits_file.parent.mkdir(parents=True, exist_ok=True)

        existing: dict[str, Any] = {}
        if commits_file.exists():
            try:
                loaded = orjson.loads(commits_file.read_bytes())
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}

        branches = existing.get("branches")
        if not isinstance(branches, dict):
            branches = {}

        entry = {
            "id": commit_sha,
            "short_id": commit_sha[:8],
            "branch": self.branch,
            "version": version,
            "message": message.strip(),
        }
        branches[self.settings.source_type.value] = entry
        payload = {
            "id": commit_sha,
            "short_id": commit_sha[:8],
            "version": version,
            "branches": branches,
        }
        commits_file.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))

    def get_head_commit(self) -> str | None:
        """获取本地游戏仓库当前的 HEAD commit SHA。"""
        if not self.is_git_repo:
            return None
        res = self._run_git(["rev-parse", "HEAD"], cwd=self.game_dir)
        return res.stdout.strip() or None

    def get_commit_message(self, rev: str = "HEAD") -> str:
        """获取指定提交的标题信息。"""
        if not self.is_git_repo:
            return ""
        res = self._run_git(["log", "-1", "--pretty=%s", rev], cwd=self.game_dir, check=False)
        return res.stdout.strip() if res.returncode == 0 else ""

    def get_version(self) -> str:
        """从本地游戏源码目录的 ``version`` 文件读取游戏版本号。"""
        version_file = self.game_dir / "version"
        if not version_file.exists():
            raise GitSourceError(f"游戏版本文件不存在: {version_file}，请先执行源码同步。")
        return version_file.read_text(encoding="utf-8").strip()

    def _is_commit_present(self, commit_sha: str) -> bool:
        """检查本地 Git 对象库中是否存在指定 commit（浅克隆或跨仓历史时可能不存在）。"""
        res = self._run_git(["cat-file", "-e", f"{commit_sha}^{{commit}}"], cwd=self.game_dir, check=False)
        return res.returncode == 0

    def get_diff(self, base_commit: str | None, head_commit: str | None = None) -> SourceDiff:
        """计算两次提交之间 ``game/`` 目录下 ``.twee`` / ``.js`` 文件的变更集合。

        说明：
        - 使用 ``git diff --name-status -M`` 开启重命名检测（``R100\told\tnew``）；
        - 若基准 commit 不在本地历史中（例如首次克隆或浅克隆丢弃了旧历史），返回 ``is_full_sync=True``
          通知调用方安全回退至全量提取，避免遗漏文件。
        """
        resolved_head = head_commit or self.get_head_commit()
        if not self.is_git_repo or not resolved_head:
            return SourceDiff(base_commit=base_commit, head_commit=resolved_head, is_full_sync=True)

        if not base_commit or not self._is_commit_present(base_commit):
            return SourceDiff(base_commit=base_commit, head_commit=resolved_head, is_full_sync=True)

        if base_commit == resolved_head:
            return SourceDiff(base_commit=base_commit, head_commit=resolved_head, is_full_sync=False)

        res = self._run_git(
            ["diff", "--name-status", "-M", base_commit, resolved_head, "--", "game"],
            cwd=self.game_dir,
        )
        diff = SourceDiff(base_commit=base_commit, head_commit=resolved_head, is_full_sync=False)
        for raw_line in res.stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split("\t")
            status = parts[0]
            # 重命名条目格式形如: R095\tgame/old.twee\tgame/new.twee
            if status.startswith("R") and len(parts) >= 3:
                src_path = Path(parts[1])
                dst_path = Path(parts[2])
                if src_path.suffix in TRACKED_SUFFIXES or dst_path.suffix in TRACKED_SUFFIXES:
                    diff.renamed.append((src_path, dst_path))
                continue

            if len(parts) < 2:
                continue
            rel_path = Path(parts[1])
            # 忽略 game/ 目录下的非文本资源（如字体、txt、配置等）
            if rel_path.suffix not in TRACKED_SUFFIXES:
                continue
            if status == "A":
                diff.added.append(rel_path)
            elif status == "M":
                diff.modified.append(rel_path)
            elif status == "D":
                diff.deleted.append(rel_path)
        return diff

    def sync(
        self,
        *,
        reclone: bool = False,
        force_reset: bool = False,
        remote_url: str | None = None,
    ) -> SyncResult:
        """通过 Git 克隆或增量拉取最新游戏源码。

        Args:
            reclone: 若为 True 且目录存在（含非 Git 的旧解压目录），删除后重新 ``git clone``。
            force_reset: 拉取后是否用 ``git reset --hard origin/<branch>`` 丢弃本地修改。
            remote_url: 可选覆写远程仓库地址（主要用于测试或自定义镜像）。
        """
        repo_url = remote_url or self.settings.source_repo_url
        recorded_commit = self.read_recorded_commit()

        if self.game_dir.exists() and not self.is_git_repo:
            if not reclone:
                raise GitSourceError(
                    f"目录 {self.game_dir} 已存在但不是 Git 仓库（可能由旧版 ZIP 解压而来）。\n"
                    f"请使用 --reclone 重新克隆为 Git 仓库，或手动移除该目录后再运行同步。"
                )
            logger.warning(f"移除旧版非 Git 源码目录并重新克隆: {self.game_dir}")
            shutil.rmtree(self.game_dir)

        if not self.game_dir.exists():
            logger.info(f"===== 正在克隆游戏源码 ({self.branch}) -> {self.game_dir} ...")
            clone_args = ["clone", "--branch", self.branch, "--single-branch"]
            if self.settings.git_shallow_clone:
                clone_args.extend(["--depth", "1"])
            clone_args.extend([repo_url, str(self.game_dir)])
            self._run_git(clone_args)

            current_commit = self.get_head_commit()
            version = self.get_version()
            if current_commit:
                self.save_recorded_commit(current_commit, version, self.get_commit_message())
            diff = SourceDiff(base_commit=recorded_commit, head_commit=current_commit, is_full_sync=True)
            logger.info(f"##### 源码克隆完成: version={version}, commit={current_commit[:8] if current_commit else 'unknown'}")
            return SyncResult(
                game_dir=self.game_dir,
                branch=self.branch,
                version=version,
                previous_commit=recorded_commit,
                current_commit=current_commit,
                updated=True,
                diff=diff,
            )

        # 已存在 Git 仓库：执行增量 fetch + pull
        previous_commit = self.get_head_commit() or recorded_commit
        logger.info(f"===== 正在增量更新游戏源码 ({self.branch}) ...")
        self._run_git(["fetch", "origin", self.branch], cwd=self.game_dir)
        self._run_git(["checkout", self.branch], cwd=self.game_dir)
        if force_reset:
            self._run_git(["reset", "--hard", f"origin/{self.branch}"], cwd=self.game_dir)
        else:
            self._run_git(["pull", "--ff-only", "origin", self.branch], cwd=self.game_dir)

        current_commit = self.get_head_commit()
        version = self.get_version()
        diff = self.get_diff(previous_commit, current_commit)
        updated = previous_commit != current_commit

        if current_commit:
            self.save_recorded_commit(current_commit, version, self.get_commit_message())

        if updated:
            logger.info(
                f"##### 源码已更新至 {version} ({current_commit[:8] if current_commit else ''}) | "
                f"新增 {len(diff.added)} / 修改 {len(diff.modified)} / 删除 {len(diff.deleted)} / 重命名 {len(diff.renamed)}"
            )
        else:
            logger.info(f"##### 源码已是最新: version={version}, commit={current_commit[:8] if current_commit else ''}")

        return SyncResult(
            game_dir=self.game_dir,
            branch=self.branch,
            version=version,
            previous_commit=previous_commit,
            current_commit=current_commit,
            updated=updated,
            diff=diff,
        )


__all__ = ["GitSourceError", "GitSourceManager", "SourceDiff", "SyncResult"]
