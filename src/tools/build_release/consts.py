"""发布构建兼容常量层（统一代理到 :class:`src.config.Settings`，消除硬编码盘符路径）。"""

from __future__ import annotations

from src.config import Settings

_S = Settings.from_env()

ACCESS_TOKEN = _S.github_token
ROOT = _S.root_dir / "src" / "tools" / "build_release"
DIR_TEMP = _S.build_temp_dir
DIR_BUILD = _S.build_dir
DIR_BUILD_ASSETS = _S.build_assets_dir
DIR_CREDITS = _S.build_credits_dir
DIR_APK_BUILD_TOOLS = _S.apk_build_tools_dir

DIR_GAME = _S.game_dir
DIR_APK_BUILDER = DIR_GAME / "devTools" / "apkbuilder"
DIR_DIST = DIR_GAME / "dist"
DIR_REPO = _S.release_repo_dir

FILE_LICENSE = DIR_GAME / "LICENSE"
FILE_CREDITS = DIR_CREDITS / "CREDITS.md"
FILE_README = DIR_REPO / "README.md" if DIR_REPO else _S.root_dir / "README.md"

FILE_GRADLE = DIR_APK_BUILD_TOOLS / "gradle" / "gradle.zip"
FILE_CMDLINE = DIR_APK_BUILD_TOOLS / "cmdline-tools" / "latest.zip"

HTML_FILENAME = "Degrees of Lewdity.html"
APK_DEFAULT_FILENAME_PREFIX = "Degrees-of-Lewdity"

CORDOVA_ANDROID_KEYSTORE_PASSWORD = _S.keystore_password
CORDOVA_ANDROID_KEYSTORE_FILENAME = _S.keystore_filename
CORDOVA_ANDROID_KEYSTORE_ALIAS = _S.keystore_alias

__all__ = [
    "ACCESS_TOKEN",
    "APK_DEFAULT_FILENAME_PREFIX",
    "CORDOVA_ANDROID_KEYSTORE_ALIAS",
    "CORDOVA_ANDROID_KEYSTORE_FILENAME",
    "CORDOVA_ANDROID_KEYSTORE_PASSWORD",
    "DIR_APK_BUILDER",
    "DIR_APK_BUILD_TOOLS",
    "DIR_BUILD",
    "DIR_BUILD_ASSETS",
    "DIR_CREDITS",
    "DIR_DIST",
    "DIR_GAME",
    "DIR_REPO",
    "DIR_TEMP",
    "FILE_CMDLINE",
    "FILE_CREDITS",
    "FILE_GRADLE",
    "FILE_LICENSE",
    "FILE_README",
    "HTML_FILENAME",
    "ROOT",
]
