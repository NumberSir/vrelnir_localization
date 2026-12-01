"""6 阶段端到端汉化自动化流水线编排器。

将整个 DoL 本地化工作流清晰划分为 6 个可独立运行、亦可串联编排的阶段：
1. ``stage1_sync_source``       — 通过 Git 克隆/增量拉取 ``Degrees-of-Lewdity`` 源码并计算 diff；
2. ``stage2_extract``           — 提取 ``.twee`` / ``.js`` 文本为本地生肉 CSV/JSON 词典（支持增量）；
3. ``stage3_sync_paratranz``    — 先下载 Paratranz 现有汉化词典，与本地生肉词典比对合并
   （保留未变词条的旧 key 与译文、归档 ``失效词条`` 与 ``移除文件``），再将合并后的变动文件与归档更新至 Paratranz；
4. ``stage4_download_and_merge``— 待人工汉化完成后，再次从 Paratranz 下载最新译文并合并生成 ``data/json/i18n.json``；
5. ``stage5_build_release``     — 自动触发并等待上游工作流，下载产物并打包 ZIP 与签名 APK；
6. ``stage6_publish_release``   — 自动更新 ``CREDITS.md``、``download.html``、生成公告并发布 GitHub Release。
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .dict_pipeline import (
    DictPipeline,
    ExtractStats,
    MergeManifest,
    MergeStats,
    source_path_to_dict_rel_csv,
)
from .extractors import ExtractorRegistry, create_default_registry
from .git_source import GitSourceManager, SourceDiff, SyncResult
from .log import logger
from .paratranz import ParatranzClient, UploadStats
from .release import (
    CreditsGenerator,
    PublishResult,
    ReleasePackager,
    ReleasePublisher,
    ReleaseVersions,
    generate_download_html,
)
from .workflows import GitHubWorkflowAutomation, WorkflowRunResult


@dataclass(slots=True)
class DoctorCheck:
    """单项运行环境诊断结果（供 ``doctor`` 子命令逐项输出状态）。"""

    name: str  # 检查项名称（如 Python 版本 / Git 命令 / Token 等）
    ok: bool  # 是否通过检查
    detail: str  # 具体版本、路径或修复提示信息
    required: bool = True  # True 表示强依赖项（未通过时 doctor 返回非零退出码）；False 仅打印告警


@dataclass(slots=True)
class ExtractPipelineSummary:
    """阶段 1~3 串联执行摘要（同步源码 -> 提取生肉 -> 下载比对合并并更新 Paratranz）。"""

    sync: SyncResult | None = None  # Stage 1 Git 同步结果
    extract: ExtractStats | None = None  # Stage 2 文本提取统计
    merge: MergeStats | None = None  # Stage 3 上传前的 Paratranz 比对合并统计
    upload: UploadStats | None = None  # Stage 3 按合并清单更新 Paratranz 的上传统计


@dataclass(slots=True)
class ReleasePipelineSummary:
    """阶段 4~6 串联执行摘要（导出 i18n.json -> 触发上游构建打包 -> 更新网页/名单并发布）。"""

    merge: MergeStats | None = None  # Stage 4 最终译文合并与 i18n.json 生成统计
    workflows: list[WorkflowRunResult] = field(default_factory=list)  # Stage 5 触发的上游 Actions 运行结果
    versions: ReleaseVersions | None = None  # Stage 5 解析出的三组版本号与发布 Tag
    credits_files: list[Path] = field(default_factory=list)  # Stage 6 写出的 CREDITS.md 文件列表
    download_html: Path | None = None  # Stage 6 渲染的 .github/pwa/download.html 路径
    publish: PublishResult | None = None  # Stage 6 GitHub Release 发布结果


class LocalizationPipeline:
    """Degrees-of-Lewdity 本地化端到端编排器。"""

    def __init__(
        self,
        settings: Settings | None = None,
        registry: ExtractorRegistry | None = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.registry = registry or create_default_registry()
        self.git_source = GitSourceManager(self.settings)
        self.dict_pipeline = DictPipeline(self.settings, registry=self.registry)
        self.packager = ReleasePackager(self.settings)
        self.publisher = ReleasePublisher(self.settings)

    # ===== Stage 1: Git 同步游戏源码 =====

    def stage1_sync_source(
        self,
        *,
        reclone: bool = False,
        force_reset: bool = False,
    ) -> SyncResult:
        """阶段 1：通过 Git 同步游戏源代码仓库并计算增量 diff。"""
        return self.git_source.sync(reclone=reclone, force_reset=force_reset)

    # ===== Stage 2: 提取汉化文本 =====

    def stage2_extract(
        self,
        *,
        incremental: bool = False,
        diff: SourceDiff | None = None,
        clean_output: bool = False,
    ) -> ExtractStats:
        """阶段 2：从源码提取可翻译文本，生成 CSV 与 JSON 生肉词典。"""
        only_files: list[Path] | None = None
        if incremental:
            resolved_diff = diff
            if resolved_diff is None:
                prev = self.git_source.read_recorded_commit()
                resolved_diff = self.git_source.get_diff(prev)
            if not resolved_diff.is_full_sync:
                only_files = resolved_diff.changed_files
                logger.info(f"增量提取模式: 仅处理 {len(only_files)} 个变更文件")

        return self.dict_pipeline.extract_dicts(
            only_files=only_files,
            clean_output=clean_output and not incremental,
        )

    # ===== Stage 3: 先下载 Paratranz 现有词典比对合并，再用合并结果更新 Paratranz =====

    async def stage3_sync_paratranz(
        self,
        *,
        version: str | None = None,
        trigger_export: bool = True,
        skip_download: bool = False,
        skip_merge: bool = False,
        diff: SourceDiff | None = None,
        incremental: bool = False,
        include_archives: bool = True,
        delete_removed: bool = False,
        validate: bool = True,
        dry_run: bool = False,
    ) -> tuple[MergeStats | None, UploadStats]:
        """阶段 3：下载 Paratranz 现有汉化词典 -> 与本地生肉词典比对合并 -> 用合并结果更新 Paratranz。

        严禁直接上传未经比对合并的纯生肉词典（否则行号变动会导致 Paratranz 原有译文因 key 失配丢失）。
        """
        resolved_version = version or self.dict_pipeline.get_local_game_version()
        csv_game_root = self.settings.raw_dict_version_dir(resolved_version) / "csv" / "game"
        merge_stats: MergeStats | None = None

        async with ParatranzClient(self.settings) as pt:
            if not skip_merge:
                if not csv_game_root.exists():
                    logger.info("未发现当前版本生肉词典，先自动执行文本提取 ...")
                    self.stage2_extract(incremental=incremental, diff=diff)

                if not skip_download:
                    await pt.download_and_extract(trigger=trigger_export)

                old_version = "unknown"
                if self.settings.paratranz_token:
                    try:
                        old_version = await pt.get_current_version()
                    except Exception as exc:
                        logger.warning(f"获取 Paratranz 项目版本号失败，将使用默认值: {exc}")

                inc_changed: set[str] | None = None
                inc_removed: set[str] | None = None
                if incremental and diff is not None and not diff.is_full_sync:
                    inc_changed = {source_path_to_dict_rel_csv(p) for p in diff.changed_files}
                    inc_removed = {source_path_to_dict_rel_csv(p) for p in diff.removed_files}

                merge_stats = self.dict_pipeline.merge_paratranz_dicts(
                    version=resolved_version,
                    old_version=old_version,
                    validate=validate,
                    build_i18n=False,
                    incremental_changed_csvs=inc_changed,
                    incremental_removed_csvs=inc_removed,
                )
                manifest = merge_stats.manifest
            else:
                manifest = self.dict_pipeline.load_merge_manifest(resolved_version)

            if manifest is None:
                raise RuntimeError(
                    f"版本 {resolved_version} 尚未与 Paratranz 现有词典执行比对合并（缺少 merge_manifest.json）。\n"
                    "为防止破坏 Paratranz 上已有译文的 key 映射，禁止直接上传未经合并的生肉词典；"
                    "请去掉 --skip-merge 让脚本自动下载并合并后再更新。"
                )

            upload_stats = await pt.sync_merged_manifest(
                csv_game_root,
                manifest,
                include_archives=include_archives,
                delete_removed=delete_removed,
                dry_run=dry_run,
            )
            return merge_stats, upload_stats

    async def stage3_upload_paratranz(
        self,
        *,
        version: str | None = None,
        trigger_export: bool = True,
        skip_download: bool = False,
        skip_merge: bool = False,
        diff: SourceDiff | None = None,
        incremental: bool = False,
        include_archives: bool = True,
        delete_removed: bool = False,
        validate: bool = True,
        dry_run: bool = False,
    ) -> UploadStats:
        """``stage3_sync_paratranz`` 的兼容别名，返回 :class:`UploadStats`。"""
        _, upload_stats = await self.stage3_sync_paratranz(
            version=version,
            trigger_export=trigger_export,
            skip_download=skip_download,
            skip_merge=skip_merge,
            diff=diff,
            incremental=incremental,
            include_archives=include_archives,
            delete_removed=delete_removed,
            validate=validate,
            dry_run=dry_run,
        )
        return upload_stats

    # ===== Stage 4: 下载 Paratranz 译文并合并生成 i18n.json =====

    async def stage4_download_and_merge(
        self,
        *,
        trigger_export: bool = True,
        skip_download: bool = False,
        ensure_raw_dicts: bool = True,
        validate: bool = True,
    ) -> MergeStats:
        """阶段 4：下载 Paratranz 汉化包，合并词典并构建 ``data/json/i18n.json``。"""
        version = self.dict_pipeline.get_local_game_version()
        raw_csv_dir = self.settings.raw_dict_version_dir(version) / "csv" / "game"
        if ensure_raw_dicts and not raw_csv_dir.exists():
            logger.info("未发现当前版本生肉词典，先自动执行文本提取 ...")
            self.dict_pipeline.extract_dicts(version=version)

        old_version = "unknown"
        async with ParatranzClient(self.settings) as pt:
            if not skip_download:
                await pt.download_and_extract(trigger=trigger_export)
            if self.settings.paratranz_token:
                try:
                    old_version = await pt.get_current_version()
                except Exception as exc:
                    logger.warning(f"获取 Paratranz 项目版本号失败，将使用默认值: {exc}")

        return self.dict_pipeline.merge_paratranz_dicts(
            version=version,
            old_version=old_version,
            validate=validate,
        )

    # ===== Stage 5: 触发上游工作流 + 下载产物 + 打包 ZIP/APK =====

    async def stage5_build_release(
        self,
        *,
        trigger_i18n: bool = True,
        trigger_modloader: bool = True,
        wait_workflows: bool = True,
        download: bool = True,
        build_apk: bool = True,
        prerelease: bool = False,
    ) -> tuple[list[WorkflowRunResult], ReleaseVersions]:
        """阶段 5：触发并等待上游工作流，下载构建产物并组装成品 ZIP 与 APK。"""
        wf_results: list[WorkflowRunResult] = []
        if trigger_i18n or trigger_modloader:
            async with GitHubWorkflowAutomation(self.settings) as wf:
                wf_results = await wf.trigger_all_upstream_builds(
                    trigger_i18n=trigger_i18n,
                    trigger_modloader=trigger_modloader,
                    wait=wait_workflows,
                )

        versions = await self.packager.build_all_packages(
            download=download,
            build_apk=build_apk,
            prerelease=prerelease,
        )
        return wf_results, versions

    # ===== Stage 6: 更新贡献者名单、下载页并发布 GitHub Release =====

    async def stage6_publish_release(
        self,
        *,
        tag: str | None = None,
        update_credits: bool = True,
        update_download_html: bool = True,
        commit_repo: bool = False,
        push_repo: bool = False,
        draft: bool = True,
        prerelease: bool = False,
        dry_run: bool = False,
    ) -> tuple[list[Path], Path | None, PublishResult]:
        """阶段 6：更新贡献者名单、下载页面、发布仓库提交并创建 GitHub Release。"""
        credits_written: list[Path] = []
        if update_credits:
            generator = CreditsGenerator(self.settings)
            credits_written = await generator.generate(write_to_release_repo=not dry_run)

        html_out: Path | None = None
        if update_download_html:
            if dry_run:
                logger.info("[DRY-RUN] 跳过覆写发布仓库 .github/pwa/download.html")
            else:
                html_out = generate_download_html(self.settings)

        resolved_tag = tag
        if not resolved_tag:
            try:
                versions = self.packager.resolve_versions()
                resolved_tag = versions.release_tag
            except FileNotFoundError:
                game_ver = self.dict_pipeline.get_local_game_version()
                chs_ver = self.settings.chinese_version or "dev"
                resolved_tag = f"v{game_ver}-chs-{chs_ver}"

        if commit_repo:
            self.publisher.commit_release_repo(
                message=f"chore(release): update credits and download page for {resolved_tag}",
                push=push_repo,
                dry_run=dry_run,
            )

        github_note, discord_path = self.publisher.generate_notes()
        publish_result = self.publisher.create_github_release(
            tag=resolved_tag,
            release_note=github_note,
            draft=draft,
            prerelease=prerelease,
            dry_run=dry_run,
        )
        publish_result.discord_note_path = discord_path
        return credits_written, html_out, publish_result

    # ===== 组合流水线 =====

    async def run_extract_pipeline(
        self,
        *,
        reclone: bool = False,
        incremental: bool = False,
        upload: bool = True,
        skip_download_paratranz: bool = False,
        include_archives: bool = True,
        delete_removed: bool = False,
        dry_run: bool = False,
    ) -> ExtractPipelineSummary:
        """一键执行 Stage 1 -> Stage 2 -> Stage 3（同步源码 -> 提取生肉 -> 下载比对合并并更新 Paratranz）。"""
        summary = ExtractPipelineSummary()
        summary.sync = self.stage1_sync_source(reclone=reclone)
        summary.extract = self.stage2_extract(
            incremental=incremental,
            diff=summary.sync.diff,
            clean_output=not incremental,
        )
        if upload:
            summary.merge, summary.upload = await self.stage3_sync_paratranz(
                version=summary.extract.version,
                skip_download=skip_download_paratranz,
                diff=summary.sync.diff,
                incremental=incremental,
                include_archives=include_archives,
                delete_removed=delete_removed,
                dry_run=dry_run,
            )
        return summary

    async def run_release_pipeline(
        self,
        *,
        skip_download_paratranz: bool = False,
        trigger_i18n: bool = True,
        trigger_modloader: bool = True,
        build_apk: bool = True,
        prerelease: bool = False,
        update_credits: bool = True,
        update_download_html: bool = True,
        commit_repo: bool = False,
        push_repo: bool = False,
        draft: bool = True,
        dry_run: bool = False,
    ) -> ReleasePipelineSummary:
        """一键执行 Stage 4 -> Stage 5 -> Stage 6（下载合并 -> 触发构建与打包 -> 发布）。"""
        summary = ReleasePipelineSummary()
        summary.merge = await self.stage4_download_and_merge(
            skip_download=skip_download_paratranz
        )
        summary.workflows, summary.versions = await self.stage5_build_release(
            trigger_i18n=trigger_i18n and not dry_run,
            trigger_modloader=trigger_modloader and not dry_run,
            download=not dry_run,
            build_apk=build_apk and not dry_run,
            prerelease=prerelease,
        )
        summary.credits_files, summary.download_html, summary.publish = (
            await self.stage6_publish_release(
                tag=summary.versions.release_tag if summary.versions else None,
                update_credits=update_credits,
                update_download_html=update_download_html,
                commit_repo=commit_repo,
                push_repo=push_repo,
                draft=draft,
                prerelease=prerelease,
                dry_run=dry_run,
            )
        )
        return summary

    # ===== 环境自检 =====

    def run_doctor(self) -> list[DoctorCheck]:
        """检查本地运行环境、密钥配置、外部命令与仓库目录是否就绪。"""
        checks: list[DoctorCheck] = []
        checks.append(
            DoctorCheck(
                name="Python 版本",
                ok=sys.version_info >= (3, 11),
                detail=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} (需要 >= 3.11)",
            )
        )
        checks.append(
            DoctorCheck(
                name="Git 命令",
                ok=shutil.which("git") is not None,
                detail=shutil.which("git") or "未在 PATH 中找到 git",
            )
        )
        checks.append(
            DoctorCheck(
                name="PARATRANZ_TOKEN",
                ok=bool(self.settings.paratranz_token),
                detail="已配置" if self.settings.paratranz_token else "未配置（Stage 3/4/Credits 需要）",
            )
        )
        checks.append(
            DoctorCheck(
                name="GITHUB_ACCESS_TOKEN",
                ok=bool(self.settings.github_token),
                detail="已配置" if self.settings.github_token else "未配置（Stage 5/6 需要）",
            )
        )
        checks.append(
            DoctorCheck(
                name="游戏源码目录",
                ok=self.settings.game_dir.exists(),
                detail=(
                    f"{self.settings.game_dir} ({'Git 仓库' if self.git_source.is_git_repo else '非 Git 目录，建议 --reclone'})"
                    if self.settings.game_dir.exists()
                    else f"尚未克隆: {self.settings.game_dir}"
                ),
                required=False,
            )
        )
        release_dir = self.settings.release_repo_dir
        checks.append(
            DoctorCheck(
                name="本地发布仓库",
                ok=bool(release_dir and release_dir.exists()),
                detail=str(release_dir) if release_dir else "未配置 RELEASE_REPO_DIR",
                required=False,
            )
        )
        checks.append(
            DoctorCheck(
                name="下载页模板",
                ok=(self.settings.templates_dir / "download.html").exists(),
                detail=str(self.settings.templates_dir / "download.html"),
            )
        )
        checks.append(
            DoctorCheck(
                name="APK 构建工具 (Node.js / Java)",
                ok=shutil.which("node") is not None and shutil.which("java") is not None,
                detail=f"node={'OK' if shutil.which('node') else '缺失'}, java={'OK' if shutil.which('java') else '缺失'}",
                required=False,
            )
        )
        checks.append(
            DoctorCheck(
                name="APK 签名密钥",
                ok=self.settings.keystore_path.exists() and bool(self.settings.keystore_password),
                detail=f"keystore={self.settings.keystore_path.name} ({'存在' if self.settings.keystore_path.exists() else '不存在'})",
                required=False,
            )
        )
        return checks


__all__ = [
    "DoctorCheck",
    "ExtractPipelineSummary",
    "LocalizationPipeline",
    "ReleasePipelineSummary",
]
