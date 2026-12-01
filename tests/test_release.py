from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import httpx
import orjson

from src.config import Settings
from src.release import (
    CreditsGenerator,
    ReleasePackager,
    ReleasePublisher,
    apply_paratranz_to_dol_changelog,
    export_dol_changelog_to_paratranz,
    generate_download_html,
    parse_latest_readme_changelog,
    prepend_readme_changelog,
    render_discord_release_note,
    render_github_release_note,
    render_html_changelog,
)


SAMPLE_README = """# Release Repo

## 更新日志

<!-- region Changelog -->
<details>
<summary>点击展开</summary>

> 2026.10.02
> - 发布 `dol-0.5.12.13-chs-1.0.1a` 版
>   - 修复了饮料贴图问题 [@issue/569][issue/569]
>   - 修复了学校问题 [@issue-dc/162][issue-dc/162]
> 
> 
> 2026.08.15
> - 发布 `dol-0.5.11.9-chs-1.0.0a` 版

</details>

[issue/569]: https://github.com/Eltirosto/Degrees-of-Lewdity-Chinese-Localization/issues/569
[issue-dc/162]: https://discord.com/channels/1103864219620884560/1521268721375510548
<!-- endregion -->
"""


class TestReleaseSync(unittest.TestCase):
    def test_changelog_parsing_rendering_and_prepend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(SAMPLE_README, encoding="utf-8")

            entry = parse_latest_readme_changelog(readme)
            self.assertEqual(entry.date, "2026.10.02")
            self.assertEqual(len(entry.lines), 3)
            self.assertIn("issue/569", entry.link_defs)
            self.assertIn("issue-dc/162", entry.link_defs)

            gh_note = render_github_release_note(entry)
            self.assertIn("[issue/569]: https://github.com/", gh_note)
            self.assertIn("[CREDITS.md](CREDITS.md)", gh_note)

            dc_note = render_discord_release_note(entry)
            self.assertIn("https://discord.com/channels/1103864219620884560/1521268721375510548", dc_note)
            self.assertIn("(https://github.com/Eltirosto/Degrees-of-Lewdity-Chinese-Localization/issues/569)", dc_note)

            html_frag = render_html_changelog(entry, "Eltirosto/Degrees-of-Lewdity-Chinese-Localization")
            self.assertIn('href="https://github.com/Eltirosto/Degrees-of-Lewdity-Chinese-Localization/issues/569"', html_frag)
            self.assertIn('href="https://discord.com/channels/1103864219620884560/1521268721375510548"', html_frag)

            # 测试自动插入新版本日志
            prepend_readme_changelog(
                readme,
                game_version="0.5.13.5",
                chs_version="1.0.2a",
                items=["新增万圣节内容翻译"],
                date_str="2026.11.20",
            )
            latest = parse_latest_readme_changelog(readme)
            self.assertEqual(latest.date, "2026.11.20")
            self.assertIn("新增万圣节内容翻译", latest.lines)

    def test_dol_changelog_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root)
            settings.game_dir.mkdir(parents=True)
            (settings.game_dir / "DoL Changelog.txt").write_text(
                "0.5.13.0, Update:\nAdded pumpkins.\n0.5.12.0:\nOld change.\n",
                encoding="utf-8",
            )
            exported = export_dol_changelog_to_paratranz(settings)
            items = orjson.loads(exported.read_bytes())
            self.assertEqual(len(items), 2)
            self.assertEqual(items[1]["original"], "Added pumpkins.")

            # 模拟 Paratranz 返回译文
            pt_file = settings.paratranz_export_dir() / "raw" / "更新日志" / "0.5.13.0.json.json"
            pt_file.parent.mkdir(parents=True, exist_ok=True)
            pt_file.write_bytes(
                orjson.dumps(
                    [{"original": "Added pumpkins.", "translation": "新增南瓜。"}]
                )
            )
            txt = apply_paratranz_to_dol_changelog(settings)
            assert txt is not None
            self.assertIn("新增南瓜。", txt.read_text(encoding="utf-8"))

    def test_packager_download_html_and_publisher_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release_repo = root / "release_repo"
            release_repo.mkdir()
            (release_repo / "README.md").write_text(SAMPLE_README, encoding="utf-8")
            (release_repo / "CREDITS.md").write_text("# Credits\n", encoding="utf-8")
            subprocess.run(["git", "init"], cwd=str(release_repo), check=True, capture_output=True)

            settings = Settings(root_dir=root, release_repo_dir=release_repo)
            settings.game_dir.mkdir(parents=True)
            (settings.game_dir / "version").write_text("0.5.13.5", encoding="utf-8")
            (settings.game_dir / "LICENSE").write_text("MIT", encoding="utf-8")
            settings.build_temp_dir.mkdir(parents=True)
            settings.build_assets_dir.mkdir(parents=True)

            # 准备模拟下载产物
            with ZipFile(settings.build_temp_dir / "DoL-ModLoader-2.16.0-abc.zip", "w") as zfp:
                zfp.writestr("Degrees of Lewdity 0.5.13.5 mod.html", "<html>normal</html>")
                zfp.writestr("Degrees of Lewdity 0.5.13.5 polyfill.html", "<html>polyfill</html>")
            (settings.build_temp_dir / "GameOriginalImagePack.mod.zip").write_bytes(b"imgzip")
            (settings.build_temp_dir / "ModI18N-1.0.2a.mod.zip").write_bytes(b"i18nzip")

            packager = ReleasePackager(settings)
            packager.decompress_modloader_htmls()
            versions = packager.resolve_versions()
            self.assertEqual(versions.release_tag, "v0.5.13.5-chs-1.0.2a")
            packager.stage_mod_zips(versions)
            packager.build_zip_package(
                settings.build_temp_dir / "Degrees of Lewdity 0.5.13.5 mod.html",
                versions,
                polyfill=False,
            )
            packager.build_zip_package(
                settings.build_temp_dir / "Degrees of Lewdity 0.5.13.5 polyfill.html",
                versions,
                polyfill=True,
            )
            packager.apply_prerelease_suffix()
            # 二次调用幂等，不产生 -pre-pre
            packager.apply_prerelease_suffix()
            asset_names = sorted(p.name for p in settings.build_assets_dir.iterdir())
            self.assertIn("ModI18N-1.0.2a-pre.mod.zip", asset_names)
            self.assertIn("GameOriginalImagePack-0.5.13.5-pre.mod.zip", asset_names)
            self.assertIn("DoL-ModLoader-0.5.13.5-v2.16.0-pre.zip", asset_names)
            self.assertIn("DoL-ModLoader-0.5.13.5-v2.16.0-polyfill-pre.zip", asset_names)

            # 测试下载页 HTML 生成（使用真实项目模板）
            real_template = Path(__file__).resolve().parent.parent / "data" / "templates" / "download.html"
            out_html = generate_download_html(settings, template_path=real_template)
            rendered = out_html.read_text(encoding="utf-8")
            self.assertIn("ModI18N-1.0.2a-pre.mod.zip", rendered)
            self.assertIn("https://ghfast.top/https://github.com/", rendered)
            self.assertIn("2026.10.02", rendered)

            # 测试发布器 dry-run 与 discord.md 生成
            publisher = ReleasePublisher(settings)
            pub_res = publisher.create_github_release(tag=versions.release_tag, dry_run=True)
            self.assertTrue(pub_res.dry_run)
            self.assertEqual(len(pub_res.uploaded_assets), 4)
            self.assertTrue((settings.build_dir / "discord.md").exists())


