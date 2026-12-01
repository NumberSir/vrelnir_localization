from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.config import Settings, SourceType


class TestConfig(unittest.TestCase):
    def test_settings_from_env_file_and_derived_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release_dir = root / "release_repo"
            release_dir.mkdir()
            env_file = root / ".env.test"
            env_file.write_text(
                "\n".join(
                    [
                        "SOURCE_TYPE=dev",
                        "CHINESE_VERSION=2.1.0a",
                        "PARATRANZ_TOKEN=pt_test_token",
                        "GITHUB_ACCESS_TOKEN=gh_test_token",
                        f"RELEASE_REPO_DIR={release_dir}",
                        "PARATRANZ_PROJECT_ID=9999",
                        "HTTP_VERIFY_SSL=true",
                    ]
                ),
                encoding="utf-8",
            )

            settings = Settings(
                root_dir=root,
                source_type=SourceType.DEV,
                chinese_version="2.1.0a",
                paratranz_token="pt_test_token",
                github_token="gh_test_token",
                release_repo_dir=release_dir,
                paratranz_project_id=9999,
                verify_ssl=True,
            )
            self.assertEqual(settings.source_type, SourceType.DEV)
            self.assertEqual(settings.source_branch, "dev")
            self.assertEqual(settings.game_dir_name, "degrees-of-lewdity-dev")
            self.assertEqual(settings.game_texts_dir, root / "degrees-of-lewdity-dev" / "game")
            self.assertEqual(settings.release_repo_dir, release_dir)
            self.assertEqual(settings.raw_dict_version_dir("0.5.13.5"), root / "data" / "raw_dicts" / "dev" / "0.5.13.5")
            self.assertEqual(settings.paratranz_headers["Authorization"], "Bearer pt_test_token")
            self.assertEqual(settings.github_headers["Authorization"], "Bearer gh_test_token")

            # 已自带 Bearer 前缀时不重复拼接
            settings_bearer = Settings(root_dir=root, paratranz_token="Bearer already_prefixed")
            self.assertEqual(settings_bearer.paratranz_headers["Authorization"], "Bearer already_prefixed")
            # Token 为空时不返回空 Authorization 头
            settings_empty = Settings(root_dir=root, paratranz_token="")
            self.assertEqual(settings_empty.paratranz_headers, {})


if __name__ == "__main__":
    unittest.main()
