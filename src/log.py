"""统一日志配置模块。

基于 loguru 提供带色彩与时间格式的控制台输出，支持动态调整日志级别。
"""

from __future__ import annotations

import sys
from loguru import logger as _logger


def setup_logger(level: str = "INFO") -> None:
    """配置全局日志输出格式与级别。

    Args:
        level: 日志级别，如 ``"DEBUG"``、``"INFO"``、``"WARNING"``、``"ERROR"``。
    """
    _logger.remove()
    _logger.add(
        sys.stdout,
        level=level.upper(),
        format="<g>{time:HH:mm:ss}</g> | [<lvl>{level}</lvl>] | {message}",
        colorize=True,
    )


setup_logger()
logger = _logger

__all__ = ["logger", "setup_logger"]
