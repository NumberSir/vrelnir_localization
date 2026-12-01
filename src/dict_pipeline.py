"""词典提取、译文合并、i18n.json 构建与本地源码编译流水线。

承担核心文本处理职责：
1. 扫描游戏源码（支持全量或基于 Git diff 的增量文件集合），通过 :class:`ExtractorRegistry`
   提取待翻译文本并输出 Paratranz 兼容的 CSV 及带 ``passage``/``pos`` 元信息的 JSON；
2. 将从 Paratranz 导出的汉化 CSV 合并回新版生肉词典，归档 ``移除文件`` 与 ``失效词条``；
3. 使用 ``orjson`` 高速汇总生成 DoL-I18n-Mod 所需的 ``data/json/i18n.json``；
4. （可选）执行译文质量校验、覆写本地游戏源码、修补样式/版本号并编译独立 HTML。
"""

from __future__ import annotations

import csv
import datetime
import os
import platform
import re
import shutil
import stat
import subprocess
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import orjson

from .config import Settings
from .extractors import ExtractorRegistry, create_default_registry
from .log import logger
from .validators import ValidationIssue, validate_js_content, validate_translation_entry


@dataclass(slots=True)
class ExtractStats:
    """Stage 2 文本提取阶段执行统计。"""

    version: str  # 本次提取对应的游戏版本号
    files_scanned: int = 0  # 扫描的游戏源码文件总数（.twee + .js）
    files_written: int = 0  # 实际产出至少 1 条待翻译文本的词典文件数
    total_entries: int = 0  # 提取出的待翻译文本总条数
    written_csv_files: list[Path] = field(default_factory=list)  # 写出的 CSV 文件路径清单


