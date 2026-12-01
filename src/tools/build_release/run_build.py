"""成品构建与发布兼容入口（实际逻辑已重构至 :mod:`src.pipeline` 与 :mod:`src.release`）。

推荐使用统一 CLI::

    uv run main.py pipeline-release
"""

from __future__ import annotations

import asyncio

from src.config import Settings
from src.pipeline import LocalizationPipeline


async def main() -> None:
    pipeline = LocalizationPipeline(Settings.from_env())
    _, versions = await pipeline.stage5_build_release(
        trigger_i18n=True,
        trigger_modloader=True,
        wait_workflows=True,
        download=True,
        build_apk=True,
        prerelease=False,
    )
    await pipeline.stage6_publish_release(
        tag=versions.release_tag,
        update_credits=True,
        update_download_html=True,
        draft=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