class TestReleaseAsync(unittest.IsolatedAsyncioTestCase):
    async def test_credits_generator_with_pagination(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "paratranz.cn" in url:
                return httpx.Response(
                    200,
                    json=[
                        {"totalPoints": 10, "user": {"username": "alice", "nickname": "爱丽丝"}},
                        {"totalPoints": 0, "user": {"username": "zero", "nickname": "无贡献"}},
                    ],
                )
            if "miraheze.org" in url:
                return httpx.Response(200, text="<html><body><bdi>WikiEditor</bdi></body></html>")
            if "api.github.com" in url:
                page = request.url.params.get("page")
                if page == "1":
                    return httpx.Response(200, json=[{"user": {"login": "reporter1"}}])
                return httpx.Response(200, json=[])
            return httpx.Response(404)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release_repo = root / "release_repo"
            release_repo.mkdir()
            settings = Settings(
                root_dir=root,
                release_repo_dir=release_repo,
                paratranz_token="pt_tok",
                github_token="gh_tok",
            )
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as http_client:
                gen = CreditsGenerator(settings, client=http_client)
                written = await gen.generate(write_to_release_repo=True)
                self.assertEqual(len(written), 2)
                content = (release_repo / "CREDITS.md").read_text(encoding="utf-8")
                self.assertIn("alice(爱丽丝)", content)
                self.assertNotIn("zero", content)
                self.assertIn("WikiEditor", content)
                self.assertIn("reporter1", content)


if __name__ == "__main__":
    unittest.main()
