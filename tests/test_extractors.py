from __future__ import annotations

import unittest
from pathlib import Path

from src.extractors import (
    FileRule,
    JavaScriptExtractor,
    TweeExtractor,
    create_default_registry,
    is_translatable_set_or_run_line,
)
from src.parse_text import ParseTextJS, ParseTextTwee


class TestExtractors(unittest.TestCase):
    def test_twee_extractor_blocks_and_pos(self) -> None:
        content = (
            ":: Test Passage [widget]\n"
            "/* multi-line\n"
            "   comment should be skipped */\n"
            "<style>\n"
            ".foo { color: red; }\n"
            "</style>\n"
            "<<set $phase to 1>>\n"
            '<<set $greeting to "Hello world">>\n'
            "You walk down the street.\n"
            '<<link [[Continue|Next Passage]]>><<set $lock to 0>><</link>>\n'
            "<<script>>\n"
            '// js comment inside script\n'
            'const label = "Press me";\n'
            'output.textContent = "Click here";\n'
            "<</script>>\n"
            ":: Second Passage\n"
            "Another line here.\n"
        )
        lines = content.splitlines(keepends=True)
        extractor = create_default_registry().get(Path("game/overworld-town/demo.twee"))
        assert extractor is not None
        entries = extractor.extract_entries(lines, Path("game/overworld-town/demo.twee"))
        texts = [e.text for e in entries]

        self.assertIn("<<set $phase to 1>>", texts)
        self.assertIn('<<set $greeting to "Hello world">>', texts)
        self.assertIn("You walk down the street.", texts)
        self.assertIn("<<link [[Continue|Next Passage]]>><<set $lock to 0>><</link>>", texts)
        self.assertIn('output.textContent = "Click here";', texts)
        self.assertIn("Another line here.", texts)

        # 确认注释与 CSS 被过滤
        self.assertNotIn(".foo { color: red; }", texts)
        self.assertNotIn("// js comment inside script", texts)

        # 校验 passage 归属与精准偏移 pos
        second = [e for e in entries if e.text == "Another line here."][0]
        self.assertEqual(second.passage, "Second Passage")
        self.assertEqual(second.pos, 0)

    def test_twee_set_run_filter(self) -> None:
        # 默认全量模式（方案 2）：所有非注释 <<set>>/<<run>> 均保留，方便注入 _CN 汉化补丁
        self.assertTrue(is_translatable_set_or_run_line("<<set $phase to 1>>"))
        self.assertTrue(is_translatable_set_or_run_line("<<set $_options to []>>"))
        self.assertTrue(is_translatable_set_or_run_line("<<run $count++>>"))
        self.assertTrue(is_translatable_set_or_run_line('<<set $title to "Hero">>'))
        self.assertTrue(is_translatable_set_or_run_line("<<set $_item to $worn.upper.name>>"))
        # 注释中的 <<set>> 必须跳过
        self.assertFalse(is_translatable_set_or_run_line("/* <<set $phase to 1>> */"))
        self.assertFalse(is_translatable_set_or_run_line("<!-- <<set $phase to 1>> -->"))
        # 可选降噪模式（filter_pure_logic=True）仍按需过滤纯数值/布尔赋值
        self.assertFalse(is_translatable_set_or_run_line("<<set $phase to 1>>", filter_pure_logic=True))
        self.assertFalse(is_translatable_set_or_run_line("<<set $flag to true>>", filter_pure_logic=True))
        self.assertFalse(is_translatable_set_or_run_line("<<run $count++>>", filter_pure_logic=True))

    def test_javascript_extractor_comments_and_templates(self) -> None:
        content = (
            "/**\n"
            " * Bind element's textContent to this value.\n"
            " */\n"
            "function demo() {\n"
            '  // textContent = "ignored comment"\n'
            '  button.textContent = "Copy";\n'
            '  fragment.append(" ");\n'
            '  fragment.append("");\n'
            '  const msg = flag ? "Yes" : "No";\n'
            "  const html = `\n"
            "    <span>Multi-line template text</span>\n"
            "  `;\n"
            "}\n"
        )
        lines = content.splitlines(keepends=True)
        extractor = JavaScriptExtractor()
        entries = extractor.extract_entries(lines, Path("game/03-JavaScript/demo.js"))
        texts = [e.text for e in entries]

        self.assertIn('button.textContent = "Copy";', texts)
        self.assertIn('fragment.append(" ");', texts)
        self.assertIn('const msg = flag ? "Yes" : "No";', texts)
        self.assertIn("<span>Multi-line template text</span>", texts)

        # 注释与空 append 必须被过滤
        self.assertNotIn("* Bind element's textContent to this value.", texts)
        self.assertNotIn('// textContent = "ignored comment"', texts)
        self.assertNotIn('fragment.append("");', texts)

    def test_declarative_file_rule_modes(self) -> None:
        lines = ["alpha\n", "KEY: value\n", "beta\n"]
        only_rule = FileRule(pattern="custom/*.twee", mode="only", include_contains=("KEY:",), include_set_run_macros=False)
        ext = TweeExtractor(rules=[only_rule])
        mask = ext.extract_mask(lines, Path("game/custom/data.twee"))
        self.assertEqual(mask, [False, True, False])

        skip_rule = FileRule(pattern="custom/skip.twee", mode="skip")
        ext2 = TweeExtractor(rules=[skip_rule])
        self.assertEqual(ext2.extract_mask(lines, Path("game/custom/skip.twee")), [False, False, False])

    def test_backward_compatible_shims(self) -> None:
        tw_lines = [":: Start\n", "Hello player.\n", "<<set $x to 1>>\n", "/* <<set $y to 2>> */\n"]
        pt = ParseTextTwee(tw_lines, Path("game/overworld-town/x.twee"))
        self.assertEqual(pt.parse(), [False, True, True, False])

        js_lines = ['copyButton.textContent = "OK";\n', "const n = 42;\n"]
        pj = ParseTextJS(js_lines, Path("game/03-JavaScript/x.js"))
        self.assertEqual(pj.parse(), [True, False])

    def test_regressions_for_false_obsolete_entries(self) -> None:
        reg = create_default_registry()

        # 1. persistent-npcs.twee 应提取全部非注释 <<set>>（含描述赋值与逻辑赋值）
        p_npc = Path("game/base-system/persistent-npcs.twee")
        npc_lines = [
            ':: Persistent NPCs\n',
            '<<set _brdes to ["nipple","budding"]>>\n',
            '<<set $per_npc[$_i].breastdesc to _brdes[$per_npc[$_i].breastsize]+" breast">>\n',
            '<<set $per_npc[$_i].penisdesc to "none">>\n',
            '<<set $per_npc[$_i].penisdesc to either("massive cock","huge cock")>>\n',
        ]
        npc_texts = [e.text for e in reg.get(p_npc).extract_entries(npc_lines, p_npc)]
        self.assertIn('<<set _brdes to ["nipple","budding"]>>', npc_texts)
        self.assertIn('<<set $per_npc[$_i].breastdesc to _brdes[$per_npc[$_i].breastsize]+" breast">>', npc_texts)
        self.assertIn('<<set $per_npc[$_i].penisdesc to either("massive cock","huge cock")>>', npc_texts)
        self.assertIn('<<set $per_npc[$_i].penisdesc to "none">>', npc_texts)

        # 2. nicknames.twee 应提取 _names.push / _pre.push
        p_nick = Path("game/base-system/nicknames.twee")
        nick_lines = [':: Nicknames\n', '<<set _names.push("doll", "sunshine")>>\n']
        nick_texts = [e.text for e in reg.get(p_nick).extract_entries(nick_lines, p_nick)]
        self.assertIn('<<set _names.push("doll", "sunshine")>>', nick_texts)

        # 3. 跨行 <<set 首行含字符串且以 [ 结尾 + 跨行 <<run 以 `$neckuse = 0; }>>` 闭合 + <<destinationBeach "Next">>
        p_twee = Path("game/overworld-town/demo.twee")
        twee_lines = [
            ":: Demo\n",
            "<<set _cfg = { currentValue: $x, preText: 'You feel ', states : [\n",
            "    { requiredValue: 0, text: 'fine' }\n",
            "]}>>\n",
            "<<run if (_npc != undefined) {\n",
            "    $neckuse = 0; }>>\n",
            "<<He>> tuts.\n",
            '<<destinationBeach "Next">><<set $eventskip to 1>><</destinationBeach>>\n',
        ]
        twee_texts = [e.text for e in reg.get(p_twee).extract_entries(twee_lines, p_twee)]
        self.assertIn("<<set _cfg = { currentValue: $x, preText: 'You feel ', states : [", twee_texts)
        self.assertIn("<<He>> tuts.", twee_texts)
        self.assertIn('<<destinationBeach "Next">><<set $eventskip to 1>><</destinationBeach>>', twee_texts)

        # 4. JS 折行 outerHTML = + 模板字符串 </div>
        p_js = Path("game/03-JavaScript/sexToysInventory.js")
        js_lines = [
            'document.getElementById("stiCursedText").outerHTML =\n',
            '    `<div id="stiCursedText">You fail</div>`;\n',
            'return array.join(" and ");\n',
        ]
        js_texts = [e.text for e in reg.get(p_js).extract_entries(js_lines, p_js)]
        self.assertIn('`<div id="stiCursedText">You fail</div>`;', js_texts)
        self.assertIn('return array.join(" and ");', js_texts)


if __name__ == "__main__":
    unittest.main()
