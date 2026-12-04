# -*- coding: utf-8 -*-
"""当日市场快讯缓存路径。

运行时（Web / Docker 镜像）与采集脚本共用同一份路径定义，避免
``src/services`` 反向依赖 ``scripts/``；Docker 镜像只复制 ``src/``，不复制
``scripts/``。
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "market_news"


def cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"news_{as_of.replace('-', '')}.json"
