"""贡献者名单独立更新兼容入口（实际逻辑已迁移至 :mod:`src.release.credits`）。

推荐使用统一 CLI::

    uv run main.py update-credits
"""

from __future__ import annotations

import asyncio

from src.config import Settings
from src.release.credits import CreditsGenerator


async def main() -> None:
    await CreditsGenerator(Settings.from_env()).generate(write_to_release_repo=True)


if __name__ == "__main__":
    asyncio.run(main())
