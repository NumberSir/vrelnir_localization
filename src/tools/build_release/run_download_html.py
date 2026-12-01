"""下载页 ``download.html`` 独立生成兼容入口（实际逻辑已迁移至 :mod:`src.release.download_page`）。

推荐使用统一 CLI::

    uv run main.py update-download-html
"""

from __future__ import annotations

from src.config import Settings
from src.release.download_page import generate_download_html


def main() -> None:
    generate_download_html(Settings.from_env())


if __name__ == "__main__":
    main()
