"""DoL 官方 ``DoL Changelog.txt`` 与 Paratranz JSON 双向转换入口（兼容薄封装）。"""

from __future__ import annotations

from src.config import Settings
from src.release.changelog import (
    apply_paratranz_to_dol_changelog,
    export_dol_changelog_to_paratranz,
)


def changelog2paratranz(version: str | None = None) -> None:
    export_dol_changelog_to_paratranz(Settings.from_env(), version=version)


def paratranz2changelog(version: str | None = None) -> None:
    apply_paratranz_to_dol_changelog(Settings.from_env(), version=version)


if __name__ == "__main__":
    changelog2paratranz()
    paratranz2changelog()
