from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from src.config import Settings, SourceType
from src.git_source import GitSourceError, GitSourceManager


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class TestGitSourceManager(unittest.TestCase):
    def test_clone_incremental_pull_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = root / "remote_dol"
            remote.mkdir()
            _git(remote, "init", "-b", "master")
            _git(remote, "config", "user.email", "tester@example.com")
            _git(remote, "config", "user.name", "Tester")

            (remote / "version").write_text("0.5.13.0\n", encoding="utf-8")
            (remote / "game" / "town").mkdir(parents=True)
            (remote / "game" / "town" / "a.twee").write_text(":: A\nHello\n", encoding="utf-8")
            (remote / "game" / "town" / "b.twee").write_text(":: B\nOld\n", encoding="utf-8")
            (remote / "game" / "town" / "c.js").write_text('return "Keep";\n', encoding="utf-8")
            _git(remote, "add", ".")
            _git(remote, "commit", "-m", "initial 0.5.13.0")

            workspace = root / "workspace"
            workspace.mkdir()
            settings = Settings(
                root_dir=workspace,
                source_type=SourceType.COMMON,
                source_repo_url=str(remote),
            )
            mgr = GitSourceManager(settings)

            # 首次克隆
            first = mgr.sync()
            self.assertTrue(first.updated)
            self.assertEqual(first.version, "0.5.13.0")
            self.assertTrue(first.diff.is_full_sync)
            self.assertIsNotNone(first.current_commit)
            self.assertEqual(mgr.read_recorded_commit(), first.current_commit)

            # 远端产生新增、修改、删除提交
            (remote / "version").write_text("0.5.13.1\n", encoding="utf-8")
            (remote / "game" / "town" / "a.twee").write_text(":: A\nHello updated\n", encoding="utf-8")
            (remote / "game" / "town" / "b.twee").unlink()
            (remote / "game" / "town" / "d.twee").write_text(":: D\nBrand new\n", encoding="utf-8")
            _git(remote, "add", "-A")
            _git(remote, "commit", "-m", "update to 0.5.13.1")

            second = mgr.sync()
            self.assertTrue(second.updated)
            self.assertEqual(second.version, "0.5.13.1")
            self.assertFalse(second.diff.is_full_sync)
            self.assertIn(Path("game/town/d.twee"), second.diff.added)
            self.assertIn(Path("game/town/a.twee"), second.diff.modified)
            self.assertIn(Path("game/town/b.twee"), second.diff.deleted)
            self.assertEqual(
                second.diff.changed_files,
                [Path("game/town/a.twee"), Path("game/town/d.twee")],
            )

            # 再次拉取无变更
            third = mgr.sync()
            self.assertFalse(third.updated)
            self.assertFalse(third.diff.has_changes)

    def test_local_repo_diff_and_commit_tracking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root, source_type=SourceType.COMMON)
            repo = settings.game_dir
            repo.mkdir(parents=True)
            _git(repo, "init", "-b", "master")
            _git(repo, "config", "user.email", "tester@example.com")
            _git(repo, "config", "user.name", "Tester")

            (repo / "version").write_text("0.5.13.0\n", encoding="utf-8")
            (repo / "game" / "town").mkdir(parents=True)
            (repo / "game" / "town" / "a.twee").write_text(":: A\nHello\n", encoding="utf-8")
            (repo / "game" / "town" / "b.twee").write_text(":: B\nOld\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "initial 0.5.13.0")

            mgr = GitSourceManager(settings)
            c1 = mgr.get_head_commit()
            assert c1 is not None
            mgr.save_recorded_commit(c1, mgr.get_version(), "initial")
            self.assertEqual(mgr.read_recorded_commit(), c1)
            self.assertEqual(mgr.get_version(), "0.5.13.0")

            # 新增、修改、删除提交
            (repo / "version").write_text("0.5.13.1\n", encoding="utf-8")
            (repo / "game" / "town" / "a.twee").write_text(":: A\nHello updated\n", encoding="utf-8")
            (repo / "game" / "town" / "b.twee").unlink()
            (repo / "game" / "town" / "d.twee").write_text(":: D\nBrand new\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "update to 0.5.13.1")

            c2 = mgr.get_head_commit()
            assert c2 is not None
            diff = mgr.get_diff(c1, c2)
            self.assertFalse(diff.is_full_sync)
            self.assertIn(Path("game/town/d.twee"), diff.added)
            self.assertIn(Path("game/town/a.twee"), diff.modified)
            self.assertIn(Path("game/town/b.twee"), diff.deleted)
            self.assertEqual(
                diff.changed_files,
                [Path("game/town/a.twee"), Path("game/town/d.twee")],
            )

    def test_non_git_directory_requires_reclone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root, source_type=SourceType.COMMON)
            settings.game_dir.mkdir(parents=True)
            (settings.game_dir / "version").write_text("0.5.13.5", encoding="utf-8")
            mgr = GitSourceManager(settings)
            with self.assertRaises(GitSourceError):
                mgr.sync(reclone=False)


if __name__ == "__main__":
    unittest.main()