@dataclass(slots=True)
class MergeManifest:
    """本地生肉词典与 Paratranz 现有汉化词典比对合并后的差异清单。

    该清单会落盘为 ``data/raw_dicts/<branch>/<version>/merge_manifest.json``，用于驱动 Stage 3 安全更新 Paratranz：
    - 仅上传真正发生变化的词典文件，跳过 ``unchanged_files``；
    - 同步归档 ``obsolete_files``（失效词条）与 ``removed_archive_files``（移除文件）；
    - 记录 ``removed_remote_paths`` 供可选清理远端旧文件；
    - 作为安全锁，防止把未经 Paratranz 比对合并的纯生肉词典直接上传覆盖线上译文。
    """

    version: str  # 新版游戏版本号（本地源码）
    old_version: str  # 旧版游戏版本号（Paratranz 项目中记录的上次版本）
    incremental: bool = False  # 本次合并是否处于基于 Git diff 的增量模式
    created_files: list[str] = field(default_factory=list)  # 新版源码新增、Paratranz 尚无的相对 CSV 路径
    updated_files: list[str] = field(default_factory=list)  # 合并后内容相对 Paratranz 发生实质变化的路径
    unchanged_files: list[str] = field(default_factory=list)  # 合并后与 Paratranz 完全一致、无需重复上传的路径
    obsolete_files: list[str] = field(default_factory=list)  # 产出的「失效词条/<old_version>/...」归档文件路径
    removed_archive_files: list[str] = field(default_factory=list)  # 产出的「移除文件/<old_version>/...」归档文件路径
    removed_remote_paths: list[str] = field(default_factory=list)  # 已确认在源码中删除的远端原 CSV 路径

    def to_dict(self) -> dict[str, object]:
        """序列化为可写入 JSON 的字典。"""
        return {
            "version": self.version,
            "old_version": self.old_version,
            "incremental": self.incremental,
            "created_files": self.created_files,
            "updated_files": self.updated_files,
            "unchanged_files": self.unchanged_files,
            "obsolete_files": self.obsolete_files,
            "removed_archive_files": self.removed_archive_files,
            "removed_remote_paths": self.removed_remote_paths,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> MergeManifest:
        """从 ``merge_manifest.json`` 反序列化恢复差异清单。"""
        return cls(
            version=str(data["version"]),
            old_version=str(data.get("old_version", "unknown")),
            incremental=bool(data.get("incremental", False)),
            created_files=[str(x) for x in data.get("created_files", [])],  # type: ignore[union-attr]
            updated_files=[str(x) for x in data.get("updated_files", [])],  # type: ignore[union-attr]
            unchanged_files=[str(x) for x in data.get("unchanged_files", [])],  # type: ignore[union-attr]
            obsolete_files=[str(x) for x in data.get("obsolete_files", [])],  # type: ignore[union-attr]
            removed_archive_files=[str(x) for x in data.get("removed_archive_files", [])],  # type: ignore[union-attr]
            removed_remote_paths=[str(x) for x in data.get("removed_remote_paths", [])],  # type: ignore[union-attr]
        )


@dataclass(slots=True)
class MergeStats:
    """译文合并与 ``i18n.json`` 构建阶段执行统计。"""

    version: str  # 新版游戏版本号
    old_version: str  # Paratranz 旧版本号
    files_merged: int = 0  # 完成逐行比对合并的文件总数
    files_created: int = 0  # 新增词典文件数
    files_updated: int = 0  # 内容有变动的词典文件数
    files_unchanged: int = 0  # 内容无变动的词典文件数
    files_removed: int = 0  # 源码已删除并归档至「移除文件」的文件数
    obsolete_entries: int = 0  # 归档至「失效词条」的旧已译词条总数
    i18n_output_text_count: int = 0  # 写入 i18n.json 的 TypeBOutputText（JS/CSS）条目数
    i18n_story_script_count: int = 0  # 写入 i18n.json 的 TypeBInputStoryScript（Twee Passage）条目数
    validation_issues: list[ValidationIssue] = field(default_factory=list)  # 译文质量校验告警列表
    manifest: MergeManifest | None = None  # 本次合并生成的差异清单对象
    manifest_path: Path | None = None  # ``merge_manifest.json`` 的磁盘路径


def format_version_key_suffix(version: str) -> str:
    """将游戏版本号（如 ``0.5.13.5``）转换为 Paratranz 词条键后缀（如 ``5_13_5``）。"""
    trimmed = version[2:] if version.startswith("0.") else version
    return "_".join(trimmed.split("."))


def _dict_relative_stem(rel_from_game: Path) -> str:
    """生成与 Paratranz 历史目录完全一致的词典相对文件名（不含最终 ``.csv``/``.json`` 后缀）。

    - ``a/b/foo.twee`` -> ``a/b/foo``
    - ``a/b/bar.js`` -> ``a/b/bar.js``
    """
    if rel_from_game.suffix == ".twee":
        return rel_from_game.with_suffix("").as_posix()
    return rel_from_game.as_posix()


def source_path_to_dict_rel_csv(rel_path: Path) -> str:
    """将 Git diff 返回的源码路径（如 ``game/town/park.twee``）转换为词典相对 CSV 路径。"""
    posix = rel_path.as_posix().lstrip("/")
    if posix.startswith("game/"):
        posix = posix[len("game/") :]
    return f"{_dict_relative_stem(Path(posix))}.csv"


def dict_rel_csv_to_source_rel_path(rel_csv: Path) -> Path:
    """将词典相对 CSV 路径还原为 ``game/`` 下的源文件路径。

    - ``a/b/bar.js.csv`` -> ``a/b/bar.js``
    - ``a/b/foo.csv``    -> ``a/b/foo.twee``
    """
    if rel_csv.name.endswith(".js.csv"):
        return rel_csv.with_name(rel_csv.name.removesuffix(".csv"))
    return rel_csv.with_suffix(".twee")


def _split_csv_row(row: list[str]) -> tuple[str, str, str]:
    """按固定三列规范 ``(key, original, translation)`` 解析 CSV 行。

    无论输入是 2 列生肉 ``[key, original]`` 还是 3 列已合并 ``[key, original, translation]``，
    第 2 列（索引 1）始终为英文原文，第 3 列（索引 2）为译文，确保重复合并完全幂等。
    """
    if not row:
        return ("", "", "")
    key = row[0].strip()
    original = row[1].strip() if len(row) >= 2 else ""
    translation = row[2].strip() if len(row) >= 3 else ""
    return (key, original, translation)


def _normalize_row_for_compare(row: list[str]) -> tuple[str, str, str]:
    """将 CSV 行规整为 ``(key, original, translation)`` 三元组用于精准变更比对。"""
    return _split_csv_row(row)


def _read_csv_rows(filepath: Path) -> list[list[str]]:
    """以 ``utf-8-sig`` 安全读取 CSV，自动剥离可能存在的 BOM。"""
    with filepath.open("r", encoding="utf-8-sig", newline="") as fp:
        return [
            [cell.replace("\ufeff", "") for cell in row]
            for row in csv.reader(fp)
            if row
        ]


def _write_csv_rows(filepath: Path, rows: list[list[str] | tuple[str, ...]]) -> None:
    """以原子替换方式写入 UTF-8-SIG CSV，防止中途中断导致文件截断损坏。"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = filepath.with_name(f".{filepath.name}.tmp")
    with tmp_path.open("w", encoding="utf-8-sig", newline="") as fp:
        csv.writer(fp).writerows(rows)
    os.replace(tmp_path, filepath)


def _write_bytes_atomic(filepath: Path, content: bytes) -> None:
    """以原子替换方式写入二进制文件，避免写盘中途退出留下半截 JSON。"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = filepath.with_name(f".{filepath.name}.tmp")
    tmp_path.write_bytes(content)
    os.replace(tmp_path, filepath)


class DictPipeline:
    """词典生成、合并与本地构建流水线。"""

    def __init__(
        self,
        settings: Settings,
        registry: ExtractorRegistry | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry or create_default_registry()

    def get_local_game_version(self) -> str:
        """读取本地游戏目录中的 ``version`` 文件。"""
        version_file = self.settings.game_dir / "version"
        if not version_file.exists():
            raise FileNotFoundError(f"未找到游戏版本文件: {version_file}")
        return version_file.read_text(encoding="utf-8").strip()

    def iter_source_files(self, only_relative_paths: list[Path] | None = None) -> list[Path]:
        """枚举待提取的游戏源码文件。

        Args:
            only_relative_paths: 可选相对路径列表（相对于游戏仓库根目录或 ``game/`` 目录），
                用于增量模式仅处理 Git diff 变更的文件。
        """
        texts_dir = self.settings.game_texts_dir
        if not texts_dir.exists():
            raise FileNotFoundError(f"游戏文本目录不存在: {texts_dir}")

        if only_relative_paths is not None:
            resolved: list[Path] = []
            for rel in only_relative_paths:
                candidate = self.settings.game_dir / rel
                if not candidate.exists():
                    candidate = texts_dir / rel
                if candidate.is_file() and self.registry.supports(candidate):
                    resolved.append(candidate)
            return sorted(set(resolved))

        files: list[Path] = []
        for path in texts_dir.rglob("*"):
            if path.is_file() and self.registry.supports(path):
                files.append(path)
        return sorted(files)

    # ===== Stage 2: 提取生肉词典 =====

    def extract_dicts(
        self,
        *,
        version: str | None = None,
        only_files: list[Path] | None = None,
        clean_output: bool = False,
    ) -> ExtractStats:
        """从游戏源码提取可翻译行，生成 CSV 与 JSON 生肉词典。"""
        resolved_version = version or self.get_local_game_version()
        out_root = self.settings.raw_dict_version_dir(resolved_version)
        csv_game_root = out_root / "csv" / "game"
        json_game_root = out_root / "json" / "game"

        if clean_output and out_root.exists():
            shutil.rmtree(out_root, ignore_errors=True)
        csv_game_root.mkdir(parents=True, exist_ok=True)
        json_game_root.mkdir(parents=True, exist_ok=True)

        source_files = self.iter_source_files(only_files)
        key_suffix = format_version_key_suffix(resolved_version)
        stats = ExtractStats(version=resolved_version, files_scanned=len(source_files))

        logger.info(
            f"===== 开始提取游戏文本 (version={resolved_version}, 待处理文件={len(source_files)}) ..."
        )

        texts_dir = self.settings.game_texts_dir
        for filepath in source_files:
            extractor = self.registry.get(filepath)
            if extractor is None:
                continue

            lines = filepath.read_text(encoding="utf-8").splitlines(keepends=True)
            entries = extractor.extract_entries(lines, filepath)
            if not entries:
                continue

            rel_from_game = filepath.relative_to(texts_dir)
            stem = _dict_relative_stem(rel_from_game)
            csv_path = csv_game_root / f"{stem}.csv"
            json_path = json_game_root / f"{stem}.json"

            csv_rows: list[tuple[str, str]] = []
            json_rows: list[dict[str, object]] = []
            rel_str = rel_from_game.as_posix()

            for entry in entries:
                key = f"{entry.line_number}_{key_suffix}|"
                csv_rows.append((key, entry.text))
                json_rows.append(
                    {
                        "passage": entry.passage,
                        "filepath": rel_str,
                        "key": key,
                        "original": entry.text,
                        "translation": "",
                        "pos": entry.pos,
                    }
                )

            _write_csv_rows(csv_path, csv_rows)
            _write_bytes_atomic(json_path, orjson.dumps(json_rows, option=orjson.OPT_INDENT_2))

            stats.files_written += 1
            stats.total_entries += len(entries)
            stats.written_csv_files.append(csv_path)

        logger.info(
            f"##### 文本提取完成: 扫描 {stats.files_scanned} 个文件，产出 {stats.files_written} 份词典，"
            f"共 {stats.total_entries} 条待翻译记录"
        )
        return stats

    # ===== Stage 3 & Stage 4 核心：比对合并 Paratranz 译文并生成差异清单 / i18n.json =====

    def load_merge_manifest(self, version: str | None = None) -> MergeManifest | None:
        """读取当前版本已落盘的 ``merge_manifest.json``，不存在则返回 ``None``。"""
        resolved_version = version or self.get_local_game_version()
        manifest_path = self.settings.raw_dict_version_dir(resolved_version) / "merge_manifest.json"
        if not manifest_path.exists():
            return None
        return MergeManifest.from_dict(orjson.loads(manifest_path.read_bytes()))

    def merge_paratranz_dicts(
        self,
        *,
        version: str | None = None,
        old_version: str = "unknown",
        validate: bool = True,
        build_i18n: bool = True,
        incremental_changed_csvs: set[str] | None = None,
        incremental_removed_csvs: set[str] | None = None,
    ) -> MergeStats:
        """将 Paratranz 导出的现有汉化 CSV 与本地新版生肉词典进行比对合并。

        合并规则（确保 Paratranz 线上已有译文不因行号偏移丢失）：
        1. 原文未变的词条：沿用 Paratranz 旧 ``key`` 并继承已有译文；
        2. 新版新增的词条：保留新版 ``key``，译文留空等待人工翻译；
        3. 旧版已译但新版已删除的词条：归档到 ``失效词条/<old_version>/<rel_path>``；
        4. 新版源码已删除/重命名的旧文件：归档到 ``移除文件/<old_version>/<rel_path>``；
        5. 新版源码新增的文件：计入 ``created_files``；
        6. 将完整差异写入 ``merge_manifest.json``，供 Stage 3 精准更新 Paratranz。

        Args:
            incremental_changed_csvs: 增量模式下仅需比对的相对 CSV 路径集合（POSIX 风格）。
                若提供此参数，未在集合中的旧文件不会被误判为「移除文件」。
            incremental_removed_csvs: 增量模式下 Git diff 明确删除/重命名走的相对 CSV 路径集合。
        """
        resolved_version = version or self.get_local_game_version()
        utf8_root = self.settings.paratranz_export_dir() / "utf8"
        if not utf8_root.exists():
            raise FileNotFoundError(
                f"未找到 Paratranz 解压目录: {utf8_root}，请先下载汉化词典。"
            )

        raw_root = self.settings.raw_dict_version_dir(resolved_version)
        csv_game_root = raw_root / "csv" / "game"
        json_game_root = raw_root / "json" / "game"
        texts_dir = self.settings.game_texts_dir
        is_incremental = incremental_changed_csvs is not None

        # 非增量全量合并前，先清理该 old_version 遗留的旧归档目录，保证多次运行完全幂等
        if not is_incremental:
            shutil.rmtree(csv_game_root / "失效词条" / old_version, ignore_errors=True)
            shutil.rmtree(csv_game_root / "移除文件" / old_version, ignore_errors=True)

        logger.info(
            f"===== 开始比对并合并 Paratranz 译文 "
            f"(old={old_version} -> new={resolved_version}, incremental={is_incremental}) ..."
        )
        manifest = MergeManifest(
            version=resolved_version,
            old_version=old_version,
            incremental=is_incremental,
        )
        stats = MergeStats(version=resolved_version, old_version=old_version, manifest=manifest)
        seen_old_rel_posix: set[str] = set()

        for old_csv in sorted(utf8_root.rglob("*.csv")):
            rel_path = old_csv.relative_to(utf8_root)
            rel_parts = set(rel_path.parts)
            if "失效词条" in rel_parts or "移除文件" in rel_parts or "更新日志" in rel_parts:
                continue

            rel_posix = rel_path.as_posix()
            seen_old_rel_posix.add(rel_posix)

            # 增量模式下，仅处理 Git diff 中变更或明确删除的文件，避免把未提取的文件误判为移除
            if is_incremental:
                in_changed = rel_posix in (incremental_changed_csvs or set())
                in_removed = rel_posix in (incremental_removed_csvs or set())
                if not in_changed and not in_removed:
                    manifest.unchanged_files.append(rel_posix)
                    stats.files_unchanged += 1
                    continue

            new_csv = csv_game_root / rel_path
            new_json = json_game_root / f"{rel_posix.removesuffix('.csv')}.json"
            source_file = texts_dir / dict_rel_csv_to_source_rel_path(rel_path)

            # 当新版没有对应提取 CSV 时，严格区分「源码文件真正被移除」与「源码仍在但当前无有效可译行」
            if not new_csv.exists():
                old_rows = _read_csv_rows(old_csv)
                if not source_file.exists():
                    # 源码文件在新版本中确实已删除或改名 -> 归档至 移除文件/<old_version>/
                    if old_rows:
                        removed_rel = (Path("移除文件") / old_version / rel_path).as_posix()
                        removed_dst = csv_game_root / removed_rel
                        _write_csv_rows(removed_dst, old_rows)
                        manifest.removed_archive_files.append(removed_rel)
                        manifest.removed_remote_paths.append(rel_posix)
                        stats.files_removed += 1
                else:
                    # 源码文件仍然存在，只是当前无可提取文本（例如原词条被注释/删除）：
                    # 仅将其中真实已翻译过的词条归档至 失效词条/<old_version>/，绝不误判为移除文件
                    obsolete_rows = [
                        row
                        for row in old_rows
                        if (parsed := _split_csv_row(row))[2] and parsed[1] != parsed[2]
                    ]
                    if obsolete_rows:
                        obsolete_rel = (Path("失效词条") / old_version / rel_path).as_posix()
                        obsolete_dst = csv_game_root / obsolete_rel
                        _write_csv_rows(obsolete_dst, obsolete_rows)
                        manifest.obsolete_files.append(obsolete_rel)
                        stats.obsolete_entries += len(obsolete_rows)
                    else:
                        manifest.unchanged_files.append(rel_posix)
                        stats.files_unchanged += 1
                continue

            old_rows = _read_csv_rows(old_csv)
            new_rows = _read_csv_rows(new_csv)
            json_rows: list[dict[str, object]] = (
                orjson.loads(new_json.read_bytes()) if new_json.exists() else []
            )

            # 完整性保护：若 new_csv 曾因异常中断被截断而少于同路径 new_json 的完整提取记录，
            # 自动从 new_json 恢复完整条目，避免把未写入的正常词条大批量误判为「失效词条」
            if json_rows and len(new_rows) < len(json_rows):
                logger.warning(
                    f"\t检测到 {rel_posix} 的 CSV 条数 ({len(new_rows)}) 少于 JSON ({len(json_rows)})，"
                    f"疑似上次写入被中断，已自动从 JSON 恢复完整条目参与比对。"
                )
                new_rows = [
                    [
                        str(item.get("key", "")),
                        str(item.get("original", "")),
                        str(item.get("translation", "")),
                    ]
                    if item.get("translation")
                    else [str(item.get("key", "")), str(item.get("original", ""))]
                    for item in json_rows
                ]

            # 构建旧原文 -> 旧 (key, translation) 映射（固定以列 1 作为英文原文，确保多次合并幂等）
            old_map_by_en: dict[str, tuple[str, str]] = {}
            for row in old_rows:
                old_key, old_en, old_zh = _split_csv_row(row)
                if old_en:
                    old_map_by_en[old_en] = (old_key, old_zh)

            new_ens: set[str] = set()
            merged_rows: list[list[str]] = []

            # 1. 未变原文继承旧键名与已有译文，新增原文保留新版键名
            for idx, row in enumerate(new_rows):
                new_key, en, existing_zh = _split_csv_row(row)
                if not en:
                    continue
                new_ens.add(en)

                matched = old_map_by_en.get(en)
                if matched is not None:
                    old_key, old_zh = matched
                    final_key = old_key
                    final_zh = old_zh or existing_zh
                else:
                    final_key = new_key
                    final_zh = existing_zh

                if final_zh:
                    merged_rows.append([final_key, en, final_zh])
                else:
                    merged_rows.append([final_key, en])

                if idx < len(json_rows):
                    json_rows[idx]["key"] = final_key
                    json_rows[idx]["translation"] = final_zh

                if validate and final_zh:
                    issues = validate_translation_entry(
                        en,
                        final_zh,
                        filepath=rel_posix,
                        project_id=self.settings.paratranz_project_id,
                    )
                    stats.validation_issues.extend(issues)

            # 2. 收集旧词典中已译、且其英文原文确实不再存在于新版中的词条 -> 归档至 失效词条/<old_version>/
            obsolete_rows: list[list[str]] = []
            for row in old_rows:
                _, old_en, old_zh = _split_csv_row(row)
                if not old_zh or old_en == old_zh:
                    continue
                if old_en not in new_ens:
                    obsolete_rows.append(row)

            # 比对合并后内容与线上旧文件是否实质变化
            old_norm = [_split_csv_row(r) for r in old_rows]
            new_norm = [_split_csv_row(r) for r in merged_rows]
            if old_norm == new_norm:
                manifest.unchanged_files.append(rel_posix)
                stats.files_unchanged += 1
            else:
                manifest.updated_files.append(rel_posix)
                stats.files_updated += 1

            _write_csv_rows(new_csv, merged_rows)
            if new_json.exists():
                _write_bytes_atomic(new_json, orjson.dumps(json_rows, option=orjson.OPT_INDENT_2))

            if obsolete_rows:
                obsolete_rel = (Path("失效词条") / old_version / rel_path).as_posix()
                obsolete_dst = csv_game_root / obsolete_rel
                _write_csv_rows(obsolete_dst, obsolete_rows)
                manifest.obsolete_files.append(obsolete_rel)
                stats.obsolete_entries += len(obsolete_rows)

            stats.files_merged += 1

        # 3. 识别本地新提取但 Paratranz 尚不存在的新文件
        if csv_game_root.exists():
            for new_csv in sorted(csv_game_root.rglob("*.csv")):
                rel_path = new_csv.relative_to(csv_game_root)
                if "失效词条" in rel_path.parts or "移除文件" in rel_path.parts:
                    continue
                rel_posix = rel_path.as_posix()
                if is_incremental and rel_posix not in (incremental_changed_csvs or set()):
                    continue
                if rel_posix not in seen_old_rel_posix:
                    manifest.created_files.append(rel_posix)
                    stats.files_created += 1

        # 4. 持久化差异清单 merge_manifest.json
        manifest_path = raw_root / "merge_manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_bytes(orjson.dumps(manifest.to_dict(), option=orjson.OPT_INDENT_2))
        stats.manifest_path = manifest_path

        # 5. 按需汇总全部 JSON 生成 data/json/i18n.json
        if build_i18n:
            out_count, story_count = self.build_i18n_json(resolved_version)
            stats.i18n_output_text_count = out_count
            stats.i18n_story_script_count = story_count

        logger.info(
            f"##### 比对合并完成: 新增 {stats.files_created} / 更新 {stats.files_updated} / "
            f"未变 {stats.files_unchanged} / 移除 {stats.files_removed} / 失效词条 {stats.obsolete_entries} 条"
            + (
                f" | i18n.json(JS={stats.i18n_output_text_count}, Twee={stats.i18n_story_script_count})"
                if build_i18n
                else ""
            )
        )
        if stats.validation_issues:
            logger.warning(f"检测到 {len(stats.validation_issues)} 条潜在译文语法问题，请核查。")
        return stats

    def build_i18n_json(self, version: str | None = None) -> tuple[int, int]:
        """汇总版本目录下所有 JSON 词典，生成 DoL-I18n-Mod 规范的 ``data/json/i18n.json``。"""
        resolved_version = version or self.get_local_game_version()
        json_game_root = self.settings.raw_dict_version_dir(resolved_version) / "json" / "game"
        if not json_game_root.exists():
            raise FileNotFoundError(f"JSON 词典目录不存在: {json_game_root}")

        output_text: list[dict[str, object]] = []
        story_script: list[dict[str, object]] = []

        for json_file in sorted(json_game_root.rglob("*.json")):
            items: list[dict[str, object]] = orjson.loads(json_file.read_bytes())
            for data in items:
                original = str(data.get("original", ""))
                translation = str(data.get("translation", ""))
                if not translation or original == translation:
                    continue

                filepath_str = str(data.get("filepath", ""))
                filename = Path(filepath_str).name
                entry: dict[str, object] = {
                    "f": original,
                    "t": translation,
                    "pos": data.get("pos", 0),
                    "fileName": filename,
                }
                if filename.endswith(".js"):
                    entry["js"] = True
                elif filename.endswith(".css"):
                    entry["css"] = True

                passage = data.get("passage")
                if passage:
                    entry["pN"] = passage
                    story_script.append(entry)
                else:
                    output_text.append(entry)

        payload = {
            "typeB": {
                "TypeBOutputText": output_text,
                "TypeBInputStoryScript": story_script,
            }
        }
        self.settings.i18n_json_file.parent.mkdir(parents=True, exist_ok=True)
        self.settings.i18n_json_file.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
        return len(output_text), len(story_script)

    # ===== 可选本地覆写、编译与打包流程 =====

    def apply_dicts_to_source(
        self,
        *,
        version: str | None = None,
        blacklist_dirs: list[str] | None = None,
        blacklist_files: list[str] | None = None,
        validate_js: bool = True,
        open_issues_in_browser: bool = False,
    ) -> list[ValidationIssue]:
        """将合并后的中文词典直接覆写到本地游戏源码文件（用于本地编译预览）。"""
        resolved_version = version or self.get_local_game_version()
        csv_game_root = self.settings.raw_dict_version_dir(resolved_version) / "csv" / "game"
        texts_dir = self.settings.game_texts_dir
        bl_dirs = blacklist_dirs or []
        bl_files = blacklist_files or []

        all_issues: list[ValidationIssue] = []
        logger.info(f"===== 开始将译文覆写到本地游戏源码 ({texts_dir}) ...")

        for csv_file in sorted(csv_game_root.rglob("*.csv")):
            rel_path = csv_file.relative_to(csv_game_root)
            if "失效词条" in rel_path.parts or "移除文件" in rel_path.parts:
                continue
            if any(d in rel_path.as_posix() for d in bl_dirs):
                continue
            if any(f in csv_file.name for f in bl_files):
                continue

            if csv_file.name.endswith(".js.csv"):
                target_rel = rel_path.with_name(csv_file.name.removesuffix(".csv"))
            else:
                target_rel = rel_path.with_suffix(".twee")

            target_file = texts_dir / target_rel
            if not target_file.exists():
                continue

            raw_lines = target_file.read_text(encoding="utf-8").splitlines(keepends=True)
            unmatched_lines = list(raw_lines)

            for row in _read_csv_rows(csv_file):
                _, en, zh = _split_csv_row(row)
                if not en or not zh:
                    continue
                zh = re.sub(r"^“", '"', zh)
                zh = re.sub(r"”$", '"', zh)

                issues = validate_translation_entry(
                    en,
                    zh,
                    filepath=target_rel.as_posix(),
                    project_id=self.settings.paratranz_project_id,
                )
                for issue in issues:
                    all_issues.append(issue)
                    logger.warning(f"\t!!! {issue.message}: {en} | {zh} | {issue.paratranz_url or ''}")
                    if open_issues_in_browser and issue.paratranz_url:
                        webbrowser.open(issue.paratranz_url)

                for idx, target_line in enumerate(unmatched_lines):
                    if target_line.strip() == en:
                        raw_lines[idx] = target_line.replace(en, zh).replace(" \n", "\n").lstrip(" ")
                        unmatched_lines[idx] = ""

            new_content = "".join(raw_lines)
            if validate_js and target_file.suffix == ".js":
                err = validate_js_content(new_content, target_file)
                if err:
                    logger.error(f"JS 语法校验失败: {err}")

            target_file.write_text(new_content, encoding="utf-8")

        logger.info(f"##### 本地源码覆写完成，共产生 {len(all_issues)} 条校验告警")
        return all_issues

    def patch_css(self) -> None:
        """修补中文排版相关 CSS 样式与硬编码单位文本。"""
        base_css = self.settings.game_css_dir / "base.css"
        if not base_css.exists():
            return
        lines = base_css.read_text(encoding="utf-8").splitlines(keepends=True)
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if stripped == "max-height: 2.4em;":
                lines[idx] = line.replace("2.4em;", "7em;")
            elif stripped == 'content: " months";':
                lines[idx] = line.replace(" months", "月数")
            elif stripped == 'content: " weeks";':
                lines[idx] = line.replace(" weeks", "周数")
                break
        base_css.write_text("".join(lines), encoding="utf-8")

    def replace_banner(self) -> None:
        """替换汉化版游戏头图。"""
        src = self.settings.data_dir / "img" / "banner.png"
        dst = self.settings.game_dir / "img" / "misc" / "banner.png"
        if src.exists() and dst.parent.exists():
            shutil.copyfile(src, dst)

    def update_game_version(self, chs_version: str) -> None:
        """修改 ``sugarcubeConfig.js`` 中的 ``versionName``。"""
        cfg_file = self.settings.game_texts_dir / "01-config" / "sugarcubeConfig.js"
        if not cfg_file.exists():
            return
        lines = cfg_file.read_text(encoding="utf-8").splitlines(keepends=True)
        for idx, line in enumerate(lines):
            if "versionName: " in line.strip():
                indent = line[: len(line) - len(line.lstrip())]
                lines[idx] = f'{indent}versionName: "{chs_version}",\n'
                break
        cfg_file.write_text("".join(lines), encoding="utf-8")

    def compile_game(self) -> Path:
        """调用源码自带编译脚本生成单文件 HTML，并阻塞等待其可靠完成。"""
        logger.info("===== 开始编译本地游戏 HTML ...")
        sys_name = platform.system()
        if sys_name == "Windows":
            script = self.settings.game_dir / "compile.bat"
            subprocess.run([str(script)], cwd=str(self.settings.game_dir), check=True)
        elif sys_name == "Linux":
            arch = platform.architecture()[0]
            tweego_exe = "tweego_linux86" if arch == "32bit" else "tweego_linux64"
            tweego_path = self.settings.game_dir / "devTools" / "tweego" / tweego_exe
            compile_sh = self.settings.game_dir / "compile.sh"
            for exe in (tweego_path, compile_sh):
                if exe.exists():
                    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
            subprocess.run(
                ["bash", "./compile.sh"],
                cwd=str(self.settings.game_dir),
                env=os.environ.copy(),
                check=True,
            )
        else:
            raise RuntimeError(f"暂不支持的操作系统: {sys_name}")

        out_html = self.settings.game_dir / "Degrees of Lewdity VERSION.html"
        logger.info(f"##### 游戏编译完成: {out_html}")
        return out_html

    def package_standalone_zip(self, chs_version: str = "chs") -> Path:
        """将本地编译版 HTML、样式、资源与协议文件打包为独立 ZIP。"""
        today = datetime.datetime.now().strftime("%Y%m%d")
        out_zip = self.settings.game_dir / f"dol-{chs_version}-{today}.zip"
        with ZipFile(out_zip, "w", compression=ZIP_DEFLATED, compresslevel=9) as zfp:
            for filepath in sorted(self.settings.game_dir.rglob("*")):
                if not filepath.is_file():
                    continue
                rel = filepath.relative_to(self.settings.game_dir)
                if (
                    filepath.name in {"Degrees of Lewdity VERSION.html", "style.css"}
                    or rel == Path("LICENSE")
                    or (rel.parts and rel.parts[0] == "img")
                ):
                    zfp.write(filepath, arcname=rel.as_posix())
        logger.info(f"##### 本地独立 ZIP 打包完成: {out_zip}")
        return out_zip


__all__ = [
    "DictPipeline",
    "ExtractStats",
    "MergeManifest",
    "MergeStats",
    "format_version_key_suffix",
    "source_path_to_dict_rel_csv",
]
