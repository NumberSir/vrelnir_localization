"""Twee 变量与 ``<<set>>``/``<<run>>`` 宏分析工具。

说明（重构背景）：
- 旧版存在模块级全局缓存 ``set_CONTENTS``、未随源码更新清理的 ``setto/_set_contents.json``、
  硬编码绝对路径与 ``common`` 分支目录，以及 ``len(all_set_contents) < 2`` 导致单条宏文件被跳过等缺陷，
  造成在主流程中无法得到预期结果、必须人工单独运行。
- 重构后，主文本提取流程（:class:`src.extractors.twee.TweeExtractor`）已改为在内存中逐文件直接分析
  ``<<set>>``/``<<run>>``，不再依赖本脚本提前生成缓存文件。
- 本工具保留为独立的变量统计与排查脚本：默认每次实时扫描当前配置的 ``common``/``dev`` 源码目录，
  统一使用相对 POSIX 路径，彻底消除脏缓存与跨机器路径失效问题。
"""

from __future__ import annotations

import re
from pathlib import Path

import orjson

from src.config import Settings
from src.extractors.twee import RE_SET_RUN_MACRO, is_translatable_set_or_run_line
from src.log import logger

SELF_ROOT = Path(__file__).resolve().parent
RE_VARS = re.compile(r"([$_][$A-Z_a-z][$0-9A-Z_a-z]*)")


class VariablesProcess:
    """Twee 变量与 ``<<set>>``/``<<run>>`` 宏独立扫描分析器。"""

    def __init__(self, settings: Settings | None = None, game_texts_dir: Path | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.game_texts_dir = Path(game_texts_dir) if game_texts_dir else self.settings.game_texts_dir
        self._all_file_paths: list[Path] = []

    def fetch_all_file_paths(self) -> list[Path]:
        """收集当前配置分支 ``game/`` 目录下的全部 ``.twee`` 文件路径（按字典序稳定排序）。"""
        if not self.game_texts_dir.exists():
            raise FileNotFoundError(f"游戏文本目录不存在: {self.game_texts_dir}")
        self._all_file_paths = sorted(self.game_texts_dir.rglob("*.twee"))
        return self._all_file_paths

    def fetch_all_variables(self, *, write_output: bool = True, out_dir: Path | None = None) -> tuple[list[dict], list[str]]:
        """扫描全部 ``.twee`` 文件中出现的 SugarCube 变量（``$var`` / ``_var``）。"""
        if not self._all_file_paths:
            self.fetch_all_file_paths()

        categorized: list[dict] = []
        all_vars: set[str] = set()

        for filepath in self._all_file_paths:
            raw = filepath.read_text(encoding="utf-8")
            found = sorted(set(RE_VARS.findall(raw)))
            if not found:
                continue
            rel = filepath.relative_to(self.game_texts_dir).as_posix()
            categorized.append({"path": rel, "variables": found})
            all_vars.update(found)

        sorted_all = sorted(all_vars)
        if write_output:
            target = out_dir or (SELF_ROOT / "vars")
            target.mkdir(parents=True, exist_ok=True)
            (target / "_variables.json").write_bytes(
                orjson.dumps(categorized, option=orjson.OPT_INDENT_2)
            )
            (target / "_all_variables.json").write_bytes(
                orjson.dumps(sorted_all, option=orjson.OPT_INDENT_2)
            )
        return categorized, sorted_all

    def fetch_all_set_content(
        self,
        *,
        force_refresh: bool = True,
        only_translatable: bool = False,
        write_output: bool = True,
        out_dir: Path | None = None,
    ) -> list[dict]:
        """扫描所有 ``.twee`` 文件中的 ``<<set>>``/``<<run>>`` 宏。

        Args:
            force_refresh: 默认 ``True``，始终按当前磁盘源码重新扫描，避免读取旧版本脏缓存。
            only_translatable: 为 ``True`` 时仅保留可能包含可翻译文本的宏（过滤纯数值/布尔赋值）。
            write_output: 是否将结果落盘到 ``setto/_set_contents.json``。
            out_dir: 可选自定义输出目录。
        """
        target_dir = out_dir or (SELF_ROOT / "setto")
        cache_file = target_dir / "_set_contents.json"

        if not force_refresh and cache_file.exists():
            return orjson.loads(cache_file.read_bytes())

        if not self._all_file_paths:
            self.fetch_all_file_paths()

        results: list[dict] = []
        for filepath in self._all_file_paths:
            raw = filepath.read_text(encoding="utf-8")
            macros = sorted(
                {
                    f"<<{head} {args}>>"
                    for head, args in RE_SET_RUN_MACRO.findall(raw)
                }
            )
            if only_translatable:
                macros = [
                    m for m in macros if is_translatable_set_or_run_line(m, filter_pure_logic=True)
                ]
            if not macros:
                continue

            rel = filepath.relative_to(self.game_texts_dir).as_posix()
            results.append({"path": rel, "lines": macros})

        if write_output:
            target_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_bytes(orjson.dumps(results, option=orjson.OPT_INDENT_2))

        logger.info(f"VariablesProcess 扫描完成: {len(results)} 个文件包含 <<set>>/<<run>> 宏")
        return results


def main() -> None:
    vp = VariablesProcess()
    vp.fetch_all_file_paths()
    vp.fetch_all_set_content(force_refresh=True, only_translatable=False)


if __name__ == "__main__":
    main()

__all__ = ["VariablesProcess", "main"]
