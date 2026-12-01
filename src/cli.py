"""统一命令行接口（CLI）。

提供覆盖 6 个汉化阶段、组合流水线与辅助诊断工具的现代化命令行入口：
- ``sync-source``         : Stage 1 - Git 克隆/增量拉取 DoL 游戏源码
- ``extract``             : Stage 2 - 提取 ``.twee``/``.js`` 生肉词典（支持 ``--incremental``）
- ``sync-paratranz``      : Stage 3 - 先下载 Paratranz 现有词典与本地生肉比对合并，再用合并结果精准更新 Paratranz（别名 ``upload-paratranz``）
- ``export-i18n``         : Stage 4 - 人工翻译完成后下载最新译文，合并校验并生成 ``data/json/i18n.json``（别名 ``merge-dicts``）
- ``build-release``       : Stage 5 - 触发上游工作流、下载产物并打包普通/polyfill 版 ZIP 与签名 APK
- ``publish-release``     : Stage 6 - 更新贡献者名单、下载页并发布 GitHub Release
- ``pipeline-extract``    : 串联执行 Stage 1 -> 2 -> 3
- ``pipeline-release``    : 串联执行 Stage 4 -> 5 -> 6
- ``update-credits``      : 独立更新 ``CREDITS.md``
- ``update-download-html``: 独立生成 ``.github/pwa/download.html``
- ``changelog``           : ``DoL Changelog.txt`` <-> Paratranz 转换或向 README 插入新更新日志
- ``doctor``              : 检查本地环境、Git、Token 与目录状态

设计说明：
- 无需异步网络 I/O 的子命令（如 ``sync-source`` / ``extract`` / ``doctor`` / ``changelog`` / ``update-download-html``）
  由 :func:`_dispatch_sync` 直接同步执行，避免无谓创建 asyncio 事件循环；
- 涉及并发 HTTP 请求的子命令由 :func:`_dispatch_async` 经 ``asyncio.run`` 执行。
"""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path
from typing import Sequence

