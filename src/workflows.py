"""GitHub Actions 工作流自动触发与状态轮询模块。

解决旧版 ``run_build.py`` 中 ``trigger_mod_loader()`` 与 ``trigger_i18n()`` 留空、
必须人工去浏览器手动点击触发工作流的痛点：
- 通过 GitHub REST API 发送 ``workflow_dispatch`` 事件；
- 自动匹配本次触发产生的 Run ID 并轮询直至 ``status == "completed"``；
- 支持并行触发 ``DoL-I18n-Build`` 与 ``DoLModLoaderBuild``，并允许通过配置指向个人 Fork
  或跳过无写权限的上游仓库触发。
"""

from __future__ import annotations

import asyncio
import datetime
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings
from .log import logger


class WorkflowDispatchError(RuntimeError):
    """GitHub Actions 工作流触发或执行失败异常。"""


@dataclass(slots=True)
class WorkflowRunResult:
    """单次 GitHub Actions 工作流运行结果摘要。"""

    repo: str  # 目标仓库 slug，例如 "NumberSir/DoL-I18n-Build"
    workflow_file: str  # 工作流文件名，例如 "Build-I18N-Json.yml"
    run_id: int | None  # GitHub Actions Run ID（不等待完成时为 None）
    status: str  # 运行状态：dispatched / queued / in_progress / completed
    conclusion: str | None  # 最终结论：success / failure / cancelled 等
    html_url: str = ""  # 网页端日志直达链接，便于失败时快速排查


def _parse_github_iso(ts: str) -> datetime.datetime:
    """将 GitHub API 返回的 UTC ISO-8601 时间戳（如 ``2026-12-01T12:00:00Z``）解析为带时区对象。"""
    return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))


