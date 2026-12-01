"""统一配置管理模块。

集中管理环境变量、仓库地址、本地目录、Paratranz 配置、GitHub Actions 工作流配置
以及 APK 签名配置，取代原先分散在多个 ``consts.py`` 中的硬编码路径。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from dotenv import load_dotenv


class SourceType(StrEnum):
    """游戏源码分支类型。

    - ``COMMON``：对应 GitGud 上游 ``master`` 分支（正式稳定版）；
    - ``DEV``：对应 GitGud 上游 ``dev`` 分支（前瞻开发版）。
    """

    COMMON = "common"
    DEV = "dev"


def _env_bool(name: str, default: bool) -> bool:
    """解析布尔类型环境变量。

    兼容 ``1 / true / yes / on``（不区分大小写）作为真值；
    环境变量未设置或为空字符串时回退到 ``default``。
    """
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    """解析整数类型环境变量，非法非数字内容时安全回退到 ``default``。"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _default_release_repo_dir(project_root: Path) -> Path:
    """推断本地发布仓库 ``Degrees-of-Lewdity-Chinese-Localization`` 路径。

    查找优先级：
    1. 环境变量 ``RELEASE_REPO_DIR``（推荐显式配置）；
    2. 与本项目同级的相邻目录；
    3. 常见 IDE 工作目录（如 ``~/WebstormProjects/``）；
    4. 本项目子目录。
    若以上路径均不存在，则返回第 2 项作为默认建议路径。
    """
    env_val = os.getenv("RELEASE_REPO_DIR", "").strip()
    if env_val:
        return Path(env_val).expanduser()

    candidates = [
        project_root.parent / "Degrees-of-Lewdity-Chinese-Localization",
        Path.home() / "WebstormProjects" / "Degrees-of-Lewdity-Chinese-Localization",
        project_root / "Degrees-of-Lewdity-Chinese-Localization",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


@dataclass(slots=True)
class Settings:
    """项目全局配置对象（单一事实来源）。

    可通过 :meth:`from_env` 从 ``.env`` 与系统环境变量加载，也可在测试或脚本中直接实例化。
    """

    # 项目根目录（默认自动定位到 src/ 的上一级目录）
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)

    # ===== 基础汉化与网络配置 =====
    source_type: SourceType = SourceType.COMMON  # 目标源码分支：common(master) 或 dev
    chinese_version: str = ""  # 汉化版本号（如 1.0.2a，不含游戏本体版本号）
    verify_ssl: bool = False  # HTTP 客户端是否校验 SSL 证书（部分网络代理环境需关闭）
    http_timeout: float = 60.0  # 默认单次 HTTP 请求超时（秒）
    max_concurrency: int = 8  # 通用异步并发上限

    # ===== Git 源仓库配置 (Degrees-of-Lewdity) =====
    source_repo_url: str = "https://gitgud.io/Vrelnir/degrees-of-lewdity.git"  # Git 克隆/拉取地址
    source_repo_web_url: str = "https://gitgud.io/Vrelnir/degrees-of-lewdity"  # 网页展示地址
    source_branch_common: str = "master"  # 正式版分支名
    source_branch_dev: str = "dev"  # 开发版分支名
    git_shallow_clone: bool = False  # True 时使用 --depth 1 浅克隆；跨版本 diff 建议保持 False

    # ===== Paratranz 在线翻译平台配置 =====
    paratranz_token: str = ""  # 个人 API Token（在 paratranz.cn 个人设置中获取）
    paratranz_base_url: str = "https://paratranz.cn/api"  # REST API 根地址
    paratranz_project_id: int = 4780  # DoL 汉化项目 ID
    paratranz_upload_concurrency: int = 4  # 上传并发数（官方全局限流 480 req/min，建议保持低并发防触发 429/423）

    # ===== GitHub & 上游 Actions 工作流配置 =====
    github_token: str = ""  # GitHub PAT（需 repo + actions:write 权限）
    release_repo_slug: str = "Eltirosto/Degrees-of-Lewdity-Chinese-Localization"  # 汉化最终发布仓库
    modloader_repo_slug: str = "Lyoko-Jeremie/DoLModLoaderBuild"  # 模组加载器与图片包构建仓库
    modloader_workflow_file: str = "Build-Html-Package.yml"  # ModLoader 工作流文件名
    modloader_workflow_ref: str = "main"  # ModLoader 触发分支
    i18n_repo_slug: str = "NumberSir/DoL-I18n-Build"  # 汉化 ModI18N 构建仓库
    i18n_workflow_file: str = "Build-I18N-Json.yml"  # I18N 工作流文件名
    i18n_workflow_ref: str = "main"  # I18N 触发分支
    workflow_poll_interval: float = 15.0  # 轮询 GitHub Actions 运行状态的间隔（秒）
    workflow_timeout: float = 1800.0  # 等待单个工作流完成的最长超时（秒，默认 30 分钟）
    mirror_prefix: str = "https://ghfast.top/"  # 下载页国内镜像加速前缀（留空则不输出镜像链接）

    # 本地发布仓库路径 (Degrees-of-Lewdity-Chinese-Localization)
    release_repo_dir: Path | None = None

    # ===== Android APK 构建与签名配置 =====
    keystore_password: str = ""  # 签名密钥库密码（为空时回退构建 debug APK）
    keystore_filename: str = "dol-chs.keystore"  # 密钥库文件名
    keystore_alias: str = "dol-chs"  # 签名别名

    # ===== 贡献者来源配置 =====
    wiki_base_url: str = "https://degreesoflewditycn.miraheze.org"  # 中文维基站点根地址
    wiki_users_limit: int = 600  # 维基活跃编辑者查询数量上限

    def __post_init__(self) -> None:
        # 统一规整为绝对路径与枚举类型，防止调用方传入 str 导致后续路径拼接报错
        self.root_dir = Path(self.root_dir).resolve()
        if isinstance(self.source_type, str):
            self.source_type = SourceType(self.source_type.lower())
        if self.release_repo_dir is None:
            self.release_repo_dir = _default_release_repo_dir(self.root_dir)
        else:
            self.release_repo_dir = Path(self.release_repo_dir).expanduser()

    @classmethod
    def from_env(
        cls,
        env_file: Path | str | None = None,
        *,
        root_dir: Path | None = None,
        source_type: str | SourceType | None = None,
    ) -> Settings:
        """从 ``.env`` 文件及系统环境变量构造配置实例。"""
        project_root = (root_dir or Path(__file__).resolve().parent.parent).resolve()
        if env_file is not None:
            load_dotenv(env_file, override=False)
        else:
            load_dotenv(project_root / ".env", override=False)

        raw_source = source_type or os.getenv("SOURCE_TYPE") or SourceType.COMMON.value
        resolved_source = SourceType(str(raw_source).lower())

        return cls(
            root_dir=project_root,
            source_type=resolved_source,
            chinese_version=os.getenv("CHINESE_VERSION", "").strip(),
            verify_ssl=_env_bool("HTTP_VERIFY_SSL", False),
            http_timeout=float(os.getenv("HTTP_TIMEOUT", "60")),
            max_concurrency=_env_int("MAX_CONCURRENCY", 8),
            source_repo_url=os.getenv(
                "DOL_SOURCE_REPO_URL",
                "https://gitgud.io/Vrelnir/degrees-of-lewdity.git",
            ).strip(),
            source_repo_web_url=os.getenv(
                "DOL_SOURCE_REPO_WEB_URL",
                "https://gitgud.io/Vrelnir/degrees-of-lewdity",
            ).strip(),
            source_branch_common=os.getenv("DOL_BRANCH_COMMON", "master").strip(),
            source_branch_dev=os.getenv("DOL_BRANCH_DEV", "dev").strip(),
            git_shallow_clone=_env_bool("GIT_SHALLOW_CLONE", False),
            paratranz_token=os.getenv("PARATRANZ_TOKEN", "").strip(),
            paratranz_base_url=os.getenv("PARATRANZ_BASE_URL", "https://paratranz.cn/api").strip().rstrip("/"),
            paratranz_project_id=_env_int("PARATRANZ_PROJECT_ID", 4780),
            paratranz_upload_concurrency=_env_int("PARATRANZ_UPLOAD_CONCURRENCY", 4),
            github_token=os.getenv("GITHUB_ACCESS_TOKEN", "").strip(),
            release_repo_slug=os.getenv(
                "RELEASE_REPO_SLUG",
                "Eltirosto/Degrees-of-Lewdity-Chinese-Localization",
            ).strip(),
            modloader_repo_slug=os.getenv(
                "MODLOADER_REPO_SLUG",
                "Lyoko-Jeremie/DoLModLoaderBuild",
            ).strip(),
            modloader_workflow_file=os.getenv(
                "MODLOADER_WORKFLOW_FILE",
                "Build-Html-Package.yml",
            ).strip(),
            modloader_workflow_ref=os.getenv("MODLOADER_WORKFLOW_REF", "main").strip(),
            i18n_repo_slug=os.getenv(
                "I18N_REPO_SLUG",
                "NumberSir/DoL-I18n-Build",
            ).strip(),
            i18n_workflow_file=os.getenv(
                "I18N_WORKFLOW_FILE",
                "Build-I18N-Json.yml",
            ).strip(),
            i18n_workflow_ref=os.getenv("I18N_WORKFLOW_REF", "main").strip(),
            workflow_poll_interval=float(os.getenv("WORKFLOW_POLL_INTERVAL", "15")),
            workflow_timeout=float(os.getenv("WORKFLOW_TIMEOUT", "1800")),
            mirror_prefix=os.getenv("RELEASE_MIRROR_PREFIX", "https://ghfast.top/").strip(),
            release_repo_dir=_default_release_repo_dir(project_root),
            keystore_password=os.getenv("CORDOVA_ANDROID_KEYSTORE_PASSWORD", "").strip(),
            keystore_filename=os.getenv("CORDOVA_ANDROID_KEYSTORE_FILENAME", "dol-chs.keystore").strip()
            or "dol-chs.keystore",
            keystore_alias=os.getenv("CORDOVA_ANDROID_KEYSTORE_ALIAS", "dol-chs").strip() or "dol-chs",
            wiki_base_url=os.getenv(
                "WIKI_BASE_URL",
                "https://degreesoflewditycn.miraheze.org",
            ).strip().rstrip("/"),
            wiki_users_limit=_env_int("WIKI_USERS_LIMIT", 600),
        )

    # ===== 衍生目录属性（基于 root_dir 与 source_type 动态拼接，避免硬编码） =====

    @property
    def data_dir(self) -> Path:
        """数据总目录 ``data/``（存放词典、临时文件、模板与中间产物）。"""
        return self.root_dir / "data"

    @property
    def json_dir(self) -> Path:
        """汇总 JSON 输出目录 ``data/json/``（含 ``commits.json`` 与 ``i18n.json``）。"""
        return self.data_dir / "json"

    @property
    def temp_dir(self) -> Path:
        """下载临时缓存目录 ``data/temp/``。"""
        return self.data_dir / "temp"

    @property
    def raw_dicts_dir(self) -> Path:
        """按分支与版本号归档的提取/合并词典根目录 ``data/raw_dicts/``。"""
        return self.data_dir / "raw_dicts"

    @property
    def paratranz_dir(self) -> Path:
        """从 Paratranz 导出下载并解压后的汉化包目录 ``data/paratranz/``。"""
        return self.data_dir / "paratranz"

    @property
    def templates_dir(self) -> Path:
        """HTML 等静态模板目录 ``data/templates/``。"""
        return self.data_dir / "templates"

    @property
    def build_dir(self) -> Path:
        """Stage 5/6 发布打包工作目录 ``data/release_build/``。"""
        return self.data_dir / "release_build"

    @property
    def build_temp_dir(self) -> Path:
        """上游 Release 产物临时下载与解压目录 ``data/release_build/tmp/``。"""
        return self.build_dir / "tmp"

    @property
    def build_assets_dir(self) -> Path:
        """最终待上传至 GitHub Release 的成品目录 ``data/release_build/assets/``。"""
        return self.build_dir / "assets"

    @property
    def build_credits_dir(self) -> Path:
        """本地备份的贡献者名单输出目录 ``data/release_build/credits/``。"""
        return self.build_dir / "credits"

    @property
    def apk_build_tools_dir(self) -> Path:
        """APK 构建离线工具包目录（优先 ``data/apk-build-tools``，兼容旧目录位置）。"""
        primary = self.data_dir / "apk-build-tools"
        if primary.exists():
            return primary
        legacy = self.root_dir / "src" / "tools" / "build_release" / "apk-build-tools"
        return legacy if legacy.exists() else primary

    @property
    def keystore_path(self) -> Path:
        """按优先级查找 APK 签名 keystore 文件（项目根目录 -> 旧工具目录 -> data 目录）。"""
        candidates = [
            self.root_dir / self.keystore_filename,
            self.root_dir / "src" / "tools" / "build_release" / self.keystore_filename,
            self.data_dir / self.keystore_filename,
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return candidates[0]

    @property
    def source_branch(self) -> str:
        """当前目标源码分支名（``master`` 或 ``dev``）。"""
        return (
            self.source_branch_common
            if self.source_type == SourceType.COMMON
            else self.source_branch_dev
        )

    @property
    def game_dir_name(self) -> str:
        """本地游戏源码仓库文件夹名（不同分支隔离存放，互不干扰）。"""
        return (
            "degrees-of-lewdity-master"
            if self.source_type == SourceType.COMMON
            else "degrees-of-lewdity-dev"
        )

    @property
    def game_dir(self) -> Path:
        """本地游戏源码根目录。"""
        return self.root_dir / self.game_dir_name

    @property
    def game_texts_dir(self) -> Path:
        """游戏脚本与文本目录 ``<game_dir>/game/``。"""
        return self.game_dir / "game"

    @property
    def game_css_dir(self) -> Path:
        """游戏样式目录 ``<game_dir>/modules/css/``。"""
        return self.game_dir / "modules" / "css"

    @property
    def commits_file(self) -> Path:
        """记录各分支最近同步 commit SHA 的状态文件 ``data/json/commits.json``。"""
        return self.json_dir / "commits.json"

    @property
    def i18n_json_file(self) -> Path:
        """供 DoL-I18n-Mod 加载的最终聚合汉化词典 ``data/json/i18n.json``。"""
        return self.json_dir / "i18n.json"

    @property
    def paratranz_headers(self) -> dict[str, str]:
        """Paratranz REST API 认证请求头（遵循 OpenAPI v0.7.3 的 ``Bearer {TOKEN}`` 格式）。

        兼容用户在 ``.env`` 中直接填写裸 Token 或已带 ``Bearer `` 前缀两种写法。
        """
        token = self.paratranz_token.strip()
        if not token:
            return {}
        if token.lower().startswith("bearer "):
            return {"Authorization": token}
        return {"Authorization": f"Bearer {token}"}

    @property
    def github_headers(self) -> dict[str, str]:
        """GitHub REST API 标准请求头（带 API 版本号与可选 Bearer Token）。"""
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        return headers

    def raw_dict_version_dir(self, version: str) -> Path:
        """返回指定游戏版本号对应的本地词典根目录 ``data/raw_dicts/<branch>/<version>/``。"""
        return self.raw_dicts_dir / self.source_type.value / version

    def paratranz_export_dir(self) -> Path:
        """返回当前分支的 Paratranz 解压目录 ``data/paratranz/<branch>/``。"""
        return self.paratranz_dir / self.source_type.value


__all__ = ["Settings", "SourceType"]
