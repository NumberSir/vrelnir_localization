"""单文件文本提取调试工具。

用法示例::

    uv run test.py degrees-of-lewdity-master/game/overworld-town/loc-street/elk.twee
"""

from __future__ import annotations

import sys
from pathlib import Path

from src.extractors import create_default_registry


def inspect_file(target: Path) -> None:
    if not target.exists():
        raise FileNotFoundError(f"目标文件不存在: {target}")

    registry = create_default_registry()
    extractor = registry.get(target)
    if extractor is None:
        raise ValueError(f"不支持的文件类型: {target.suffix} (支持: {registry.supported_suffixes})")

    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    entries = extractor.extract_entries(lines, target)

    print(f"文件: {target} | 提取行数: {len(entries)} / {len(lines)}")
    for entry in entries:
        passage_tag = f"[{entry.passage}] " if entry.passage else ""
        print(f"L{entry.line_number:04d} (pos={entry.pos}): {passage_tag}{entry.text}")


if __name__ == "__main__":
    default_sample = Path("degrees-of-lewdity-master/game/overworld-town/loc-street/elk.twee")
    sample_path = Path(sys.argv[1]) if len(sys.argv) > 1 else default_sample
    inspect_file(sample_path)
