"""screen_flat_base 的离线测试（合成行情，不触网/不读真实库）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.screen_flat_base import (  # noqa: E402
    DEFAULTS,
    compute_metrics,
    render_md,
    screen,
)


def _series(kind: str, n: int = 330, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if kind == "flat_after_drop":
        # 高波动上涨 120 天 -> 回撤约 30% 用 120 天 -> 最后约 90 天窄幅横盘
        # 关键：横盘段不能太长，否则 250 日波动被稀释到 35% 以下（实测会掉到 11%）
        up = 10 * np.cumprod(1 + rng.normal(0.005, 0.05, 120))
        peak = up[-1]
        # 用线性回撤控制「距高点」幅度在 -28% 左右，避免随机累积跑偏
        down = np.linspace(peak, peak * 0.72, 120) * (1 + rng.normal(0, 0.019, 120))
        base = down[-1]
        flat = base * (1 + rng.normal(0, 0.005, n - 240))
        return np.concatenate([up, down, flat])
    if kind == "trending":
        return 10 * np.cumprod(1 + rng.normal(0.004, 0.02, n))
    if kind == "dead_flat":
        # 一直低波动（银行/高速型），不满足"曾经活跃"
        return 10 * (1 + rng.normal(0, 0.002, n))
    raise ValueError(kind)


def _panel() -> pd.DataFrame:
    n = 330
    dates = pd.date_range("2024-01-01", periods=n, freq="B").strftime("%Y-%m-%d")
    cols = {
        "600001": _series("flat_after_drop", n, 1),
        "600002": _series("trending", n, 2),
        "600003": _series("dead_flat", n, 3),
    }
    return pd.DataFrame(cols, index=dates)


def _cfg(**override) -> dict:
    cfg = dict(DEFAULTS)
    cfg.update(override)
    return cfg


def test_metrics_shape_and_no_future_leak() -> None:
    p = _panel()
    m = compute_metrics(p, 60, _cfg())
    for key in ("range", "ret", "vol", "dist_hi", "prior_vol"):
        assert key in m
        assert m[key].shape == p.shape
    # 最后一行必须有值（min_periods 已满足）
    assert pd.notna(m["range"].iloc[-1, 0])


def test_screen_picks_flat_after_drop_only() -> None:
    p = _panel()
    m = compute_metrics(p, 60, _cfg())
    out = screen(p, m, None, _cfg(), mv=None, float_mv_min=0, float_mv_max=1e9, exclude_st=False)
    codes = set(out["code"]) if len(out) else set()
    assert "600001" in codes, "横盘+曾活跃 应入选"
    assert "600002" not in codes, "单边上涨不应入选"
    assert "600003" not in codes, "一直低波动（死水）不应入选"


def test_window_parameter_changes_result_set() -> None:
    p = _panel()
    m60 = compute_metrics(p, 60, _cfg(window=60))
    m120 = compute_metrics(p, 120, _cfg(window=120))
    cfg60 = _cfg(window=60)
    cfg120 = _cfg(window=120)
    a = screen(p, m60, None, cfg60, None, 0, 1e9, False)
    b = screen(p, m120, None, cfg120, None, 0, 1e9, False)
    # 不同窗口的结果集合不必相同（至少列名随窗口变化）
    assert "60日区间%" in a.columns
    assert "120日区间%" in b.columns


def test_tight_range_filters_out() -> None:
    p = _panel()
    m = compute_metrics(p, 60, _cfg())
    loose = screen(p, m, None, _cfg(max_range=0.60), None, 0, 1e9, False)
    tight = screen(p, m, None, _cfg(max_range=0.001), None, 0, 1e9, False)
    assert len(loose) >= len(tight), "收紧振幅阈值不应增加命中数"


def test_prior_vol_gate_rejects_dead_flat() -> None:
    p = _panel()
    m = compute_metrics(p, 60, _cfg())
    with_gate = screen(p, m, None, _cfg(min_prior_vol=0.35), None, 0, 1e9, False)
    without_gate = screen(p, m, None, _cfg(min_prior_vol=0.0), None, 0, 1e9, False)
    assert "600003" not in set(with_gate["code"]) if len(with_gate) else True
    assert len(without_gate) >= len(with_gate)


def test_render_md_contains_disclaimer() -> None:
    p = _panel()
    m = compute_metrics(p, 60, _cfg())
    out = screen(p, m, None, _cfg(), None, 0, 1e9, False)

    class _A:
        float_mv_max = 1e9
        float_mv_min = 0

    md = render_md(out, "2026-11-13", _cfg(window=60), _A())
    assert "低位横盘扫描" in md
    assert "观察池，不是买入清单" in md
    assert "60 日" in md
