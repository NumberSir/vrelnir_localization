from __future__ import annotations

import datetime
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import httpx

from src.config import Settings
from src.dict_pipeline import MergeManifest
from src.paratranz import ParatranzClient


class TestParatranzClient(unittest.IsolatedAsyncioTestCase):
    async def test_sync_merged_manifest_updates_archives_skips_unchanged_and_deletes_removed(self) -> None:
        requests_seen: list[tuple[str, str]] = []
        next_id = 200
        artifact_get_calls = 0
        locked_attempts = 0
        put_payloads: list[dict] = []

        # 构造一个有效的内存 ZIP 作为模拟导出制品
        zip_buf = io.BytesIO()
        with ZipFile(zip_buf, "w") as zfp:
            zfp.writestr("utf8/town/park.csv", "1_5_13_5|,Hello,你好\n")
        zip_bytes = zip_buf.getvalue()

        md5_same_content = "1_5_13_4|,SameByHash,同哈希\n"
        md5_same_digest = hashlib.md5(md5_same_content.encode("utf-8")).hexdigest()

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal next_id, artifact_get_calls, locked_attempts
            # 验证所有请求都带标准 Bearer 认证头
            assert request.headers.get("Authorization") == "Bearer secret_tok"
            requests_seen.append((request.method, request.url.path))
            path = request.url.path
            if request.method == "GET" and path == "/api/projects/4780":
                return httpx.Response(200, json={"id": 4780, "extra": {"version": "0.5.13.4"}})
            if request.method == "PUT" and path == "/api/projects/4780":
                body = request.read().decode("utf-8")
                import json

                data = json.loads(body)
                put_payloads.append(data)
                return httpx.Response(200, json=data)
            if request.method == "GET" and path == "/api/projects/4780/files":
                return httpx.Response(
                    200,
                    json=[
                        {"id": 101, "name": "town/existing.csv", "hash": "old_hash"},
                        {"id": 102, "name": "town/unchanged.csv", "hash": "same_hash"},
                        {"id": 103, "name": "town/deleted.csv", "hash": "del_hash"},
                        {"id": 104, "name": "town/hash_same.csv", "hash": md5_same_digest},
                    ],
                )
            if request.method == "POST" and path == "/api/projects/4780/files/101":
                locked_attempts += 1
                # 首次模拟 423 Locked，验证自动退避重试
                if locked_attempts == 1:
                    return httpx.Response(423, json={"message": "File is locked", "code": "LOCKED"})
                return httpx.Response(200, json={"file": {"id": 101}, "status": "updated"})
            if request.method == "POST" and path == "/api/projects/4780/files":
                # 空文件模拟 OpenAPI 204 No Content
                if b"empty_file.csv" in request.content:
                    return httpx.Response(204)
                next_id += 1
                return httpx.Response(200, json={"file": {"id": next_id}})
            if request.method == "POST" and path.endswith("/translation"):
                return httpx.Response(200, json={"status": "translated"})
            if request.method == "DELETE" and path == "/api/projects/4780/files/103":
                return httpx.Response(200)
            if request.method == "POST" and path == "/api/projects/4780/artifacts":
                now_ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                return httpx.Response(200, json={"id": 999, "createdAt": now_ts, "status": 0})
            if request.method == "GET" and path == "/api/projects/4780/jobs/999":
                return httpx.Response(200, json={"id": 999, "status": 0 if artifact_get_calls <= 2 else 1})
            if request.method == "GET" and path == "/api/projects/4780/artifacts/latest":
                artifact_get_calls += 1
                # 第 1 次（触发前）和第 2 次（首次轮询）返回旧时间，第 3 次返回晚于触发时间的新压缩包
                if artifact_get_calls <= 2:
                    old_ts = (
                        datetime.datetime.now(datetime.timezone.utc)
                        - datetime.timedelta(minutes=5)
                    ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                    return httpx.Response(200, json={"id": 1, "createdAt": old_ts})
                new_ts = (
                    datetime.datetime.now(datetime.timezone.utc)
                    + datetime.timedelta(seconds=5)
                ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                return httpx.Response(200, json={"id": 2, "createdAt": new_ts})
            if request.method == "GET" and path == "/api/projects/4780/artifacts/download":
                return httpx.Response(200, content=zip_bytes)
            return httpx.Response(404, json={"error": path})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root, paratranz_token="secret_tok")
            csv_root = root / "csv_game"
            (csv_root / "town").mkdir(parents=True)
            (csv_root / "失效词条" / "0.5.13.4" / "town").mkdir(parents=True)
            (csv_root / "移除文件" / "0.5.13.4" / "town").mkdir(parents=True)

            (csv_root / "town" / "existing.csv").write_text("1_5_13_4|,Old,旧\n2_5_13_5|,Added\n", encoding="utf-8")
            (csv_root / "town" / "unchanged.csv").write_text("1_5_13_4|,Same,不变\n", encoding="utf-8")
            (csv_root / "town" / "hash_same.csv").write_text(md5_same_content, encoding="utf-8")
            (csv_root / "town" / "brand_new.csv").write_text("1_5_13_5|,New\n", encoding="utf-8")
            (csv_root / "town" / "empty_file.csv").write_text("", encoding="utf-8")
            (csv_root / "失效词条" / "0.5.13.4" / "town" / "existing.csv").write_text(
                "9_5_13_4|,Gone,失效译文\n", encoding="utf-8"
            )
            (csv_root / "移除文件" / "0.5.13.4" / "town" / "deleted.csv").write_text(
                "1_5_13_4|,Removed,移除译文\n", encoding="utf-8"
            )

            manifest = MergeManifest(
                version="0.5.13.5",
                old_version="0.5.13.4",
                created_files=["town/brand_new.csv", "town/empty_file.csv"],
                updated_files=["town/existing.csv", "town/hash_same.csv"],
                unchanged_files=["town/unchanged.csv"],
                obsolete_files=["失效词条/0.5.13.4/town/existing.csv"],
                removed_archive_files=["移除文件/0.5.13.4/town/deleted.csv"],
                removed_remote_paths=["town/deleted.csv"],
            )

            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(
                base_url="https://paratranz.cn/api",
                headers=settings.paratranz_headers,
                transport=transport,
            ) as http_client:
                async with ParatranzClient(settings, client=http_client) as pt:
                    ver = await pt.get_current_version()
                    self.assertEqual(ver, "0.5.13.4")

                    await pt.update_project_version("0.5.13.5")
                    self.assertEqual(put_payloads[0]["extra"]["version"], "0.5.13.5")

                    stats = await pt.sync_merged_manifest(
                        csv_root,
                        manifest,
                        include_archives=True,
                        delete_removed=True,
                    )
                    self.assertEqual(stats.created, 1)
                    self.assertEqual(stats.updated, 1)
                    self.assertEqual(stats.archived, 2)
                    self.assertEqual(stats.deleted, 1)
                    # 1 unchanged + 1 MD5 fast-skip + 1 empty(204) = 3
                    self.assertEqual(stats.skipped, 3)
                    self.assertEqual(stats.failed, [])

                    out_dir = await pt.download_and_extract(
                        trigger=True,
                        poll_interval=0.01,
                        export_timeout=5.0,
                    )
                    self.assertTrue((out_dir / "utf8" / "town" / "park.csv").exists())

        self.assertEqual(locked_attempts, 2)
        self.assertGreaterEqual(artifact_get_calls, 3)
        self.assertIn(("POST", "/api/projects/4780/files/101"), requests_seen)
        self.assertNotIn(("POST", "/api/projects/4780/files/102"), requests_seen)
        self.assertNotIn(("POST", "/api/projects/4780/files/104"), requests_seen)
        self.assertIn(("DELETE", "/api/projects/4780/files/103"), requests_seen)
        self.assertTrue(any(p.endswith("/translation") for _, p in requests_seen))


if __name__ == "__main__":
    unittest.main()
