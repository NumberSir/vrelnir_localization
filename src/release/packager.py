"""成品包（ZIP 与签名 APK）下载与构建模块。

负责 Stage 5 的成品组装：
1. 流式下载 ``DoLModLoaderBuild`` 与 ``DoL-I18n-Build`` 最新 Release 资产；
2. 解压普通版与 polyfill 兼容版 HTML；
3. 整理汉化包（``ModI18N-*.mod.zip``）与带版本号图片包（``GameOriginalImagePack-<ver>.mod.zip``）；
4. 打包普通/兼容版 ZIP（含 ``README.md``、``LICENSE``、``CREDITS.md`` 与游戏 HTML）；
5. 调用游戏内置 ``devTools/apkbuilder`` 构建普通/兼容版签名 APK，并在退出时自动恢复
   对 ``apkbuilder`` 脚本的临时补丁，保持游戏 Git 仓库工作区洁净。
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
from zipfile import ZIP_DEFLATED, ZipFile

import aiofiles
import httpx

from ..config import Settings
from ..log import logger

HTML_FILENAME = "Degrees of Lewdity.html"


@dataclass(slots=True)
class ReleaseVersions:
    """本次打包涉及的三组核心版本号（分别来自游戏源码、汉化包与 ModLoader）。"""

    game_version: str  # 游戏本体版本号，如 "0.5.13.8"（来自 <game_dir>/version）
    i18n_version: str  # 汉化包版本号，如 "1.0.2a"（来自 ModI18N-1.0.2a.mod.zip）
    modloader_version: str  # 模组加载器版本号，如 "2.16.0"（来自 DoL-ModLoader-2.16.0-*.zip）

    @property
    def release_tag(self) -> str:
        """拼装最终 GitHub Release 的标准 Tag，例如 ``v0.5.13.8-chs-1.0.2a``。"""
        return f"v{self.game_version}-chs-{self.i18n_version}"


@contextlib.contextmanager
def _preserve_files(paths: list[Path]) -> Iterator[None]:
    """在临时修改文件（如 ``devTools/apkbuilder`` 脚本）前备份，结束时自动恢复。

    设计原因：
    游戏源码目录现由 Git 管理，若直接修改其内置的 ``apkbuilder`` 脚本且不复原，
    会导致下次执行 ``git pull --ff-only`` 时因工作区存在未提交改动而失败。
    """
    backups: dict[Path, bytes] = {}
    for path in paths:
        if path.exists():
            backups[path] = path.read_bytes()
    try:
        yield
    finally:
        for path, original in backups.items():
            path.write_bytes(original)


def _replace_text_in_file(filepath: Path, old: str, new: str = "") -> None:
    """将文本文件中的指定片段 ``old`` 原地替换为 ``new``（文件不存在时静默跳过）。"""
    if not filepath.exists():
        return
    content = filepath.read_text(encoding="utf-8")
    filepath.write_text(content.replace(old, new), encoding="utf-8")


class ReleasePackager:
    """DoL 汉化成品包下载与打包器。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def clear_workspace(self) -> None:
        """清理并重建临时下载目录与成品输出目录。"""
        shutil.rmtree(self.settings.build_temp_dir, ignore_errors=True)
        shutil.rmtree(self.settings.build_assets_dir, ignore_errors=True)
        self.settings.build_temp_dir.mkdir(parents=True, exist_ok=True)
        self.settings.build_assets_dir.mkdir(parents=True, exist_ok=True)
        logger.info("发布构建工作目录已初始化")

    # ===== 下载上游 Release 资产 =====

    async def _download_latest_release_assets(
        self,
        repo_slug: str,
        client: httpx.AsyncClient,
        *,
        retries: int = 3,
    ) -> list[Path]:
        """通过 GitHub REST API 获取最新 Release 并流式下载全部资产。"""
        api_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"
        resp = await client.get(api_url, headers=self.settings.github_headers)
        resp.raise_for_status()
        release_data = resp.json()
        assets = release_data.get("assets") or []

        self.settings.build_temp_dir.mkdir(parents=True, exist_ok=True)
        downloaded: list[Path] = []

        for asset in assets:
            name = str(asset["name"])
            download_url = str(asset["browser_download_url"])
            save_path = self.settings.build_temp_dir / name

            for attempt in range(1, retries + 1):
                try:
                    logger.info(f"\t正在下载 {repo_slug} 资产: {name} ...")
                    async with client.stream("GET", download_url) as stream:
                        stream.raise_for_status()
                        async with aiofiles.open(save_path, "wb") as afp:
                            async for chunk in stream.aiter_bytes(chunk_size=65536):
                                await afp.write(chunk)
                    downloaded.append(save_path)
                    break
                except (httpx.HTTPError, OSError) as exc:
                    if attempt == retries:
                        raise RuntimeError(f"下载资产 {name} 失败: {exc}") from exc
                    await asyncio.sleep(2.0 * attempt)

        return downloaded

    async def download_upstream_artifacts(
        self,
        client: httpx.AsyncClient | None = None,
    ) -> list[Path]:
        """并行下载 ModLoader+图片包 与 ModI18N 最新构建产物。"""
        logger.info("===== 开始下载上游最新 Release 产物 ...")

        async def _run(http_client: httpx.AsyncClient) -> list[Path]:
            modloader_files, i18n_files = await asyncio.gather(
                self._download_latest_release_assets(self.settings.modloader_repo_slug, http_client),
                self._download_latest_release_assets(self.settings.i18n_repo_slug, http_client),
            )
            return [*modloader_files, *i18n_files]

        if client is not None:
            files = await _run(client)
        else:
            async with httpx.AsyncClient(
                verify=self.settings.verify_ssl,
                timeout=max(self.settings.http_timeout, 120.0),
                follow_redirects=True,
            ) as owned_client:
                files = await _run(owned_client)

        logger.info(f"##### 上游产物下载完成，共 {len(files)} 个文件")
        return files

    # ===== 产物定位与版本号解析 =====

    def _find_temp_file(self, *, prefix: str = "", suffix: str = "") -> Path:
        matches = sorted(
            p
            for p in self.settings.build_temp_dir.iterdir()
            if p.is_file() and p.name.startswith(prefix) and p.name.endswith(suffix)
        )
        if not matches:
            raise FileNotFoundError(
                f"在 {self.settings.build_temp_dir} 中未找到匹配文件 "
                f"(prefix={prefix!r}, suffix={suffix!r})"
            )
        return matches[0]

    def resolve_versions(self) -> ReleaseVersions:
        """从本地游戏源码及下载的 ModLoader/I18N 文件名中解析三组版本号。"""
        version_file = self.settings.game_dir / "version"
        if not version_file.exists():
            raise FileNotFoundError(f"未找到游戏版本文件: {version_file}")
        game_version = version_file.read_text(encoding="utf-8").strip()

        i18n_name = self._find_temp_file(prefix="ModI18N").name
        i18n_core = i18n_name.removesuffix(".mod.zip").removesuffix(".zip")
        i18n_version = i18n_core.split("-")[-1]

        modloader_name = self._find_temp_file(prefix="DoL-ModLoader").name
        parts = modloader_name.split("-")
        modloader_version = parts[2] if len(parts) >= 3 else "latest"

        return ReleaseVersions(
            game_version=game_version,
            i18n_version=i18n_version,
            modloader_version=modloader_version,
        )

    # ===== 解压与 ZIP 打包 =====

    def decompress_modloader_htmls(self) -> list[Path]:
        """从 ``DoL-ModLoader-*.zip`` 解压出普通版与 polyfill 兼容版 HTML。"""
        modloader_zip = self._find_temp_file(prefix="DoL-ModLoader", suffix=".zip")
        extracted: list[Path] = []
        with ZipFile(modloader_zip, "r") as zfp:
            for info in zfp.infolist():
                if info.filename.endswith(".html"):
                    target = Path(zfp.extract(info, self.settings.build_temp_dir))
                    extracted.append(target)
        logger.info(f"已解压 ModLoader HTML 文件: {[p.name for p in extracted]}")
        return extracted

    def stage_mod_zips(self, versions: ReleaseVersions) -> tuple[Path, Path]:
        """整理汉化包与带版本号图片包至成品目录。"""
        self.settings.build_assets_dir.mkdir(parents=True, exist_ok=True)

        i18n_src = self._find_temp_file(prefix="ModI18N")
        i18n_dst = self.settings.build_assets_dir / i18n_src.name
        shutil.copyfile(i18n_src, i18n_dst)

        img_src = self._find_temp_file(prefix="GameOriginalImagePack")
        base_prefix = img_src.name.split("-")[0].split(".")[0]
        img_target_name = f"{base_prefix}-{versions.game_version}.mod.zip"
        img_dst = self.settings.build_assets_dir / img_target_name
        shutil.copyfile(img_src, img_dst)

        logger.info(f"已整理模组包: {i18n_dst.name}, {img_dst.name}")
        return i18n_dst, img_dst

    def _resolve_doc_files(self) -> tuple[Path, Path, Path]:
        """定位打包 ZIP 所需的 README.md、LICENSE 与 CREDITS.md。"""
        if self.settings.release_repo_dir is None:
            raise ValueError("未配置发布仓库目录 RELEASE_REPO_DIR。")
        readme_file = self.settings.release_repo_dir / "README.md"
        license_file = self.settings.game_dir / "LICENSE"
        credits_file = self.settings.build_credits_dir / "CREDITS.md"
        if not credits_file.exists():
            credits_file = self.settings.release_repo_dir / "CREDITS.md"
        return readme_file, license_file, credits_file

    def build_zip_package(
        self,
        html_filepath: Path,
        versions: ReleaseVersions,
        *,
        polyfill: bool = False,
    ) -> Path:
        """将游戏本体 HTML 与说明文档打包为玩家可直接解压游玩的 ZIP。"""
        self.settings.build_assets_dir.mkdir(parents=True, exist_ok=True)
        suffix = "-polyfill" if polyfill else ""
        out_zip = (
            self.settings.build_assets_dir
            / f"DoL-ModLoader-{versions.game_version}-v{versions.modloader_version}{suffix}.zip"
        )
        readme_file, license_file, credits_file = self._resolve_doc_files()

        with ZipFile(out_zip, mode="w", compression=ZIP_DEFLATED, compresslevel=9) as zfp:
            for doc in (readme_file, license_file, credits_file):
                if doc.exists():
                    zfp.write(doc, arcname=doc.name)
                else:
                    logger.warning(f"打包 ZIP 时缺少可选文档文件: {doc}")
            zfp.write(html_filepath, arcname=HTML_FILENAME)

        logger.info(f"ZIP 成品包构建完成: {out_zip.name}")
        return out_zip

    # ===== APK 签名打包 =====

    def build_apk_package(
        self,
        html_filepath: Path,
        versions: ReleaseVersions,
        *,
        polyfill: bool = False,
    ) -> Path:
        """使用源码自带 ``devTools/apkbuilder`` 构建签名或调试版 APK，并在结束后还原临时补丁。"""
        apk_builder = self.settings.game_dir / "devTools" / "apkbuilder"
        if not apk_builder.exists():
            raise FileNotFoundError(f"未找到游戏 APK 构建目录: {apk_builder}")

        # 1. 解压离线预置的 Gradle 与 Android cmdline-tools，避免国内网络环境拉取构建工具超时
        tools_dir = self.settings.apk_build_tools_dir
        gradle_zip = tools_dir / "gradle" / "gradle.zip"
        cmdline_zip = tools_dir / "cmdline-tools" / "latest.zip"
        if gradle_zip.exists():
            with ZipFile(gradle_zip, "r") as zfp:
                zfp.extractall(apk_builder / "androidsdk" / "gradle")
        if cmdline_zip.exists():
            with ZipFile(cmdline_zip, "r") as zfp:
                zfp.extractall(apk_builder / "androidsdk" / "cmdline-tools" / "latest")

        # 2. 列出构建过程中需要临时修补的脚本，纳入 _preserve_files 保护范围
        patched_files = [
            apk_builder / "setup_deps.bat",
            apk_builder / "build_app_debug.bat",
            apk_builder / "build_app_release.bat",
            apk_builder / "scripts" / "prepare_files.js",
            apk_builder / "scripts" / "prevent_unnecessary_deletes.js",
            apk_builder / "scripts" / "build_app.js",
            apk_builder / "www" / "custom_cordova_additions.js",
        ]

        suffix = "-polyfill" if polyfill else ""
        copied_html = self.settings.game_dir / HTML_FILENAME
        copied_keystore: Path | None = None

        with _preserve_files(patched_files):
            # 去掉批处理末尾的 `pause`，避免自动化流程卡死等待人工按键
            _replace_text_in_file(apk_builder / "setup_deps.bat", "pause")
            _replace_text_in_file(apk_builder / "build_app_debug.bat", "pause")
            _replace_text_in_file(apk_builder / "build_app_release.bat", "pause")
            # 新版汉化采用外置图片包（GameOriginalImagePack.mod.zip），故构建 APK 时不打入 img/ 目录以大幅减小包体
            _replace_text_in_file(apk_builder / "scripts" / "prepare_files.js", '["img"]', "[]")
            _replace_text_in_file(
                apk_builder / "scripts" / "prevent_unnecessary_deletes.js", '["img"]', "[]"
            )
            # 汉化安卓返回键退出提示
            _replace_text_in_file(
                apk_builder / "www" / "custom_cordova_additions.js",
                "Press BACK again to exit",
                "再次点击返回键退出",
            )

            shutil.copyfile(html_filepath, copied_html)
            try:
                # 3. 初始化 Cordova / Android 依赖
                subprocess.run(
                    [str(apk_builder / "setup_deps.bat")],
                    cwd=str(apk_builder),
                    check=True,
                )

                # 4. 有正式签名密钥与密码时注入签名参数并打 Release 包，否则回退 Debug 包
                keystore_src = self.settings.keystore_path
                if keystore_src.exists() and self.settings.keystore_password:
                    copied_keystore = self.settings.game_dir / self.settings.keystore_filename
                    shutil.copyfile(keystore_src, copied_keystore)
                    build_js = apk_builder / "scripts" / "build_app.js"
                    # 将交互式密码输入逻辑用注释块屏蔽，改为直接注入 .env 中的签名密码实现无人值守构建
                    _replace_text_in_file(
                        build_js,
                        "path.resolve(gameRoot, 'keys/dol.keystore');",
                        f"path.resolve(gameRoot, '{self.settings.keystore_filename}');",
                    )
                    _replace_text_in_file(
                        build_js,
                        'alias: "dol"',
                        f'alias: "{self.settings.keystore_alias}"',
                    )
                    _replace_text_in_file(
                        build_js,
                        'let password = ""',
                        f'let password = "{self.settings.keystore_password}"/*',
                    )
                    _replace_text_in_file(build_js, "if (password)", "*/ if (password)")

                    subprocess.run(
                        [str(apk_builder / "build_app_release.bat")],
                        cwd=str(apk_builder),
                        stdout=subprocess.DEVNULL,
                        check=True,
                    )
                    logger.info(f"签名版 APK{suffix} 构建完成")
                else:
                    logger.warning("未提供签名 keystore 或密码，将回退构建 DEBUG 版 APK。")
                    subprocess.run(
                        [str(apk_builder / "build_app_debug.bat")],
                        cwd=str(apk_builder),
                        stdout=subprocess.DEVNULL,
                        check=True,
                    )
                    logger.info(f"调试版 APK{suffix} 构建完成")

                # 5. 从 dist/ 取出生成的 APK 并按规范重命名到成品目录
                dist_dir = self.settings.game_dir / "dist"
                apk_files = sorted(p for p in dist_dir.iterdir() if p.suffix.lower() == ".apk")
                if not apk_files:
                    raise FileNotFoundError(f"APK 构建完成但未在 {dist_dir} 中找到 .apk 产物")

                out_apk = (
                    self.settings.build_assets_dir
                    / f"DoL-ModLoader-{versions.game_version}-v{versions.modloader_version}{suffix}.apk"
                )
                shutil.copyfile(apk_files[0], out_apk)
                return out_apk
            finally:
                # 无论构建成功或失败，均清理临时拷入游戏目录的 HTML 与签名密钥，避免泄露密钥或污染 Git
                copied_html.unlink(missing_ok=True)
                if copied_keystore is not None:
                    copied_keystore.unlink(missing_ok=True)

    def apply_prerelease_suffix(self) -> list[Path]:
        """为预览版成品统一追加 ``-pre`` 文件名后缀（幂等，不重复追加）。"""
        renamed: list[Path] = []
        for path in sorted(p for p in self.settings.build_assets_dir.iterdir() if p.is_file()):
            name = path.name
            if name.endswith(".mod.zip"):
                stem, ext = name[:-8], ".mod.zip"
            else:
                stem, ext = path.stem, path.suffix
            if stem.endswith("-pre"):
                renamed.append(path)
                continue
            target = path.with_name(f"{stem}-pre{ext}")
            path.rename(target)
            renamed.append(target)
        return renamed

    async def build_all_packages(
        self,
        *,
        download: bool = True,
        build_apk: bool = True,
        prerelease: bool = False,
    ) -> ReleaseVersions:
        """执行完整成品组装流程（下载 -> 解压 -> 模组包 -> ZIP -> 可选 APK -> 可选 -pre）。"""
        if download:
            self.clear_workspace()
            await self.download_upstream_artifacts()
        else:
            self.settings.build_assets_dir.mkdir(parents=True, exist_ok=True)

        self.decompress_modloader_htmls()
        versions = self.resolve_versions()
        self.stage_mod_zips(versions)

        normal_html = self._find_temp_file(prefix="Degrees of Lewdity", suffix="mod.html")
        polyfill_html = self._find_temp_file(prefix="Degrees of Lewdity", suffix="polyfill.html")

        self.build_zip_package(normal_html, versions, polyfill=False)
        self.build_zip_package(polyfill_html, versions, polyfill=True)

        if build_apk:
            self.build_apk_package(normal_html, versions, polyfill=False)
            self.build_apk_package(polyfill_html, versions, polyfill=True)

        if prerelease:
            self.apply_prerelease_suffix()

        logger.info(f"##### 全部成品包构建完成 (tag={versions.release_tag})")
        return versions


__all__ = ["HTML_FILENAME", "ReleasePackager", "ReleaseVersions"]
