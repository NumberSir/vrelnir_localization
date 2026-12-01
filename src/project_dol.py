"""向后兼容主控类封装。

原 ``ProjectDOL`` 的职责已按单一职责原则拆分为：
- :class:`src.git_source.GitSourceManager`（Git 源码同步与增量 diff）；
- :class:`src.dict_pipeline.DictPipeline`（词典提取、合并、i18n.json 与本地编译）；
- :class:`src.pipeline.LocalizationPipeline`（6 阶段端到端编排）。

本模块保留 :class:`ProjectDOL` 接口作为兼容层，内部全部委托给新模块。
"""

from __future__ import annotations

import shutil
import webbrowser
from pathlib import Path

from .config import Settings
from .dict_pipeline import DictPipeline
from .git_source import GitSourceManager
from .log import logger
from .paratranz import ParatranzClient


class ProjectDOL:
    """兼容旧版调用方式的本地化主类封装。"""

    def __init__(self, type_: str = "common", settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env(source_type=type_)
        self._type = self.settings.source_type.value
        self._version: str | None = None
        self.git_source = GitSourceManager(self.settings)
        self.dict_pipeline = DictPipeline(self.settings)

    @property
    def game_dir(self) -> Path:
        return self.settings.game_dir

    async def fetch_latest_version(self, is_quiet: bool = True) -> str:
        self._version = self.git_source.get_version()
        if not is_quiet:
            logger.info(f"当前本地游戏版本: {self._version}")
        return self._version

    async def download_from_gitgud(self, *, reclone: bool = False) -> None:
        """改用 Git 克隆/增量拉取最新源码。"""
        res = self.git_source.sync(reclone=reclone)
        self._version = res.version

    async def create_dicts(self, *, incremental: bool = False) -> None:
        stats = self.dict_pipeline.extract_dicts(
            version=self._version,
            only_files=(
                self.git_source.get_diff(self.git_source.read_recorded_commit()).changed_files
                if incremental
                else None
            ),
        )
        self._version = stats.version

    async def update_dicts(self) -> None:
        old_version = "unknown"
        if self.settings.paratranz_token:
            async with ParatranzClient(self.settings) as pt:
                old_version = await pt.get_current_version()
        self.dict_pipeline.merge_paratranz_dicts(
            version=self._version,
            old_version=old_version,
        )

    async def apply_dicts(
        self,
        blacklist_dirs: list[str] | None = None,
        blacklist_files: list[str] | None = None,
        debug_flag: bool = False,
        type_manual: str | None = None,
    ) -> None:
        _ = type_manual
        self.dict_pipeline.apply_dicts_to_source(
            version=self._version,
            blacklist_dirs=blacklist_dirs,
            blacklist_files=blacklist_files,
            open_issues_in_browser=debug_flag,
        )

    def change_css(self) -> None:
        self.dict_pipeline.patch_css()

    def replace_banner(self) -> None:
        self.dict_pipeline.replace_banner()

    def change_version(self, version: str = "") -> None:
        self.dict_pipeline.update_game_version(version)

    def compile(self, chs_version: str = "") -> Path:
        _ = chs_version
        return self.dict_pipeline.compile_game()

    def package_zip(self, chs_version: str = "chs") -> Path:
        return self.dict_pipeline.package_standalone_zip(chs_version=chs_version)

    def run(self) -> None:
        webbrowser.open(str(self.game_dir / "Degrees of Lewdity VERSION.html"))

    async def drop_all_dirs(self, force: bool = False) -> None:
        """清理临时目录、当前版本生肉词典及下载的 Paratranz 解压目录。

        注：采用 Git 增量同步后，不再默认删除游戏 Git 仓库目录（除非显式 ``force=True``）。
        """
        shutil.rmtree(self.settings.temp_dir, ignore_errors=True)
        shutil.rmtree(self.settings.paratranz_export_dir(), ignore_errors=True)
        if self._version:
            shutil.rmtree(self.settings.raw_dict_version_dir(self._version), ignore_errors=True)
        if force:
            shutil.rmtree(self.game_dir, ignore_errors=True)
        logger.warning("临时缓存与词典目录已清理")


__all__ = ["ProjectDOL"]
