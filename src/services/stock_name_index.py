# -*- coding: utf-8 -*-
"""代码 → 名称索引（只读缓存，供工作台各处显示「代码 + 名称」）。

数据来源优先级：
1. `data/cache/akshare_name_map.json`（`name -> code`，反转为 `code -> name`，5,500+ 条）；
2. 龙虎榜事件缓存里出现过的名称（补漏，少量）。

纯本地读，不联网；找不到名称返回空串，调用方决定显示什么。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NAME_MAP_PATH = PROJECT_ROOT / "data" / "cache" / "akshare_name_map.json"
LHB_DIR = PROJECT_ROOT / "data" / "cache" / "lhb"
_TTL_SECONDS = 600

_cache: Optional[Dict[str, str]] = None
_loaded_at: float = 0.0


def _load_akshare(reverse_map: Dict[str, str]) -> None:
    if not NAME_MAP_PATH.is_file():
        return
    try:
        payload = json.loads(NAME_MAP_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for name, code in (payload.get("map") or {}).items():
        code_str = str(code or "").strip()
        name_str = str(name or "").strip()
        if code_str and name_str:
            reverse_map.setdefault(code_str, name_str)


def _load_from_lhb(reverse_map: Dict[str, str], max_files: int = 5) -> None:
    """龙虎榜事件里带名称：补 akshare 没覆盖到的代码（如新股）。"""
    if not LHB_DIR.is_dir():
        return
    files = sorted(LHB_DIR.glob("events_*.json"))[-max_files:]
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for event in payload.get("events") or []:
            code = str(event.get("code") or "").strip()
            name = str(event.get("name") or "").strip()
            if code and name:
                reverse_map.setdefault(code, name)


def name_map(force: bool = False) -> Dict[str, str]:
    """返回 `code -> name`；进程内缓存 10 分钟。"""
    global _cache, _loaded_at
    if not force and _cache is not None and (time.time() - _loaded_at) < _TTL_SECONDS:
        return _cache
    mapping: Dict[str, str] = {}
    _load_akshare(mapping)
    _load_from_lhb(mapping)
    _cache = mapping
    _loaded_at = time.time()
    return mapping


def name_of(code: Any) -> str:
    return name_map().get(str(code or "").strip(), "")


def names_for(codes: Iterable[Any]) -> Dict[str, str]:
    mapping = name_map()
    return {str(code): mapping.get(str(code), "") for code in codes if code}


def attach_names(items: Iterable[Dict[str, Any]], key: str = "code") -> None:
    """就地给行补 `name`（已有非空 name 的保持不动）。"""
    rows = list(items)
    missing = {str(row.get(key)) for row in rows if row.get(key) and not row.get("name")}
    if not missing:
        return
    mapping = names_for(missing)
    for row in rows:
        code = str(row.get(key) or "")
        if code and not row.get("name"):
            row["name"] = mapping.get(code) or ""
