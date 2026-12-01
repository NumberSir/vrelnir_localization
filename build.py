"""CI / 自动化无交互词典构建入口。

兼容 GitHub Actions 工作流直接调用 ``python -m build``：
依次执行 Git 源码同步、提取生肉词典、下载 Paratranz 译文、合并词典并生成 ``data/json/i18n.json``。
"""

from __future__ import annotations

import asyncio
import sys

from src.config import Settings
from src.log import logger
from src.pipeline import LocalizationPipeline


async def run_ci_build() -> int:
    settings = Settings.from_env()
    if not settings.paratranz_token:
        logger.error(
            "未配置 PARATRANZ_TOKEN，请在 .env 或 CI Secrets 中填写个人设置里的 API Token。"
        )
        return 1

    pipeline = LocalizationPipeline(settings)
    pipeline.stage1_sync_source(reclone=True)
    pipeline.stage2_extract(clean_output=True)
    await pipeline.stage4_download_and_merge(trigger_export=True, validate=True)
    return 0


def main() -> int:
    return asyncio.run(run_ci_build())


if __name__ == "__main__":
    sys.exit(main())
