"""向后兼容常量导出层。

所有配置项已统一收拢至 :mod:`src.config` 中的 :class:`Settings`。
本模块保留旧版顶层常量名称，确保历史脚本与外部调用方能够平滑过渡。
"""

from __future__ import annotations

import platform
import sys

from .config import Settings, SourceType

_DEFAULT_SETTINGS = Settings.from_env()

PLATFORM_SYSTEM = platform.system()
PLATFORM_ARCHITECTURE = platform.architecture()[0]
SYSTEM_ARGV = sys.argv
GITHUB_ACTION_DEV = len(SYSTEM_ARGV) > 1 and SYSTEM_ARGV[1] == "-D"
GITHUB_ACTION_ISBETA = len(SYSTEM_ARGV) > 2 and SYSTEM_ARGV[2] == "beta"

PARATRANZ_TOKEN = _DEFAULT_SETTINGS.paratranz_token
PARATRANZ_BASE_URL = _DEFAULT_SETTINGS.paratranz_base_url
PARATRANZ_HEADERS = _DEFAULT_SETTINGS.paratranz_headers
PARATRANZ_PROJECT_DOL_ID = _DEFAULT_SETTINGS.paratranz_project_id
CHINESE_VERSION = _DEFAULT_SETTINGS.chinese_version
SOURCE_TYPE = _DEFAULT_SETTINGS.source_type.value

REPOSITORY_MODLOADER_ARTIFACTS = (
    f"https://api.github.com/repos/{_DEFAULT_SETTINGS.modloader_repo_slug}/actions/artifacts"
)
GITHUB_ACCESS_TOKEN = _DEFAULT_SETTINGS.github_token

REPOSITORY_URL_COMMON = _DEFAULT_SETTINGS.source_repo_web_url
REPOSITORY_ZIP_URL_COMMON = (
    f"{_DEFAULT_SETTINGS.source_repo_web_url}/-/archive/{_DEFAULT_SETTINGS.source_branch_common}/"
    f"degrees-of-lewdity-{_DEFAULT_SETTINGS.source_branch_common}.zip"
)
REPOSITORY_COMMITS_URL_COMMON = "https://gitgud.io/api/v4/projects/8430/repository/commits"
REPOSITORY_URL_DEV = _DEFAULT_SETTINGS.source_repo_web_url
REPOSITORY_ZIP_URL_DEV = (
    f"{_DEFAULT_SETTINGS.source_repo_web_url}/-/archive/{_DEFAULT_SETTINGS.source_branch_dev}/"
    f"degrees-of-lewdity-{_DEFAULT_SETTINGS.source_branch_dev}.zip"
)

DIR_ROOT = _DEFAULT_SETTINGS.root_dir
DIR_DATA_ROOT = _DEFAULT_SETTINGS.data_dir
DIR_JSON_ROOT = _DEFAULT_SETTINGS.json_dir
DIR_TEMP_ROOT = _DEFAULT_SETTINGS.temp_dir
DIR_MODS_ROOT = DIR_DATA_ROOT / "mods"

DIR_GAME_ROOT_COMMON_NAME = "degrees-of-lewdity-master"
DIR_GAME_ROOT_COMMON = DIR_ROOT / DIR_GAME_ROOT_COMMON_NAME
DIR_GAME_TEXTS_COMMON = DIR_GAME_ROOT_COMMON / "game"
DIR_GAME_CSS_COMMON = DIR_GAME_ROOT_COMMON / "modules" / "css"
DIR_GAME_ANDROID_ROOT_COMMON = DIR_GAME_ROOT_COMMON / "devTools" / "androidsdk" / "image" / "cordova"

DIR_GAME_ROOT_DEV_NAME = "degrees-of-lewdity-dev"
DIR_GAME_ROOT_DEV = DIR_ROOT / DIR_GAME_ROOT_DEV_NAME
DIR_GAME_TEXTS_DEV = DIR_GAME_ROOT_DEV / "game"
DIR_GAME_CSS_DEV = DIR_GAME_ROOT_DEV / "modules" / "css"
DIR_GAME_ANDROID_ROOT_DEV = DIR_GAME_ROOT_DEV / "devTools" / "androidsdk" / "image" / "cordova"

DIR_RAW_DICTS = _DEFAULT_SETTINGS.raw_dicts_dir
DIR_PARATRANZ = _DEFAULT_SETTINGS.paratranz_dir

FILE_REPOSITORY_ZIP = DIR_TEMP_ROOT / "dol.zip"
FILE_PARATRANZ_ZIP = DIR_TEMP_ROOT / "paratranz_export.zip"
FILE_COMMITS = _DEFAULT_SETTINGS.commits_file
FILE_MODS = DIR_JSON_ROOT / "mod.json"
FILE_VERSION_EDIT_COMMON = DIR_GAME_TEXTS_COMMON / "01-config" / "sugarcubeConfig.js"

SUFFIX_TWEE = ".twee"
SUFFIX_JS = ".js"

__all__ = [
    "CHINESE_VERSION",
    "DIR_DATA_ROOT",
    "DIR_GAME_ANDROID_ROOT_COMMON",
    "DIR_GAME_ANDROID_ROOT_DEV",
    "DIR_GAME_CSS_COMMON",
    "DIR_GAME_CSS_DEV",
    "DIR_GAME_ROOT_COMMON",
    "DIR_GAME_ROOT_COMMON_NAME",
    "DIR_GAME_ROOT_DEV",
    "DIR_GAME_ROOT_DEV_NAME",
    "DIR_GAME_TEXTS_COMMON",
    "DIR_GAME_TEXTS_DEV",
    "DIR_JSON_ROOT",
    "DIR_MODS_ROOT",
    "DIR_PARATRANZ",
    "DIR_RAW_DICTS",
    "DIR_ROOT",
    "DIR_TEMP_ROOT",
    "FILE_COMMITS",
    "FILE_MODS",
    "FILE_PARATRANZ_ZIP",
    "FILE_REPOSITORY_ZIP",
    "FILE_VERSION_EDIT_COMMON",
    "GITHUB_ACCESS_TOKEN",
    "GITHUB_ACTION_DEV",
    "GITHUB_ACTION_ISBETA",
    "PARATRANZ_BASE_URL",
    "PARATRANZ_HEADERS",
    "PARATRANZ_PROJECT_DOL_ID",
    "PARATRANZ_TOKEN",
    "PLATFORM_ARCHITECTURE",
    "PLATFORM_SYSTEM",
    "REPOSITORY_COMMITS_URL_COMMON",
    "REPOSITORY_MODLOADER_ARTIFACTS",
    "REPOSITORY_URL_COMMON",
    "REPOSITORY_URL_DEV",
    "REPOSITORY_ZIP_URL_COMMON",
    "REPOSITORY_ZIP_URL_DEV",
    "SOURCE_TYPE",
    "SUFFIX_JS",
    "SUFFIX_TWEE",
    "SYSTEM_ARGV",
    "Settings",
    "SourceType",
]
