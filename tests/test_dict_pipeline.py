from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

import orjson

from src.config import Settings
from src.dict_pipeline import DictPipeline
from src.validators import (
    has_fullwidth_code_punctuation,
    has_mismatched_link_event,
    has_unbalanced_angle_brackets,
    has_unbalanced_square_brackets,
    validate_translation_entry,
)


class TestDictPipelineAndValidators(unittest.TestCase):
    def test_validators(self) -> None:
        self.assertTrue(has_unbalanced_angle_brackets("<<if $a>文本<</if>>", "<<if $a>>Text<</if>>"))
        self.assertFalse(has_unbalanced_angle_brackets("<<if $a>>文本<</if>>", "<<if $a>>Text<</if>>"))
        self.assertTrue(has_unbalanced_square_brackets("<<link [[继续|Next]>>", "<<link [[Go|Next]]>>"))
        self.assertTrue(has_mismatched_link_event("<<link [[继续|下一步]]>>", "<<link [[Go|Next]]>>"))
        self.assertFalse(has_mismatched_link_event("<<link [[继续|Next]]>>", "<<link [[Go|Next]]>>"))
        self.assertTrue(has_fullwidth_code_punctuation('name: "你好"，', 'name: "Hello",'))

        issues = validate_translation_entry(
            "<<link [[Go|Next]]>>",
            "<<link [[继续|误翻]]>>",
            filepath="demo.twee",
            project_id=4780,
        )
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].kind, "link_event")

    def test_extract_merge_and_i18n_json_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root)
            game_dir = settings.game_dir
            (game_dir / "game" / "town").mkdir(parents=True)
            (game_dir / "game" / "03-JavaScript").mkdir(parents=True)
            (game_dir / "version").write_text("0.5.13.5", encoding="utf-8")

            (game_dir / "game" / "town" / "park.twee").write_text(
                ":: Park\n"
                "You enter the park.\n"
                "<<link [[Leave|Street]]>><</link>>\n",
                encoding="utf-8",
            )
            (game_dir / "game" / "03-JavaScript" / "ui_demo.js").write_text(
                'button.textContent = "Confirm";\n',
                encoding="utf-8",
            )

            pipeline = DictPipeline(settings)
            ext = pipeline.extract_dicts()
            self.assertEqual(ext.version, "0.5.13.5")
            self.assertEqual(ext.files_written, 2)
            self.assertEqual(ext.total_entries, 3)

            # 模拟 Paratranz 导出的旧译文（包含 1 条已失效词条 + 1 个已移除文件）
            utf8_dir = settings.paratranz_export_dir() / "utf8"
            (utf8_dir / "town").mkdir(parents=True)
            (utf8_dir / "03-JavaScript").mkdir(parents=True)

            with (utf8_dir / "town" / "park.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                w = csv.writer(fp)
                w.writerow(["2_5_13_0|", "You enter the park.", "你走进了公园。"])
                w.writerow(["3_5_13_0|", "<<link [[Leave|Street]]>><</link>>", "<<link [[离开|Street]]>><</link>>"])
                w.writerow(["9_5_13_0|", "Removed old line.", "已删除的旧文本。"])

            with (utf8_dir / "03-JavaScript" / "ui_demo.js.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                w = csv.writer(fp)
                w.writerow(["1_5_13_0|", 'button.textContent = "Confirm";', 'button.textContent = "确认";'])

            with (utf8_dir / "town" / "deleted_scene.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_0|", "Bye", "再见"])

            merge = pipeline.merge_paratranz_dicts(old_version="0.5.13.0", validate=True)
            self.assertEqual(merge.files_merged, 2)
            self.assertEqual(merge.files_updated, 1)  # town/park.csv 有失效词条移除 -> 内容有变化
            self.assertEqual(merge.files_unchanged, 1)  # 03-JavaScript/ui_demo.js.csv 键值与译文均未变
            self.assertEqual(merge.files_created, 0)
            self.assertEqual(merge.files_removed, 1)
            self.assertEqual(merge.obsolete_entries, 1)
            self.assertEqual(merge.i18n_output_text_count, 1)
            self.assertEqual(merge.i18n_story_script_count, 2)
            self.assertEqual(merge.validation_issues, [])

            # 连续执行第二次 merge 必须完全幂等：绝不能因为 new_csv 已含第 3 列译文而误把有效词条判为失效词条
            merge_second = pipeline.merge_paratranz_dicts(old_version="0.5.13.0", validate=True)
            self.assertEqual(merge_second.obsolete_entries, 1)
            self.assertEqual(merge_second.files_updated, 1)
            self.assertEqual(merge_second.files_unchanged, 1)
            self.assertEqual(merge_second.files_removed, 1)
            self.assertEqual(merge_second.i18n_output_text_count, 1)
            self.assertEqual(merge_second.i18n_story_script_count, 2)

            # 校验 merge_manifest.json 准确记录了增删改与归档清单
            manifest = pipeline.load_merge_manifest("0.5.13.5")
            assert manifest is not None
            self.assertEqual(manifest.updated_files, ["town/park.csv"])
            self.assertEqual(manifest.unchanged_files, ["03-JavaScript/ui_demo.js.csv"])
            self.assertEqual(manifest.obsolete_files, ["失效词条/0.5.13.0/town/park.csv"])
            self.assertEqual(manifest.removed_archive_files, ["移除文件/0.5.13.0/town/deleted_scene.csv"])
            self.assertEqual(manifest.removed_remote_paths, ["town/deleted_scene.csv"])

            # 验证生成的 i18n.json 格式完全符合 DoL-I18n-Mod 规范
            i18n = orjson.loads(settings.i18n_json_file.read_bytes())
            self.assertEqual(len(i18n["typeB"]["TypeBOutputText"]), 1)
            self.assertEqual(i18n["typeB"]["TypeBOutputText"][0]["fileName"], "ui_demo.js")
            self.assertTrue(i18n["typeB"]["TypeBOutputText"][0]["js"])
            self.assertEqual(len(i18n["typeB"]["TypeBInputStoryScript"]), 2)
            self.assertEqual(i18n["typeB"]["TypeBInputStoryScript"][0]["pN"], "Park")
            self.assertEqual(i18n["typeB"]["TypeBInputStoryScript"][0]["t"], "你走进了公园。")

            # 验证归档文件存在
            raw_csv_root = settings.raw_dict_version_dir("0.5.13.5") / "csv" / "game"
            self.assertTrue((raw_csv_root / "失效词条" / "0.5.13.0" / "town" / "park.csv").exists())
            self.assertTrue((raw_csv_root / "移除文件" / "0.5.13.0" / "town" / "deleted_scene.csv").exists())

    def test_existing_source_with_zero_extracted_lines_is_not_marked_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root)
            game_dir = settings.game_dir
            (game_dir / "game" / "03-JavaScript").mkdir(parents=True)
            (game_dir / "version").write_text("0.5.13.8", encoding="utf-8")

            # 源码文件仍然存在，但内容全部被注释（无可提取行）
            (game_dir / "game" / "03-JavaScript" / "commented.js").write_text(
                '/* const wordList = ["mama"]; */\n', encoding="utf-8"
            )
            (game_dir / "game" / "03-JavaScript" / "constants.js").write_text(
                "// comment only\n", encoding="utf-8"
            )

            pipeline = DictPipeline(settings)
            pipeline.extract_dicts()

            utf8_js = settings.paratranz_export_dir() / "utf8" / "03-JavaScript"
            utf8_js.mkdir(parents=True)
            # 1) commented.js 旧词典有真实译文 -> 应归入 失效词条，绝不是 移除文件
            with (utf8_js / "commented.js.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_5|", 'const wordList = ["mama"];', 'const wordList = ["妈妈"];'])
            # 2) constants.js 旧词典只有未翻译注释(原文==译文) -> 既不进 移除文件 也不进 失效词条
            with (utf8_js / "constants.js.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_5|", "// comment only", "// comment only"])
            # 3) gone.js 源码文件已不存在 -> 真正归入 移除文件
            with (utf8_js / "gone.js.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_5|", 'return "Bye";', 'return "再见";'])

            merge = pipeline.merge_paratranz_dicts(old_version="0.5.13.5", build_i18n=False)
            assert merge.manifest is not None
            self.assertEqual(merge.files_removed, 1)
            self.assertEqual(merge.manifest.removed_remote_paths, ["03-JavaScript/gone.js.csv"])
            self.assertEqual(merge.manifest.obsolete_files, ["失效词条/0.5.13.5/03-JavaScript/commented.js.csv"])
            self.assertIn("03-JavaScript/constants.js.csv", merge.manifest.unchanged_files)

    def test_incremental_merge_never_misclassifies_untouched_files_as_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(root_dir=root)
            game_dir = settings.game_dir
            (game_dir / "game" / "town").mkdir(parents=True)
            (game_dir / "version").write_text("0.5.13.6", encoding="utf-8")
            (game_dir / "game" / "town" / "changed.twee").write_text(
                ":: Changed\nNew line.\n",
                encoding="utf-8",
            )

            pipeline = DictPipeline(settings)
            pipeline.extract_dicts(only_files=[Path("game/town/changed.twee")])

            utf8_dir = settings.paratranz_export_dir() / "utf8" / "town"
            utf8_dir.mkdir(parents=True)
            with (utf8_dir / "changed.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_5|", "Old line.", "旧文本。"])
            with (utf8_dir / "untouched.csv").open("w", encoding="utf-8-sig", newline="") as fp:
                csv.writer(fp).writerow(["1_5_13_5|", "Still exists.", "仍在游戏中。"])

            merge = pipeline.merge_paratranz_dicts(
                old_version="0.5.13.5",
                build_i18n=False,
                incremental_changed_csvs={"town/changed.csv"},
                incremental_removed_csvs=set(),
            )
            assert merge.manifest is not None
            self.assertEqual(merge.files_removed, 0)
            self.assertEqual(merge.manifest.updated_files, ["town/changed.csv"])
            self.assertEqual(merge.manifest.unchanged_files, ["town/untouched.csv"])
            self.assertEqual(merge.manifest.removed_remote_paths, [])


if __name__ == "__main__":
    unittest.main()
