from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.config import Settings
from src.tools.process_variables.main import VariablesProcess


class TestProcessVariables(unittest.TestCase):
    def test_no_stale_cache_single_macro_and_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_dir = root / "degrees-of-lewdity-master" / "game" / "town"
            game_dir.mkdir(parents=True)
            twee_file = game_dir / "single.twee"

            # 仅包含 1 条 <<set>> 宏（旧版 len < 2 会静默丢弃）
            twee_file.write_text(':: Single\n<<set $msg to "First">>\n', encoding="utf-8")

            settings = Settings(root_dir=root)
            out_dir = root / "setto"
            vp = VariablesProcess(settings=settings)
            first = vp.fetch_all_set_content(force_refresh=True, out_dir=out_dir)
            self.assertEqual(len(first), 1)
            self.assertEqual(first[0]["path"], "town/single.twee")
            self.assertEqual(first[0]["lines"], ['<<set $msg to "First">>'])

            # 修改源码后再次调用，必须实时刷新，不能返回旧全局缓存或旧 JSON
            twee_file.write_text(':: Single\n<<set $msg to "Second">>\n', encoding="utf-8")
            vp2 = VariablesProcess(settings=settings)
            second = vp2.fetch_all_set_content(force_refresh=True, out_dir=out_dir)
            self.assertEqual(second[0]["lines"], ['<<set $msg to "Second">>'])

            # 测试变量扫描
            vars_dir = root / "vars"
            categorized, all_vars = vp2.fetch_all_variables(out_dir=vars_dir)
            self.assertEqual(categorized[0]["path"], "town/single.twee")
            self.assertIn("$msg", all_vars)


if __name__ == "__main__":
    unittest.main()