from .config import Settings, SourceType
from .log import logger, setup_logger
from .pipeline import LocalizationPipeline
from .release import (
    CreditsGenerator,
    apply_paratranz_to_dol_changelog,
    export_dol_changelog_to_paratranz,
    generate_download_html,
    prepend_readme_changelog,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dol-l10n",
        description="Degrees of Lewdity 汉化自动化工具链 (Git 同步 / 文本提取 / Paratranz / 构建发布)",
    )
    parser.add_argument(
        "--source-type",
        choices=[SourceType.COMMON.value, SourceType.DEV.value],
        default=None,
        help="覆盖 .env 中的 SOURCE_TYPE (common 或 dev)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="指定自定义的 .env 配置文件路径",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="控制台日志输出级别（默认 INFO）",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # Stage 1: sync-source
    p_sync = sub.add_parser("sync-source", help="Stage 1: 使用 Git 克隆或增量拉取 DoL 源码")
    p_sync.add_argument("--reclone", action="store_true", help="若旧目录非 Git 仓库则删除后重新克隆")
    p_sync.add_argument("--force-reset", action="store_true", help="强制 reset --hard 至远端最新提交")

    # Stage 2: extract
    p_ext = sub.add_parser("extract", help="Stage 2: 提取 .twee/.js 可翻译文本为 CSV/JSON 词典")
    p_ext.add_argument("--incremental", action="store_true", help="仅提取自上次 commit 以来变更的文件")
    p_ext.add_argument("--clean", action="store_true", help="提取前清空当前版本输出目录")

    # Stage 3: sync-paratranz (alias: upload-paratranz)
    p_up = sub.add_parser(
        "sync-paratranz",
        aliases=["upload-paratranz"],
        help="Stage 3: 先下载 Paratranz 现有词典与本地生肉比对合并，再用合并结果更新 Paratranz",
    )
    p_up.add_argument("--version", default=None, help="指定词典版本号（默认读取本地游戏版本）")
    p_up.add_argument("--skip-export", action="store_true", help="跳过触发 Paratranz 导出，直接下载最新制品")
    p_up.add_argument("--skip-download", action="store_true", help="跳过下载，复用本地已解压的 Paratranz 目录执行比对合并")
    p_up.add_argument("--skip-merge", action="store_true", help="跳过合并，直接按已生成的 merge_manifest.json 同步（未合并时拒绝上传）")
    p_up.add_argument("--no-archives", action="store_true", help="不同步上传 失效词条/ 与 移除文件/ 归档目录")
    p_up.add_argument("--delete-removed", action="store_true", help="在移除文件归档上传成功后，删除 Paratranz 原路径上的旧文件")
    p_up.add_argument("--no-validate", action="store_true", help="合并时跳过译文语法校验")
    p_up.add_argument("--dry-run", action="store_true", help="先在本地完成比对合并，再仅预览将新建/更新/归档/删除的文件，不修改 Paratranz")

    # Stage 4: merge-dicts (alias: export-i18n)
    p_merge = sub.add_parser(
        "merge-dicts",
        aliases=["export-i18n"],
        help="Stage 4: 待人工汉化完成后下载 Paratranz 最新译文，对齐合并并生成 data/json/i18n.json",
    )
    p_merge.add_argument("--skip-export", action="store_true", help="跳过触发 Paratranz 导出，直接下载最新制品")
    p_merge.add_argument("--skip-download", action="store_true", help="跳过下载，直接合并本地已解压的 Paratranz 目录")
    p_merge.add_argument("--no-validate", action="store_true", help="跳过译文语法校验")

    # Stage 5: build-release
    p_build = sub.add_parser("build-release", help="Stage 5: 触发上游工作流、下载产物并打包 ZIP/APK")
    p_build.add_argument("--skip-i18n-trigger", action="store_true", help="跳过触发 DoL-I18n-Build 工作流")
    p_build.add_argument("--skip-modloader-trigger", action="store_true", help="跳过触发 DoLModLoaderBuild 工作流")
    p_build.add_argument("--no-wait", action="store_true", help="触发工作流后不等待完成")
    p_build.add_argument("--skip-download", action="store_true", help="跳过下载，直接使用本地缓存产物打包")
    p_build.add_argument("--skip-apk", action="store_true", help="跳过 APK 构建，仅构建 ZIP 与模组包")
    p_build.add_argument("--pre", action="store_true", help="为预览版成品追加 -pre 后缀")

    # Stage 6: publish-release
    p_pub = sub.add_parser("publish-release", help="Stage 6: 更新贡献者名单、下载页并发布 GitHub Release")
    p_pub.add_argument("--tag", default=None, help="自定义 Release Tag（默认自动解析 v<game>-chs-<i18n>）")
    p_pub.add_argument("--skip-credits", action="store_true", help="跳过更新 CREDITS.md")
    p_pub.add_argument("--skip-download-html", action="store_true", help="跳过更新 .github/pwa/download.html")
    p_pub.add_argument("--commit-repo", action="store_true", help="自动 git commit 发布仓库变更")
    p_pub.add_argument("--push-repo", action="store_true", help="与 --commit-repo 联用，提交后自动 git push")
    p_pub.add_argument("--publish", action="store_true", help="直接正式发布 Release（默认创建草稿 Draft）")
    p_pub.add_argument("--pre", action="store_true", help="标记 GitHub Release 为 Pre-release")
    p_pub.add_argument("--dry-run", action="store_true", help="演练模式，不写入发布仓库也不调用 GitHub 发布")

    # Composite: pipeline-extract (1 -> 2 -> 3)
    p_pe = sub.add_parser(
        "pipeline-extract",
        help="组合流水线: Stage 1 -> 2 -> 3 (同步源码 -> 提取生肉 -> 下载比对合并并更新 Paratranz)",
    )
    p_pe.add_argument("--reclone", action="store_true", help="若旧目录非 Git 仓库则重新克隆")
    p_pe.add_argument("--incremental", action="store_true", help="启用 Git diff 增量提取与增量比对合并")
    p_pe.add_argument("--no-upload", action="store_true", help="仅执行同步与提取，不执行 Stage 3 Paratranz 比对更新")
    p_pe.add_argument("--skip-download-paratranz", action="store_true", help="Stage 3 跳过重新下载 Paratranz，复用本地已解压词典")
    p_pe.add_argument("--no-archives", action="store_true", help="不同步上传 失效词条/ 与 移除文件/ 归档")
    p_pe.add_argument("--delete-removed", action="store_true", help="归档成功后删除 Paratranz 原路径上的已移除旧文件")
    p_pe.add_argument("--dry-run", action="store_true", help="演练预览，不修改 Paratranz 线上内容")

    # Composite: pipeline-release (4 -> 5 -> 6)
    p_pr = sub.add_parser("pipeline-release", help="组合流水线: Stage 4 -> 5 -> 6 (合并 -> 构建打包 -> 发布)")
    p_pr.add_argument("--skip-download-paratranz", action="store_true", help="跳过下载 Paratranz")
    p_pr.add_argument("--skip-i18n-trigger", action="store_true", help="跳过触发 DoL-I18n-Build 工作流")
    p_pr.add_argument("--skip-modloader-trigger", action="store_true", help="跳过触发 DoLModLoaderBuild 工作流")
    p_pr.add_argument("--skip-apk", action="store_true", help="跳过 APK 构建")
    p_pr.add_argument("--pre", action="store_true", help="作为预览版构建与发布")
    p_pr.add_argument("--skip-credits", action="store_true", help="跳过更新 CREDITS.md")
    p_pr.add_argument("--skip-download-html", action="store_true", help="跳过更新下载页 HTML")
    p_pr.add_argument("--commit-repo", action="store_true", help="自动提交发布仓库变更")
    p_pr.add_argument("--push-repo", action="store_true", help="自动推送发布仓库变更")
    p_pr.add_argument("--publish", action="store_true", help="直接正式发布 Release（默认 Draft）")
    p_pr.add_argument("--dry-run", action="store_true", help="演练模式")

    # Standalone helpers
    sub.add_parser("update-credits", help="独立更新贡献者名单 CREDITS.md")
    sub.add_parser("update-download-html", help="独立生成发布仓库 .github/pwa/download.html")

    p_cl = sub.add_parser("changelog", help="更新日志辅助工具 (DoL Changelog 转换 / README 插入)")
    cl_sub = p_cl.add_subparsers(dest="changelog_action", required=True)
    p_cl_exp = cl_sub.add_parser("export", help="将 DoL Changelog.txt 导出为 Paratranz JSON")
    p_cl_exp.add_argument("--version", default=None, help="指定版本号")
    p_cl_app = cl_sub.add_parser("apply", help="将 Paratranz 已译更新日志还原为中文 TXT")
    p_cl_app.add_argument("--version", default=None, help="指定版本号")
    p_cl_add = cl_sub.add_parser("prepend-readme", help="向发布仓库 README.md 顶部插入一条新版本更新日志")
    p_cl_add.add_argument("--game-version", required=True, help="游戏本体版本号，如 0.5.13.5")
    p_cl_add.add_argument("--chs-version", required=True, help="汉化版本号，如 1.0.2a")
    p_cl_add.add_argument("--item", action="append", default=None, help="更新条目（可重复传入多次）")
    p_cl_add.add_argument("--date", default=None, help="自定义日期，如 2026.11.20")

    sub.add_parser("doctor", help="诊断本地运行环境、依赖工具与配置项")
    return parser


def _dispatch_sync(args: argparse.Namespace, settings: Settings) -> int | None:
    """直接同步执行无需异步事件循环的子命令；若为异步命令则返回 ``None``。"""
    pipeline = LocalizationPipeline(settings)

    if args.command == "sync-source":
        pipeline.stage1_sync_source(reclone=args.reclone, force_reset=args.force_reset)
        return 0

    if args.command == "extract":
        pipeline.stage2_extract(incremental=args.incremental, clean_output=args.clean)
        return 0

    if args.command == "update-download-html":
        generate_download_html(settings)
        return 0

    if args.command == "changelog":
        if args.changelog_action == "export":
            export_dol_changelog_to_paratranz(settings, version=args.version)
            return 0
        if args.changelog_action == "apply":
            apply_paratranz_to_dol_changelog(settings, version=args.version)
            return 0
        if args.changelog_action == "prepend-readme":
            if settings.release_repo_dir is None:
                raise ValueError("未配置 RELEASE_REPO_DIR")
            prepend_readme_changelog(
                settings.release_repo_dir / "README.md",
                game_version=args.game_version,
                chs_version=args.chs_version,
                items=args.item,
                date_str=args.date,
            )
            return 0

    if args.command == "doctor":
        checks = pipeline.run_doctor()
        has_error = False
        for check in checks:
            if check.ok:
                logger.info(f"[OK]   {check.name}: {check.detail}")
            elif check.required:
                has_error = True
                logger.error(f"[FAIL] {check.name}: {check.detail}")
            else:
                logger.warning(f"[WARN] {check.name}: {check.detail}")
        return 1 if has_error else 0

    return None


async def _dispatch_async(args: argparse.Namespace, settings: Settings) -> int:
    pipeline = LocalizationPipeline(settings)

    if args.command in {"sync-paratranz", "upload-paratranz"}:
        _, stats = await pipeline.stage3_sync_paratranz(
            version=args.version,
            trigger_export=not args.skip_export,
            skip_download=args.skip_download,
            skip_merge=args.skip_merge,
            include_archives=not args.no_archives,
            delete_removed=args.delete_removed,
            validate=not args.no_validate,
            dry_run=args.dry_run,
        )
        return 1 if stats.failed else 0

    if args.command in {"merge-dicts", "export-i18n"}:
        await pipeline.stage4_download_and_merge(
            trigger_export=not args.skip_export,
            skip_download=args.skip_download,
            validate=not args.no_validate,
        )
        return 0

    if args.command == "build-release":
        await pipeline.stage5_build_release(
            trigger_i18n=not args.skip_i18n_trigger,
            trigger_modloader=not args.skip_modloader_trigger,
            wait_workflows=not args.no_wait,
            download=not args.skip_download,
            build_apk=not args.skip_apk,
            prerelease=args.pre,
        )
        return 0

    if args.command == "publish-release":
        await pipeline.stage6_publish_release(
            tag=args.tag,
            update_credits=not args.skip_credits,
            update_download_html=not args.skip_download_html,
            commit_repo=args.commit_repo,
            push_repo=args.push_repo,
            draft=not args.publish,
            prerelease=args.pre,
            dry_run=args.dry_run,
        )
        return 0

    if args.command == "pipeline-extract":
        summary = await pipeline.run_extract_pipeline(
            reclone=args.reclone,
            incremental=args.incremental,
            upload=not args.no_upload,
            skip_download_paratranz=args.skip_download_paratranz,
            include_archives=not args.no_archives,
            delete_removed=args.delete_removed,
            dry_run=args.dry_run,
        )
        return 1 if (summary.upload and summary.upload.failed) else 0

    if args.command == "pipeline-release":
        await pipeline.run_release_pipeline(
            skip_download_paratranz=args.skip_download_paratranz,
            trigger_i18n=not args.skip_i18n_trigger,
            trigger_modloader=not args.skip_modloader_trigger,
            build_apk=not args.skip_apk,
            prerelease=args.pre,
            update_credits=not args.skip_credits,
            update_download_html=not args.skip_download_html,
            commit_repo=args.commit_repo,
            push_repo=args.push_repo,
            draft=not args.publish,
            dry_run=args.dry_run,
        )
        return 0

    if args.command == "update-credits":
        await CreditsGenerator(settings).generate(write_to_release_repo=True)
        return 0

    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 主入口函数（可供 ``main.py`` 与 ``pyproject.toml`` 脚本入口调用）。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logger(args.log_level)

    settings = Settings.from_env(
        env_file=args.env_file,
        source_type=args.source_type,
    )

    start = time.perf_counter()
    try:
        sync_code = _dispatch_sync(args, settings)
        code = sync_code if sync_code is not None else asyncio.run(_dispatch_async(args, settings))
    except Exception as exc:
        logger.error(f"执行失败: {exc}")
        return 1
    elapsed = time.perf_counter() - start
    logger.info(f"===== 命令 `{args.command}` 执行结束，耗时 {elapsed:.2f}s (exit={code}) =====")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
