"""Degrees of Lewdity 本地化自动化脚本统一入口。

推荐用法示例::

    # 诊断环境配置
    uv run main.py doctor

    # 阶段 1~3：Git 同步源码 -> 提取文本 -> (可选)上传 Paratranz
    uv run main.py pipeline-extract --incremental --dry-run

    # 阶段 4：下载 Paratranz 译文并生成 data/json/i18n.json
    uv run main.py merge-dicts

    # 阶段 5~6：自动触发工作流 -> 下载产物并打包 ZIP/APK -> 更新贡献者与下载页 -> 发布草稿 Release
    uv run main.py pipeline-release

查看全部子命令与选项::

    uv run main.py --help
"""

from __future__ import annotations

import sys

from src.cli import main as cli_main


def main() -> int:
    # 未传任何参数时，友好打印帮助信息而非直接执行破坏性删库动作
    argv = sys.argv[1:] or ["--help"]
    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
