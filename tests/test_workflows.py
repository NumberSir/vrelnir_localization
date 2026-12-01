from __future__ import annotations

import datetime
import unittest

import httpx

from src.config import Settings
from src.workflows import GitHubWorkflowAutomation, WorkflowDispatchError


class TestWorkflowAutomation(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_and_poll_until_success(self) -> None:
        poll_count = 0
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal poll_count
            path = request.url.path
            if request.method == "POST" and path.endswith("/dispatches"):
                return httpx.Response(204)
            if request.method == "GET" and path.endswith("/runs"):
                return httpx.Response(
                    200,
                    json={
                        "workflow_runs": [
                            {
                                "id": 888,
                                "created_at": now_iso,
                                "status": "queued",
                                "html_url": "https://github.com/NumberSir/DoL-I18n-Build/actions/runs/888",
                            }
                        ]
                    },
                )
            if request.method == "GET" and path.endswith("/runs/888"):
                poll_count += 1
                if poll_count == 1:
                    return httpx.Response(200, json={"id": 888, "status": "in_progress", "conclusion": None})
                return httpx.Response(
                    200,
                    json={
                        "id": 888,
                        "status": "completed",
                        "conclusion": "success",
                        "html_url": "https://github.com/NumberSir/DoL-I18n-Build/actions/runs/888",
                    },
                )
            return httpx.Response(404)

        settings = Settings(
            github_token="ghp_test",
            workflow_poll_interval=0.01,
            workflow_timeout=5.0,
        )
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url="https://api.github.com", transport=transport) as http_client:
            async with GitHubWorkflowAutomation(settings, client=http_client) as wf:
                res = await wf.trigger_i18n_build(wait=True)
                self.assertEqual(res.run_id, 888)
                self.assertEqual(res.conclusion, "success")
                self.assertGreaterEqual(poll_count, 2)

    async def test_dispatch_403_raises_helpful_error(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"message": "Resource not accessible"})

        settings = Settings(github_token="ghp_test")
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url="https://api.github.com", transport=transport) as http_client:
            async with GitHubWorkflowAutomation(settings, client=http_client) as wf:
                with self.assertRaises(WorkflowDispatchError) as ctx:
                    await wf.trigger_modloader_build(wait=True)
                self.assertIn("403", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