class GitHubWorkflowAutomation:
    """GitHub Actions 自动化触发与等待客户端。"""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._external_client = client
        self._client: httpx.AsyncClient | None = client

    async def __aenter__(self) -> GitHubWorkflowAutomation:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url="https://api.github.com",
                headers=self.settings.github_headers,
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
            raise WorkflowDispatchError(
                "请使用 `async with GitHubWorkflowAutomation(settings) as wf:` 上下文管理器。"
            )
        return self._client

    def _ensure_token(self) -> None:
        if not self.settings.github_token:
            raise WorkflowDispatchError(
                "未配置 GITHUB_ACCESS_TOKEN，无法触发 GitHub Actions 工作流。"
            )

    async def dispatch_workflow(
        self,
        repo: str,
        workflow_file: str,
        *,
        ref: str = "main",
        inputs: dict[str, Any] | None = None,
        wait: bool = True,
        poll_interval: float | None = None,
        timeout: float | None = None,
    ) -> WorkflowRunResult:
        """触发指定仓库的 ``workflow_dispatch`` 工作流，并可选等待其运行完成。"""
        self._ensure_token()
        interval = poll_interval if poll_interval is not None else self.settings.workflow_poll_interval
        max_wait = timeout if timeout is not None else self.settings.workflow_timeout

        # 在触发前记录当前 UTC 时间戳：
        # GitHub workflow_dispatch 接口只返回 HTTP 204（不直接返回 run_id），
        # 因此后续需按 created_at >= dispatch_time - 10s（留 10 秒时钟漂移缓冲）反查新生成的 Run。
        dispatch_time = datetime.datetime.now(datetime.timezone.utc)
        url = f"/repos/{repo}/actions/workflows/{workflow_file}/dispatches"
        payload: dict[str, Any] = {"ref": ref}
        if inputs:
            payload["inputs"] = inputs

        logger.info(f"===== 正在触发工作流: {repo} / {workflow_file} (ref={ref}) ...")
        resp = await self.client.post(url, json=payload)
        if resp.status_code == 403:
            raise WorkflowDispatchError(
                f"无权限触发 {repo}/{workflow_file} (HTTP 403)。"
                f"请确认 GITHUB_ACCESS_TOKEN 具备 actions:write 权限，"
                f"或在 .env 中将其配置为你的 Fork，或跳过该仓库触发直接下载最新 Release。"
            )
        if resp.status_code not in (200, 201, 204):
            raise WorkflowDispatchError(
                f"触发工作流失败 {repo}/{workflow_file} (HTTP {resp.status_code}): {resp.text}"
            )

        if not wait:
            logger.info(f"##### 工作流已触发（不等待完成）: {repo} / {workflow_file}")
            return WorkflowRunResult(
                repo=repo,
                workflow_file=workflow_file,
                run_id=None,
                status="dispatched",
                conclusion=None,
            )

        # 第一阶段轮询：定位由本次 dispatch 刚刚创建出来的 Run ID（最多等待 2 分钟）
        run = await self._find_dispatched_run(
            repo=repo,
            workflow_file=workflow_file,
            since=dispatch_time - datetime.timedelta(seconds=10),
            poll_interval=min(interval, 5.0),
            discovery_timeout=min(max_wait, 120.0),
        )
        run_id = int(run["id"])
        html_url = str(run.get("html_url") or "")
        logger.info(f"已定位工作流运行实例: {repo} #{run_id} ({html_url})")

        # 第二阶段轮询：持续追踪该 Run 直至 status == "completed" 且校验 conclusion == "success"
        return await self._wait_for_run(
            repo=repo,
            workflow_file=workflow_file,
            run_id=run_id,
            poll_interval=interval,
            timeout=max_wait,
        )

    async def _find_dispatched_run(
        self,
        *,
        repo: str,
        workflow_file: str,
        since: datetime.datetime,
        poll_interval: float,
        discovery_timeout: float,
    ) -> dict[str, Any]:
        """轮询查找刚触发产生的 workflow_dispatch 运行记录。"""
        runs_url = f"/repos/{repo}/actions/workflows/{workflow_file}/runs"
        deadline = time.monotonic() + discovery_timeout

        while time.monotonic() < deadline:
            resp = await self.client.get(
                runs_url,
                params={"event": "workflow_dispatch", "per_page": 10},
            )
            resp.raise_for_status()
            runs = resp.json().get("workflow_runs") or []
            for run in runs:
                created_raw = run.get("created_at")
                if not created_raw:
                    continue
                if _parse_github_iso(str(created_raw)) >= since:
                    return run
            await asyncio.sleep(poll_interval)

        raise WorkflowDispatchError(
            f"在 {discovery_timeout:.0f}s 内未发现 {repo}/{workflow_file} 的新运行实例。"
        )

    async def _wait_for_run(
        self,
        *,
        repo: str,
        workflow_file: str,
        run_id: int,
        poll_interval: float,
        timeout: float,
    ) -> WorkflowRunResult:
        """持续轮询工作流运行状态直到完成或超时。"""
        run_url = f"/repos/{repo}/actions/runs/{run_id}"
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            resp = await self.client.get(run_url)
            resp.raise_for_status()
            data = resp.json()
            status = str(data.get("status") or "")
            conclusion = data.get("conclusion")
            html_url = str(data.get("html_url") or "")

            if status == "completed":
                result = WorkflowRunResult(
                    repo=repo,
                    workflow_file=workflow_file,
                    run_id=run_id,
                    status=status,
                    conclusion=str(conclusion) if conclusion is not None else None,
                    html_url=html_url,
                )
                if result.conclusion != "success":
                    raise WorkflowDispatchError(
                        f"工作流执行失败: {repo}/{workflow_file} #{run_id} "
                        f"(conclusion={result.conclusion}) -> {html_url}"
                    )
                logger.info(f"##### 工作流执行成功: {repo}/{workflow_file} #{run_id}")
                return result

            logger.info(f"\t等待 {repo}/{workflow_file} #{run_id} 完成 (status={status}) ...")
            await asyncio.sleep(poll_interval)

        raise WorkflowDispatchError(
            f"等待工作流 {repo}/{workflow_file} #{run_id} 超时 ({timeout:.0f}s)。"
        )

    async def trigger_i18n_build(
        self,
        *,
        wait: bool = True,
        inputs: dict[str, Any] | None = None,
    ) -> WorkflowRunResult:
        """触发 ``DoL-I18n-Build`` 汉化模组自动构建工作流。"""
        return await self.dispatch_workflow(
            self.settings.i18n_repo_slug,
            self.settings.i18n_workflow_file,
            ref=self.settings.i18n_workflow_ref,
            inputs=inputs,
            wait=wait,
        )

    async def trigger_modloader_build(
        self,
        *,
        wait: bool = True,
        inputs: dict[str, Any] | None = None,
    ) -> WorkflowRunResult:
        """触发 ``DoLModLoaderBuild`` 模组加载器与图片包自动构建工作流。"""
        return await self.dispatch_workflow(
            self.settings.modloader_repo_slug,
            self.settings.modloader_workflow_file,
            ref=self.settings.modloader_workflow_ref,
            inputs=inputs,
            wait=wait,
        )

    async def trigger_all_upstream_builds(
        self,
        *,
        trigger_i18n: bool = True,
        trigger_modloader: bool = True,
        wait: bool = True,
    ) -> list[WorkflowRunResult]:
        """按需并行触发上游 I18N 与 ModLoader 工作流。"""
        tasks = []
        if trigger_i18n:
            tasks.append(self.trigger_i18n_build(wait=wait))
        if trigger_modloader:
            tasks.append(self.trigger_modloader_build(wait=wait))
        if not tasks:
            return []
        return list(await asyncio.gather(*tasks))


__all__ = [
    "GitHubWorkflowAutomation",
    "WorkflowDispatchError",
    "WorkflowRunResult",
]
