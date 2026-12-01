from __future__ import annotations

import unittest

from src.cli import build_parser, main


class TestCLI(unittest.TestCase):
    def test_parser_supports_all_six_stages_and_pipelines(self) -> None:
        parser = build_parser()
        cases = [
            ["sync-source", "--reclone"],
            ["extract", "--incremental"],
            ["sync-paratranz", "--dry-run", "--delete-removed"],
            ["upload-paratranz", "--skip-download", "--dry-run"],
            ["merge-dicts", "--skip-export"],
            ["export-i18n", "--skip-export"],
            ["build-release", "--skip-apk", "--pre"],
            ["publish-release", "--dry-run", "--commit-repo"],
            ["pipeline-extract", "--incremental", "--delete-removed", "--dry-run"],
            ["pipeline-release", "--skip-apk", "--dry-run"],
            ["update-credits"],
            ["update-download-html"],
            ["changelog", "export"],
            ["changelog", "prepend-readme", "--game-version", "0.5.13.5", "--chs-version", "1.0.2a"],
            ["doctor"],
        ]
        for argv in cases:
            args = parser.parse_args(argv)
            self.assertEqual(args.command, argv[0])

    def test_doctor_command_runs_cleanly(self) -> None:
        code = main(["doctor"])
        self.assertIn(code, (0, 1))


if __name__ == "__main__":
    unittest.main()
