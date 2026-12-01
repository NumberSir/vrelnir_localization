"""Paratranz 平台全功能异步 API 客户端。

覆盖汉化全流程中与 Paratranz 交互的所有场景：
- 查询项目信息与当前版本号；
- 列出项目已有文件，自动区分「新建文件」与「更新已有文件」；
- 并发受控地批量上传/增量同步提取好的 CSV 词典（支持 ``--dry-run``）；
- 异步触发制品导出并流式下载、解压汉化包（带指数退避重试）；
- 拉取项目贡献者列表供 ``CREDITS.md`` 自动化生成。
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import hashlib
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import BadZipFile, ZipFile

import aiofiles
import httpx

from .config import Settings, SourceType
from .log import logger

if TYPE_CHECKING:
    from .dict_pipeline import MergeManifest

# ParaTranz OpenAPI v0.7.3 定义的可重试瞬时状态码：
# - 423 Locked：文件正在被服务端更新或回滚锁定，稍后重试即可；
# - 429 Too Many Requests：触发每用户 480 req/min 全局限流；
# - 500/502/503/504：服务端或网关瞬时故障。
_RETRYABLE_STATUS_CODES = frozenset({423, 429, 500, 502, 503, 504})
_AUTH_ERROR_STATUS_CODES = frozenset({401, 403})


class ParatranzError(RuntimeError):
    """Paratranz API 调用异常。"""


def _format_api_error(resp: httpx.Response) -> str:
    """格式化 ParaTranz 接口错误响应。

    依据 OpenAPI v0.7.3，错误体通常为 ``{"message": "...", "code": "...", "id": "..."}``，
    此处将其拼接为易读诊断信息；非 JSON 响应则回退展示状态码与截断正文。
    """
    status = f"HTTP {resp.status_code}"
    try:
        payload = resp.json()
    except ValueError:
        text = resp.text.strip()
        return f"{status}: {text[:200]}" if text else status
    if isinstance(payload, dict):
        parts = [status]
        if payload.get("message"):
            parts.append(str(payload["message"]))
        if payload.get("code"):
            parts.append(f"code={payload['code']}")
        if payload.get("id"):
            parts.append(f"id={payload['id']}")
        return " | ".join(parts)
    return f"{status}: {payload}"


def _parse_retry_after(value: str | None, fallback: float) -> float:
    """安全解析 HTTP ``Retry-After`` 响应头（支持秒数，非法或缺失时回退默认值）。"""
    if not value:
        return fallback
    try:
        seconds = float(value.strip())
        return max(0.5, seconds)
    except ValueError:
        return fallback


@dataclass(slots=True)
class ParatranzFile:
    """Paratranz 项目中单个词典文件的元信息。"""

    id: int  # Paratranz 服务端分配的唯一文件 ID（更新/删除/上传译文时使用）
    name: str  # 完整相对路径文件名（OpenAPI v0.7.3 不再单独返回 folder，路径直接含在 name 中）
    folder: str = ""  # 兼容旧版或自定义 Mock 中独立返回的虚拟目录字段
    hash: str = ""  # 服务端记录的文件内容 MD5（用于上传前快速比对跳过未变动文件）
    total: int = 0  # 词条总数
    translated: int = 0  # 已翻译词条数

    @property
    def normalized_path(self) -> str:
        """规整后的相对路径（POSIX 风格，去除首尾斜杠）。

        注意：Paratranz 不同版本的接口有时将目录拼在 ``name`` 里、有时拆到 ``folder`` 里，
        此处做去重拼接，确保与本地 ``csv/game/`` 下的相对路径一一对应。
        """
        name_clean = self.name.strip("/")
        if self.folder:
            folder_clean = self.folder.strip("/")
            if name_clean.startswith(f"{folder_clean}/"):
                return name_clean
            return f"{folder_clean}/{name_clean}"
        return name_clean


@dataclass(slots=True)
class UploadStats:
    """将合并后词典同步更新至 Paratranz 的统计结果。"""

    total_candidates: int = 0  # 本次计划上传（新增 + 更新 + 归档）的文件总数
    created: int = 0  # 远端新建的常规词典文件数
    updated: int = 0  # 远端原地更新的常规词典文件数
    archived: int = 0  # 上传至「失效词条/」或「移除文件/」的归档文件数
    deleted: int = 0  # 归档成功后从远端原路径删除的旧文件数
    skipped: int = 0  # 经比对内容未变动而跳过上传的文件数
    failed: list[str] = field(default_factory=list)  # 同步失败的相对路径列表（供排查重试）


def _parse_iso_datetime(value: str) -> datetime.datetime | None:
    """解析 Paratranz 接口返回的 ISO-8601 UTC 时间字符串（如 ``2026-12-01T15:30:00.000Z``）。"""
    raw = value.strip()
    if not raw:
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    # 若服务端返回了无时区时间戳，统一按 UTC 处理以便安全比较
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _extract_artifact_time(artifact_info: Any) -> datetime.datetime | None:
    """从 Paratranz 制品接口返回体中提取最新压缩包生成时间。

    兼容官方 OpenAPI v0.7.3 的两种返回形态：
    1. ``GET /projects/{id}/artifacts/latest`` 返回单个 ``Artifact`` 对象（或 ``null``）：
       ``{"id": ..., "createdAt": "2026-12-01T15:30:00.000Z", ...}``；
    2. ``GET /projects/{id}/artifacts`` 返回分页列表包装对象：
       ``{"page": 1, "pageSize": 50, "results": [{"id": ..., "createdAt": "..."}, ...]}``。
    """
    if artifact_info is None:
        return None

    # 形态 A：分页列表包装对象 {"results": [...]} 或直接列表 [...]
    if isinstance(artifact_info, dict) and isinstance(artifact_info.get("results"), list):
        candidates = [
            t
            for item in artifact_info["results"]
            if (t := _extract_artifact_time(item)) is not None
        ]
        return max(candidates) if candidates else None
    if isinstance(artifact_info, list):
        candidates = [
            t for item in artifact_info if (t := _extract_artifact_time(item)) is not None
        ]
        return max(candidates) if candidates else None

    # 形态 B：单个 Artifact 对象
    if not isinstance(artifact_info, dict):
        return None
    for key in ("createdAt", "created_at", "updatedAt", "updated_at"):
        raw = artifact_info.get(key)
        if isinstance(raw, str):
            parsed = _parse_iso_datetime(raw)
            if parsed is not None:
                return parsed
    return None


def _csv_has_translations(filepath: Path) -> bool:
    """检查 CSV 文件中是否包含至少一条非空译文（第 3 列）。

    用于在新建文件（如 ``失效词条`` / ``移除文件`` 或重命名文件）后，
    判断是否需要追加调用 ``POST /files/{fileId}/translation`` 把本地已有译文一并推上 Paratranz。
    """
    try:
        with filepath.open("r", encoding="utf-8-sig", newline="") as fp:
            for row in csv.reader(fp):
                if len(row) >= 3 and row[2].strip():
                    return True
    except OSError:
        return False
    return False


class ParatranzClient:
    """Paratranz REST API 异步客户端。"""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._external_client = client
        self._client: httpx.AsyncClient | None = client

    async def __aenter__(self) -> ParatranzClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.settings.paratranz_base_url,
                headers=self.settings.paratranz_headers,
                verify=self.settings.verify_ssl,
                timeout=self.settings.http_timeout,
                follow_redirects=True,
            )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._external_client is None and self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise ParatranzError("请使用 `async with ParatranzClient(settings) as pt:` 上下文管理器。")
        return self._client

    def _ensure_token(self) -> None:
        if not self.settings.paratranz_token:
            raise ParatranzError(
                "未配置 PARATRANZ_TOKEN，请在 .env 中填写个人设置里的 API Token。"
            )

    @property
    def _project_prefix(self) -> str:
        return f"/projects/{self.settings.paratranz_project_id}"

    def _url(self, suffix: str = "") -> str:
        """构造项目子路径 URL，自动兼容未配置 ``base_url`` 的外部复用 ``httpx.AsyncClient``。"""
        rel = f"{self._project_prefix}{suffix}"
        if str(self.client.base_url):
            return rel
        return f"{self.settings.paratranz_base_url}{rel}"

    def _extra_headers(self) -> dict[str, str]:
        """当外部传入的 ``AsyncClient`` 未携带认证头时，按需补充 ``Authorization: Bearer ...``。"""
        if any(k.lower() == "authorization" for k in self.client.headers):
            return {}
        return self.settings.paratranz_headers

    # ===== 项目信息与成员 =====

    async def get_project_info(self) -> dict[str, Any]:
        """获取项目详情 JSON（``GET /projects/{projectId}``）。"""
        self._ensure_token()

        async def _call() -> dict[str, Any]:
            resp = await self.client.get(self._url(), headers=self._extra_headers())
            resp.raise_for_status()
            return resp.json()

        return await self._run_with_rate_retry(_call)

    async def get_current_version(self) -> str:
        """获取 Paratranz 项目扩展字段中记录的当前汉化版本号（``extra.version``）。"""
        info = await self.get_project_info()
        extra = info.get("extra") or {}
        return str(extra.get("version", "unknown"))

    async def update_project_version(self, version: str) -> dict[str, Any]:
        """更新 Paratranz 项目扩展字段中的版本号（``PUT /projects/{projectId}``，需管理员权限）。

        先拉取当前 ``Project`` 对象再仅修改 ``extra.version`` 写回，避免覆盖其他项目设置。
        """
        self._ensure_token()
        clean_version = version.strip()
        if not clean_version:
            raise ValueError("版本号不能为空")

        project = await self.get_project_info()
        extra = dict(project.get("extra") or {})
        extra["version"] = clean_version
        project["extra"] = extra

        async def _call() -> dict[str, Any]:
            resp = await self.client.put(
                self._url(),
                json=project,
                headers=self._extra_headers(),
            )
            resp.raise_for_status()
            return resp.json()

        updated = await self._run_with_rate_retry(_call)
        logger.info(f"##### 已更新 Paratranz 项目版本号 -> {clean_version}")
        return updated

    async def get_members(
        self,
        *,
        begin: str | None = None,
        end: str | None = None,
    ) -> list[dict[str, Any]]:
        """获取项目所有成员及贡献积分信息（``GET /projects/{projectId}/members``，不分页）。

        可选按 ISO-8601 时间范围 ``begin`` / ``end`` 过滤贡献统计区间。
        """
        self._ensure_token()
        params: dict[str, str] = {}
        if begin:
            params["begin"] = begin
        if end:
            params["end"] = end

        async def _call() -> list[dict[str, Any]]:
            resp = await self.client.get(
                self._url("/members"),
                params=params or None,
                headers=self._extra_headers(),
            )
            resp.raise_for_status()
            return list(resp.json())

        return await self._run_with_rate_retry(_call)

    # ===== Stage 3: 文件列表与上传/增量同步 =====

    async def list_files(self, *, lightweight: bool = False) -> dict[str, ParatranzFile]:
        """列出 Paratranz 项目中所有文件，返回 ``{normalized_path: ParatranzFile}`` 映射。

        依据 OpenAPI v0.7.3：``GET /projects/{projectId}/files`` 不分页，直接返回扁平数组；
        - ``lightweight=False``（默认）：返回完整 ``File`` 对象（含 ``hash`` MD5，可用于上传前跳过未变文件）；
        - ``lightweight=True``：附带 ``?list=true`` 仅拉取精简 ``TinyFile``（``id/name/project``），体积更小。
        """
        self._ensure_token()
        params = {"list": "true"} if lightweight else None

        async def _call() -> Any:
            resp = await self.client.get(
                self._url("/files"),
                params=params,
                headers=self._extra_headers(),
            )
            resp.raise_for_status()
            return resp.json()

        payload = await self._run_with_rate_retry(_call)
        items = payload.get("results", payload) if isinstance(payload, dict) else payload

        mapping: dict[str, ParatranzFile] = {}
        for item in items:
            pf = ParatranzFile(
                id=int(item["id"]),
                name=str(item["name"]),
                folder=str(item.get("folder") or ""),
                hash=str(item.get("hash") or ""),
                total=int(item.get("total") or 0),
                translated=int(item.get("translated") or 0),
            )
            mapping[pf.normalized_path] = pf
        return mapping

    async def upload_file(
        self,
        local_file: Path,
        *,
        remote_dir: str = "",
        existing_file_id: int | None = None,
        incremental: bool = False,
        skip: bool = False,
    ) -> dict[str, Any]:
        """上传单个文件至 Paratranz（指定 ``existing_file_id`` 时执行更新，否则新建）。

        兼容 OpenAPI v0.7.3 响应细节：
        - 新建文件返回 ``204 No Content`` 表示文件无有效词条、服务端未创建文件，统一返回 ``{"status": "empty"}``；
        - 更新文件返回 ``{"status": "hashMatched"}`` 表示内容与远端完全一致，未产生新修订；
        - 更新文件可选传 ``incremental=True``（增量合并）或 ``skip=True``（忽略解析错误行）。
        """
        self._ensure_token()
        content = local_file.read_bytes()
        files = {"file": (local_file.name, content, "text/csv; charset=utf-8")}
        headers = self._extra_headers()

        if existing_file_id is not None:
            url = self._url(f"/files/{existing_file_id}")
            data: dict[str, str] = {}
            if incremental:
                data["incremental"] = "true"
            if skip:
                data["skip"] = "true"
            resp = await self.client.post(url, files=files, data=data or None, headers=headers)
        else:
            url = self._url("/files")
            data = {"path": remote_dir.strip("/")} if remote_dir.strip("/") else {}
            resp = await self.client.post(url, files=files, data=data or None, headers=headers)

        if resp.status_code == 204:
            return {"status": "empty"}
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    async def upload_translation(
        self,
        file_id: int,
        local_file: Path,
        *,
        force: bool = False,
        skip: bool = False,
    ) -> dict[str, Any]:
        """为指定 Paratranz 文件上传译文内容（``POST /projects/{id}/files/{fileId}/translation``）。

        - ``force=True``：强制覆盖远端已有译文（默认 ``False``，仅填充未翻译词条）；
        - ``skip=True``：跳过格式异常行继续导入。
        """
        self._ensure_token()
        content = local_file.read_bytes()
        files = {"file": (local_file.name, content, "text/csv; charset=utf-8")}
        data: dict[str, str] = {}
        if force:
            data["force"] = "true"
        if skip:
            data["skip"] = "true"
        resp = await self.client.post(
            self._url(f"/files/{file_id}/translation"),
            files=files,
            data=data or None,
            headers=self._extra_headers(),
        )
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    async def delete_file(self, file_id: int) -> None:
        """删除 Paratranz 项目中的指定文件（``DELETE /projects/{id}/files/{fileId}``）。"""
        self._ensure_token()
        resp = await self.client.delete(
            self._url(f"/files/{file_id}"),
            headers=self._extra_headers(),
        )
        resp.raise_for_status()

    @staticmethod
    def _extract_file_id(payload: dict[str, Any]) -> int | None:
        """从 Paratranz 创建/更新文件接口返回体中提取 ``file.id``。"""
        if not isinstance(payload, dict):
            return None
        if "id" in payload:
            try:
                return int(payload["id"])
            except (TypeError, ValueError):
                return None
        file_obj = payload.get("file")
        if isinstance(file_obj, dict) and "id" in file_obj:
            try:
                return int(file_obj["id"])
            except (TypeError, ValueError):
                return None
        return None

    async def _run_with_rate_retry(self, coro_factory, *, retries: int = 3):
        """执行请求并在遇到可恢复的限流/锁冲突/瞬时故障时自动退避重试。

        依据 ParaTranz OpenAPI v0.7.3：
        - ``429``：触发每用户 480 req/min 限流，优先遵循 ``Retry-After`` 响应头等待；
        - ``423``：目标文件正在被服务端更新或回滚锁定，短退避后重试；
        - ``500/502/503/504`` 与网络传输异常：指数退避重试；
        - ``400/401/403/404/405`` 等确定性客户端错误立即抛出，不浪费重试次数。
        """
        for attempt in range(1, retries + 1):
            try:
                return await coro_factory()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in _RETRYABLE_STATUS_CODES and attempt < retries:
                    if status == 429:
                        delay = _parse_retry_after(
                            exc.response.headers.get("Retry-After"),
                            fallback=5.0 * attempt,
                        )
                    elif status == 423:
                        delay = 2.0 * attempt
                    else:
                        delay = 1.5 * attempt
                    logger.warning(
                        f"\tParatranz 请求暂遇 {_format_api_error(exc.response)}，"
                        f"{delay:.1f}s 后第 {attempt + 1}/{retries} 次重试 ..."
                    )
                    await asyncio.sleep(delay)
                    continue
                raise
            except (httpx.TransportError, OSError) as exc:
                if attempt == retries:
                    raise
                delay = 1.5 * attempt
                logger.warning(
                    f"\tParatranz 网络异常 ({exc})，{delay:.1f}s 后第 {attempt + 1}/{retries} 次重试 ..."
                )
                await asyncio.sleep(delay)

    async def sync_merged_manifest(
        self,
        csv_game_root: Path,
        manifest: MergeManifest,
        *,
        include_archives: bool = True,
        delete_removed: bool = False,
        upload_translations_for_new: bool = True,
        dry_run: bool = False,
        retries: int = 3,
    ) -> UploadStats:
        """根据比对合并产出的 :class:`MergeManifest` 精准更新 Paratranz 线上内容。

        安全与优化机制：
        1. 跳过 ``manifest.unchanged_files``，并在更新前比对本地 MD5 与远端 ``File.hash``，
           以及识别服务端返回的 ``hashMatched`` / ``204 empty``，最大限度节省 API 配额；
        2. 仅上传 ``created_files``、``updated_files``（已继承旧键名与译文）及归档文件
           （``失效词条/<old_version>/...`` 与 ``移除文件/<old_version>/...``）；
        3. 新建的含译文文件（如归档或重命名文件）自动追加调用 ``upload_translation``；
        4. 若启用 ``delete_removed=True``，仅在其归档副本确认存在后才并发删除远端原路径旧文件。
        """
        if not csv_game_root.exists():
            raise FileNotFoundError(f"合并后词典目录不存在: {csv_game_root}")

        regular_targets = [*manifest.created_files, *manifest.updated_files]
        archive_targets = (
            [*manifest.obsolete_files, *manifest.removed_archive_files]
            if include_archives
            else []
        )
        all_upload_targets = [
            *((rel, False) for rel in regular_targets),
            *((rel, True) for rel in archive_targets),
        ]

        stats = UploadStats(
            total_candidates=len(all_upload_targets),
            skipped=len(manifest.unchanged_files),
        )
        logger.info(
            f"===== 开始根据合并清单更新 Paratranz (dry_run={dry_run}) | "
            f"新增/更新 {len(regular_targets)} / 归档 {len(archive_targets)} / "
            f"跳过未变 {stats.skipped} / 待删旧文件 {len(manifest.removed_remote_paths) if delete_removed else 0} ..."
        )

        if not all_upload_targets and not (delete_removed and manifest.removed_remote_paths):
            logger.info("本次比对无任何需要同步到 Paratranz 的变更。")
            return stats

        remote_files = (
            {}
            if dry_run and not self.settings.paratranz_token
            else await self.list_files()
        )
        semaphore = asyncio.Semaphore(max(1, self.settings.paratranz_upload_concurrency))
        archived_ok: set[str] = set()

        async def _upload_one(rel_posix: str, is_archive: bool) -> None:
            local_path = csv_game_root / Path(rel_posix)
            if not local_path.exists():
                logger.warning(f"\t合并清单中记录的文件不存在，跳过: {rel_posix}")
                return

            remote_dir = Path(rel_posix).parent.as_posix()
            if remote_dir == ".":
                remote_dir = ""
            existing = remote_files.get(rel_posix)

            # 本地 MD5 与远端 File.hash 完全一致时直接跳过上传，避免无效请求
            if existing is not None and existing.hash:
                local_md5 = hashlib.md5(local_path.read_bytes()).hexdigest()
                if local_md5.lower() == existing.hash.lower():
                    stats.skipped += 1
                    if is_archive:
                        archived_ok.add(rel_posix)
                    logger.debug(f"\t[MD5 匹配跳过] {rel_posix}")
                    return

            if dry_run:
                tag = "ARCHIVE" if is_archive else ("UPDATE" if existing else "CREATE")
                logger.info(f"\t[DRY-RUN] {tag} {rel_posix}")
                if is_archive:
                    stats.archived += 1
                    archived_ok.add(rel_posix)
                elif existing:
                    stats.updated += 1
                else:
                    stats.created += 1
                return

            async with semaphore:
                try:
                    resp_data = await self._run_with_rate_retry(
                        lambda: self.upload_file(
                            local_path,
                            remote_dir=remote_dir,
                            existing_file_id=existing.id if existing else None,
                        ),
                        retries=retries,
                    )
                    status_flag = str(resp_data.get("status") or "") if isinstance(resp_data, dict) else ""

                    # 服务端返回 204 empty（无有效词条未创建）
                    if status_flag == "empty":
                        stats.skipped += 1
                        logger.info(f"\t[空词条跳过] {rel_posix}")
                        return

                    # 服务端返回 hashMatched（内容与远端完全一致未产生新修订）
                    if status_flag == "hashMatched":
                        stats.skipped += 1
                        if is_archive:
                            archived_ok.add(rel_posix)
                        logger.debug(f"\t[服务端 hashMatched 跳过] {rel_posix}")
                        return

                    # 若是新建文件且本地已有合并好的译文（如失效词条/移除文件/重命名文件），同步上传译文
                    if (
                        existing is None
                        and upload_translations_for_new
                        and _csv_has_translations(local_path)
                    ):
                        new_file_id = self._extract_file_id(resp_data)
                        if new_file_id is not None:
                            await self._run_with_rate_retry(
                                lambda: self.upload_translation(new_file_id, local_path),
                                retries=retries,
                            )

                    if is_archive:
                        stats.archived += 1
                        archived_ok.add(rel_posix)
                    elif existing:
                        stats.updated += 1
                    else:
                        stats.created += 1
                except httpx.HTTPStatusError as exc:
                    logger.error(f"\t更新 Paratranz 失败 {rel_posix}: {_format_api_error(exc.response)}")
                    stats.failed.append(rel_posix)
                except Exception as exc:
                    logger.error(f"\t更新 Paratranz 失败 {rel_posix}: {exc}")
                    stats.failed.append(rel_posix)

        await asyncio.gather(*(_upload_one(rel, is_arc) for rel, is_arc in all_upload_targets))

        # 仅在归档成功（或未启用归档检查时）并发删除远端已移除的旧文件
        if delete_removed and manifest.removed_remote_paths:

            async def _delete_one(old_rel: str) -> None:
                expected_archive = (Path("移除文件") / manifest.old_version / Path(old_rel)).as_posix()
                if include_archives and expected_archive not in archived_ok:
                    logger.warning(f"\t因归档未成功，跳过删除远端旧文件: {old_rel}")
                    return

                remote_entry = remote_files.get(old_rel)
                if dry_run:
                    logger.info(
                        f"\t[DRY-RUN] DELETE {old_rel}"
                        + (f" (id={remote_entry.id})" if remote_entry else " (未在远端找到)")
                    )
                    stats.deleted += 1
                    return

                if remote_entry is None:
                    return

                async with semaphore:
                    try:
                        await self._run_with_rate_retry(
                            lambda: self.delete_file(remote_entry.id),
                            retries=retries,
                        )
                        stats.deleted += 1
                    except httpx.HTTPStatusError as exc:
                        logger.error(
                            f"\t删除远端旧文件失败 {old_rel}: {_format_api_error(exc.response)}"
                        )
                        stats.failed.append(f"DELETE:{old_rel}")
                    except Exception as exc:
                        logger.error(f"\t删除远端旧文件失败 {old_rel}: {exc}")
                        stats.failed.append(f"DELETE:{old_rel}")

            await asyncio.gather(*(_delete_one(old_rel) for old_rel in manifest.removed_remote_paths))

        logger.info(
            f"##### Paratranz 合并同步完成: 新建 {stats.created} / 更新 {stats.updated} / "
            f"归档 {stats.archived} / 删除 {stats.deleted} / 跳过未变 {stats.skipped} / 失败 {len(stats.failed)}"
        )
        return stats

    async def sync_directory(
        self,
        csv_game_root: Path,
        *,
        only_files: list[Path] | None = None,
        dry_run: bool = False,
        retries: int = 3,
    ) -> UploadStats:
        """将本地提取出的 CSV 词典目录批量/增量同步到 Paratranz。

        会自动拉取远端文件清单：
        - 远端已存在同名路径且 MD5 一致 -> 直接跳过；
        - 远端已存在同名路径且内容变化 -> 调用 ``POST /files/{id}`` 原地更新（保留已有译文）；
        - 远端不存在 -> 调用 ``POST /files`` 连同 ``path`` 目录创建新文件；
        - 自动忽略 ``失效词条`` 与 ``移除文件`` 归档目录。
        """
        if not csv_game_root.exists():
            raise FileNotFoundError(f"待上传词典目录不存在: {csv_game_root}")

        if only_files is not None:
            candidates = sorted(
                p for p in only_files if p.exists() and p.suffix == ".csv"
            )
        else:
            candidates = sorted(
                p
                for p in csv_game_root.rglob("*.csv")
                if "失效词条" not in p.parts and "移除文件" not in p.parts
            )

        stats = UploadStats(total_candidates=len(candidates))
        if not candidates:
            logger.info("没有需要上传到 Paratranz 的 CSV 文件。")
            return stats

        logger.info(
            f"===== 开始同步 {len(candidates)} 个词典文件到 Paratranz "
            f"(dry_run={dry_run}) ..."
        )
        remote_files = {} if dry_run and not self.settings.paratranz_token else await self.list_files()
        semaphore = asyncio.Semaphore(max(1, self.settings.paratranz_upload_concurrency))

        async def _sync_one(csv_path: Path) -> None:
            rel_posix = csv_path.relative_to(csv_game_root).as_posix()
            remote_dir = csv_path.relative_to(csv_game_root).parent.as_posix()
            if remote_dir == ".":
                remote_dir = ""
            existing = remote_files.get(rel_posix)

            if existing is not None and existing.hash:
                local_md5 = hashlib.md5(csv_path.read_bytes()).hexdigest()
                if local_md5.lower() == existing.hash.lower():
                    stats.skipped += 1
                    return

            if dry_run:
                action = f"UPDATE(id={existing.id})" if existing else "CREATE"
                logger.info(f"\t[DRY-RUN] {action} {rel_posix}")
                if existing:
                    stats.updated += 1
                else:
                    stats.created += 1
                return

            async with semaphore:
                try:
                    resp_data = await self._run_with_rate_retry(
                        lambda: self.upload_file(
                            csv_path,
                            remote_dir=remote_dir,
                            existing_file_id=existing.id if existing else None,
                        ),
                        retries=retries,
                    )
                    status_flag = str(resp_data.get("status") or "") if isinstance(resp_data, dict) else ""
                    if status_flag in {"empty", "hashMatched"}:
                        stats.skipped += 1
                    elif existing:
                        stats.updated += 1
                    else:
                        stats.created += 1
                except httpx.HTTPStatusError as exc:
                    logger.error(f"\t上传失败 {rel_posix}: {_format_api_error(exc.response)}")
                    stats.failed.append(rel_posix)
                except Exception as exc:
                    logger.error(f"\t上传失败 {rel_posix}: {exc}")
                    stats.failed.append(rel_posix)

        await asyncio.gather(*(_sync_one(path) for path in candidates))
        logger.info(
            f"##### Paratranz 同步完成: 新建 {stats.created} / 更新 {stats.updated} / "
            f"跳过 {stats.skipped} / 失败 {len(stats.failed)}"
        )
        return stats

    # ===== Stage 4: 导出、轮询等待、下载与解压汉化包 =====

    async def get_artifact_info(self) -> dict[str, Any] | None:
        """查询当前项目最新导出制品的元信息（``GET /projects/{id}/artifacts/latest``）。

        依据 ParaTranz OpenAPI v0.7.3：
        - ``GET /projects/{id}/artifacts`` 返回分页列表 ``{"page", "results": [Artifact, ...]}``；
        - ``GET /projects/{id}/artifacts/latest`` 直接返回最新单个 ``Artifact`` 对象（无制品时返回 ``null``）。
        """
        self._ensure_token()
        resp = await self.client.get(
            self._url("/artifacts/latest"),
            headers=self._extra_headers(),
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            return data
        return None

    async def get_job_info(self, job_id: int) -> dict[str, Any] | None:
        """查询异步导出任务进度（``GET /projects/{id}/jobs/{jobId}``）。

        ``status`` 枚举含义（ParaTranz OpenAPI v0.7.3）：
        - ``0``：未开始或正在执行（可结合 ``startedAt`` 判断）；
        - ``1``：执行成功；
        - ``2``：执行失败。
        """
        self._ensure_token()
        resp = await self.client.get(
            self._url(f"/jobs/{job_id}"),
            headers=self._extra_headers(),
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None

    async def trigger_export(self) -> tuple[datetime.datetime, int | None]:
        """异步触发 Paratranz 制品导出，返回 ``(触发时间, job_id)``。

        设计说明：
        - 优先使用服务端在 ``Job`` 响应中返回的 ``createdAt`` 作为基准触发时间，
          彻底避免本地电脑时钟与 Paratranz 服务器时钟偏差导致时间比较失效；
        - 若请求超时或未返回 ``createdAt``，则回退使用本地记录的 UTC 触发时间。
        """
        self._ensure_token()
        local_triggered_at = datetime.datetime.now(datetime.timezone.utc)
        job_id: int | None = None
        triggered_at = local_triggered_at

        logger.info(
            f"===== 正在触发 Paratranz 汉化包导出 (local_time={local_triggered_at.isoformat()}) ..."
        )
        try:
            resp = await self.client.post(
                self._url("/artifacts"),
                headers=self._extra_headers(),
            )
            resp.raise_for_status()
            payload = resp.json() if resp.content else None
            if isinstance(payload, dict):
                if payload.get("id") is not None:
                    try:
                        job_id = int(payload["id"])
                    except (TypeError, ValueError):
                        job_id = None
                server_time = _extract_artifact_time(payload)
                if server_time is not None:
                    triggered_at = server_time
            logger.info(
                f"##### Paratranz 导出任务已触发 (job_id={job_id}, trigger_time={triggered_at.isoformat()})"
            )
        except httpx.TimeoutException:
            logger.warning("Paratranz 导出接口响应超时，将通过轮询检查导出压缩包生成时间。")
        return triggered_at, job_id

    async def wait_for_export(
        self,
        triggered_at: datetime.datetime,
        *,
        job_id: int | None = None,
        previous_artifact_time: datetime.datetime | None = None,
        poll_interval: float = 10.0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """轮询等待新导出的压缩包就绪，直到压缩包 ``createdAt`` 严格新于触发导出时间。

        同时结合官方 ``GET /projects/{id}/jobs/{jobId}``（若拿到了 ``job_id``）：
        - 若服务端任务状态变为 ``2``（执行失败），立即报错中止，不再白等至超时；
        - 若查询接口返回 ``401/403``（Token 无效或非项目管理员），立即报错中止；
        - 只有当 ``GET /projects/{id}/artifacts/latest`` 返回的 ``createdAt`` 严格晚于
          触发导出时间（以及触发前的旧压缩包时间）时才放行下载。
        """
        self._ensure_token()
        if triggered_at.tzinfo is None:
            triggered_at = triggered_at.replace(tzinfo=datetime.timezone.utc)

        # 目标门槛时间：必须严格晚于触发导出时间（若已知旧制品时间，也须晚于旧制品时间）
        threshold = triggered_at
        if previous_artifact_time is not None and previous_artifact_time > threshold:
            threshold = previous_artifact_time

        deadline = time.monotonic() + timeout
        attempt = 0
        logger.info("===== 正在轮询等待 Paratranz 新导出压缩包就绪 ...")

        while True:
            attempt += 1

            # 1. 若已知 job_id，检查后台导出任务进度；失败（status == 2）时立即中止
            job_state_hint = ""
            if job_id is not None:
                try:
                    job_info = await self.get_job_info(job_id)
                except httpx.HTTPError:
                    job_info = None
                if isinstance(job_info, dict):
                    job_status = job_info.get("status")
                    if job_status == 2:
                        raise ParatranzError(
                            f"Paratranz 导出任务执行失败 (job_id={job_id}, result={job_info.get('result')})"
                        )
                    if job_status == 0:
                        job_state_hint = "（任务执行中）" if job_info.get("startedAt") else "（任务排队中）"
                    elif job_status == 1:
                        job_state_hint = "（任务已完成）"

            # 2. 查询最新导出压缩包元信息并比对生成时间
            try:
                info = await self.get_artifact_info()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _AUTH_ERROR_STATUS_CODES:
                    raise ParatranzError(
                        f"查询 Paratranz 最新制品无权限（需项目管理员 Token）: {_format_api_error(exc.response)}"
                    ) from exc
                logger.warning(f"\t轮询第 {attempt} 次查询最新制品失败: {_format_api_error(exc.response)}")
                info = None
            except httpx.HTTPError as exc:
                logger.warning(f"\t轮询第 {attempt} 次查询最新制品失败: {exc}")
                info = None

            artifact_time = _extract_artifact_time(info)
            if artifact_time is not None and artifact_time > threshold:
                logger.info(
                    f"##### Paratranz 新导出包已就绪 "
                    f"(artifact_time={artifact_time.isoformat()} > trigger_time={triggered_at.isoformat()})"
                )
                return info or {}

            if time.monotonic() >= deadline:
                latest_str = artifact_time.isoformat() if artifact_time else "无记录"
                raise ParatranzError(
                    f"等待 Paratranz 导出压缩包更新超时 ({timeout:.0f}s)："
                    f"最新制品时间={latest_str}，触发时间={triggered_at.isoformat()}"
                )

            logger.info(
                f"\t轮询第 {attempt} 次{job_state_hint}：当前压缩包时间="
                f"{artifact_time.isoformat() if artifact_time else '无'}，"
                f"尚未新于触发时间 {triggered_at.isoformat()}，{poll_interval:.1f}s 后重试 ..."
            )
            await asyncio.sleep(poll_interval)

    async def download_export(self, zip_path: Path, *, retries: int = 3) -> Path:
        """流式下载 Paratranz 导出压缩包，内置指数退避重试（遇 401/403/404 立即失败）。"""
        self._ensure_token()
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        url = self._url("/artifacts/download")
        headers = self._extra_headers()

        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                logger.info(f"===== 正在下载 Paratranz 汉化包 (第 {attempt}/{retries} 次) ...")
                async with self.client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code in (_AUTH_ERROR_STATUS_CODES | {404}):
                        await resp.aread()
                        raise ParatranzError(
                            f"下载 Paratranz 汉化包失败（不可重试）: {_format_api_error(resp)}"
                        )
                    resp.raise_for_status()
                    async with aiofiles.open(zip_path, "wb") as afp:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            await afp.write(chunk)
                # 验证下载结果是否为有效 ZIP
                with ZipFile(zip_path, "r") as zfp:
                    if zfp.testzip() is not None:
                        raise BadZipFile("下载的 ZIP 文件校验失败")
                logger.info(f"##### Paratranz 汉化包已下载至 {zip_path}")
                return zip_path
            except ParatranzError:
                raise
            except httpx.HTTPStatusError as exc:
                last_err = exc
                logger.warning(
                    f"下载 Paratranz 汉化包失败 (第 {attempt} 次): {_format_api_error(exc.response)}"
                )
                if attempt < retries:
                    await asyncio.sleep(2.0 * attempt)
            except (httpx.HTTPError, BadZipFile, OSError) as exc:
                last_err = exc
                logger.warning(f"下载 Paratranz 汉化包失败 (第 {attempt} 次): {exc}")
                if attempt < retries:
                    await asyncio.sleep(2.0 * attempt)

        raise ParatranzError(f"连续 {retries} 次下载 Paratranz 汉化包失败: {last_err}")

    async def download_and_extract(
        self,
        *,
        trigger: bool = True,
        wait_for_fresh_export: bool = True,
        poll_interval: float = 10.0,
        export_timeout: float = 300.0,
        retries: int = 3,
    ) -> Path:
        """触发导出 -> 轮询等待新压缩包就绪 -> 流式下载 -> 清理解压至本地 Paratranz 目录。"""
        if trigger:
            # 触发前先尝试记录当前旧制品时间，辅助判断服务端是否已产出新压缩包
            previous_time: datetime.datetime | None = None
            if wait_for_fresh_export:
                try:
                    previous_time = _extract_artifact_time(await self.get_artifact_info())
                except httpx.HTTPError:
                    previous_time = None

            triggered_at, job_id = await self.trigger_export()
            if wait_for_fresh_export:
                await self.wait_for_export(
                    triggered_at,
                    job_id=job_id,
                    previous_artifact_time=previous_time,
                    poll_interval=poll_interval,
                    timeout=export_timeout,
                )

        suffix = "" if self.settings.source_type == SourceType.COMMON else "dev"
        zip_path = self.settings.temp_dir / f"paratranz_export{suffix}.zip"
        dest_dir = self.settings.paratranz_export_dir()

        await self.download_export(zip_path, retries=retries)

        if dest_dir.exists():
            shutil.rmtree(dest_dir, ignore_errors=True)
        dest_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"===== 正在解压汉化包 -> {dest_dir} ...")
        with ZipFile(zip_path, "r") as zfp:
            zfp.extractall(dest_dir)
        logger.info("##### Paratranz 汉化包解压完成")
        return dest_dir


class Paratranz:
    """兼容旧版调用方式（``from src import Paratranz``）的轻量封装。"""

    def __init__(self, type_: str = "common", settings: Settings | None = None) -> None:
        self._settings = settings or Settings.from_env(source_type=type_)

    def get_current_version(self) -> str:
        async def _run() -> str:
            async with ParatranzClient(self._settings) as client:
                return await client.get_current_version()

        return asyncio.run(_run())

    async def download_from_paratranz(self) -> bool:
        try:
            async with ParatranzClient(self._settings) as client:
                await client.download_and_extract(trigger=True)
            return True
        except Exception as exc:
            logger.error(f"下载 Paratranz 汉化包失败: {exc}")
            return False


__all__ = [
    "Paratranz",
    "ParatranzClient",
    "ParatranzError",
    "ParatranzFile",
    "UploadStats",
]
