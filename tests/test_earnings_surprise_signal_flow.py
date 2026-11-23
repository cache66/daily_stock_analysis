# -*- coding: utf-8 -*-
"""Tests for earnings surprise proxy signal flow."""

import argparse
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch

import pandas as pd

from scripts.evaluate_signal_snapshot_performance import build_report
from scripts.select_earnings_surprise_candidates import (
    SIGNAL_TYPE,
    EarningsSurpriseCriteria,
    EarningsSurpriseEvaluation,
    EarningsSurpriseRunResult,
    _latest_completed_quarter_end,
    _upsert_signal_fundamental_snapshot_with_retry,
    apply_recent_earnings_event_overlay,
    build_selected_dataframe,
    build_criteria_from_args,
    build_recent_earnings_event_catalog,
    build_markdown_report,
    build_event_key,
    build_history_payload,
    enrich_selected_market_expectation_reference,
    evaluate_earnings_surprise_candidate,
    filter_recent_event_catalog_by_scope,
    load_or_fetch_signal_fundamental_snapshot,
    parse_args_v2,
    persist_selected_evaluations,
    resolve_recent_report_periods,
    resolve_signal_type_for_profile,
    scan_market,
)
from src.config import Config
from src.storage import DatabaseManager, StockDaily


class EarningsSurpriseSignalFlowTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "test_earnings_surprise_signal_flow.db")
        os.environ["DATABASE_PATH"] = self._db_path
        os.environ["EARNINGS_CATALOG_SOURCE"] = "akshare"
        Config._instance = None
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()

    def _seed_daily_bars(self, *, code: str, rows: list[tuple[date, float, float, float]]) -> None:
        with self.db.session_scope() as session:
            for bar_date, high, low, close in rows:
                session.add(
                    StockDaily(
                        code=code,
                        date=bar_date,
                        high=high,
                        low=low,
                        close=close,
                    )
                )

    def test_evaluate_candidate_passes_on_positive_text_and_growth(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600001",
            stock_name="测试股份",
            bundle_payload={
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 35.0, "roe": 14.2},
                "industry": "算力",
                "industry_peer_count": 2,
                "belong_boards": [{"name": "AI服务器"}],
                "earnings_quality": {
                    "score_total": 62.0,
                    "verdict": "mixed",
                    "growth_continuity_score": 24.0,
                    "profit_quality_score": 16.0,
                    "profitability_score": 12.0,
                    "disclosure_signal_score": 8.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "expanding"},
                },
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 1000.0},
                    "forecast_summary": "公司业绩预增，净利润同比增长明显",
                    "quick_report_summary": "",
                },
                "source_chain": ["earnings_forecast:akshare"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=80e8,
            latest_price=12.5,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertTrue(evaluation.passed)
        self.assertEqual(evaluation.metrics["event_key"], "event_date:2026-03-31")
        self.assertTrue(evaluation.metrics["positive_text_signal"])
        self.assertTrue(evaluation.metrics["growth_signal"])
        self.assertTrue(evaluation.metrics["earnings_quality_signal"])
        self.assertGreaterEqual(float(evaluation.metrics["earnings_strategy_score"]), 55.0)
        self.assertEqual(evaluation.metrics["earnings_strategy_gate_status"], "passed_strategy_score")
        self.assertEqual(evaluation.metrics["industry_strength_label"], "算力")
        self.assertTrue(evaluation.metrics["industry_strength_confirmed"])
        industry_factor = evaluation.metrics["earnings_strategy_factor_breakdown"]["industry_confirmation"]
        self.assertTrue(industry_factor["confirmed"])
        self.assertGreater(float(industry_factor["weighted_score"]), 0.0)
        self.assertIn("事件日期：2026-03-31", evaluation.metrics["reason_summary"])

    def test_industry_confirmation_factor_boosts_strategy_score(self) -> None:
        base_bundle = {
            "growth": {"revenue_yoy": 16.0, "net_profit_yoy": 26.0, "roe": 11.0},
            "earnings_quality": {
                "score_total": 62.0,
                "verdict": "good",
                "growth_continuity_score": 18.0,
                "quarterly_continuity_score": 8.0,
                "profit_quality_score": 13.0,
                "profitability_score": 10.0,
                "disclosure_signal_score": 6.0,
                "risk_flags": [],
                "cycle_analysis": {"phase": "expanding"},
            },
            "earnings": {
                "financial_report": {"report_date": "2026-03-31", "revenue": 980.0},
                "forecast_summary": "业绩稳定改善",
            },
            "source_chain": ["earnings_forecast:test"],
        }
        confirmed_bundle = {
            **base_bundle,
            "industry": "算力",
            "industry_peer_count": 3,
            "belong_boards": [{"name": "AI服务器"}],
        }
        unconfirmed_bundle = {
            **base_bundle,
            "industry": "算力",
            "industry_peer_count": 1,
            "belong_boards": [],
        }

        confirmed = evaluate_earnings_surprise_candidate(
            stock_code="600105",
            stock_name="industry_confirmed",
            bundle_payload=confirmed_bundle,
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=60e8,
            latest_price=13.2,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )
        unconfirmed = evaluate_earnings_surprise_candidate(
            stock_code="600106",
            stock_name="industry_unconfirmed",
            bundle_payload=unconfirmed_bundle,
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=60e8,
            latest_price=13.2,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        confirmed_factor = confirmed.metrics["earnings_strategy_factor_breakdown"]["industry_confirmation"]
        unconfirmed_factor = unconfirmed.metrics["earnings_strategy_factor_breakdown"]["industry_confirmation"]
        self.assertTrue(confirmed_factor["confirmed"])
        self.assertFalse(unconfirmed_factor["confirmed"])
        self.assertGreater(float(confirmed_factor["weighted_score"]), float(unconfirmed_factor["weighted_score"]))
        self.assertGreater(
            float(confirmed.metrics["earnings_strategy_score"]),
            float(unconfirmed.metrics["earnings_strategy_score"]),
        )

    def test_evaluate_candidate_records_post_event_price_reaction(self) -> None:
        self._seed_daily_bars(
            code="600101",
            rows=[
                (date(2026, 3, 31), 10.1, 9.8, 10.0),
                (date(2026, 4, 1), 10.8, 10.1, 10.6),
                (date(2026, 4, 2), 11.0, 10.4, 10.9),
                (date(2026, 4, 3), 11.4, 10.7, 11.2),
            ],
        )

        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600101",
            stock_name="post_event_sample",
            bundle_payload={
                "growth": {"revenue_yoy": 20.0, "net_profit_yoy": 36.0, "roe": 12.0},
                "earnings_quality": {
                    "score_total": 68.0,
                    "verdict": "good",
                    "growth_continuity_score": 22.0,
                    "quarterly_continuity_score": 10.0,
                    "profit_quality_score": 16.0,
                    "profitability_score": 11.0,
                    "disclosure_signal_score": 6.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "expanding"},
                },
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 1200.0},
                    "forecast_summary": "earnings beat with strong operating trend",
                },
                "source_chain": ["earnings_forecast:test"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=72e8,
            latest_price=11.2,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertAlmostEqual(float(evaluation.metrics["earnings_post_event_1d_return_pct"]), 6.0, places=2)
        self.assertAlmostEqual(float(evaluation.metrics["earnings_post_event_3d_return_pct"]), 12.0, places=2)
        self.assertEqual(evaluation.metrics["earnings_post_event_reaction_label"], "strong_positive_follow_through")

    def test_evaluate_candidate_records_multi_quarter_continuity_metrics(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600102",
            stock_name="continuity_sample",
            bundle_payload={
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 32.0, "roe": 14.0},
                "earnings_quality": {
                    "score_total": 63.0,
                    "verdict": "good",
                    "growth_continuity_score": 20.0,
                    "quarterly_continuity_score": 8.0,
                    "profit_quality_score": 14.0,
                    "profitability_score": 10.0,
                    "disclosure_signal_score": 6.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "expanding"},
                },
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 1300.0},
                    "financial_report_series": [
                        {"report_date": "2026-03-31", "revenue_yoy": 28.0, "net_profit_yoy": 45.0, "roe": 17.0},
                        {"report_date": "2025-12-31", "revenue_yoy": 24.0, "net_profit_yoy": 38.0, "roe": 16.0},
                        {"report_date": "2025-09-30", "revenue_yoy": 20.0, "net_profit_yoy": 26.0, "roe": 14.0},
                        {"report_date": "2025-06-30", "revenue_yoy": 16.0, "net_profit_yoy": 18.0, "roe": 12.0},
                    ],
                    "forecast_summary": "earnings beat",
                },
                "source_chain": ["earnings_quality:test"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=88e8,
            latest_price=15.6,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertEqual(evaluation.metrics["earnings_revenue_positive_quarter_streak"], 4)
        self.assertEqual(evaluation.metrics["earnings_profit_positive_quarter_streak"], 4)
        self.assertGreaterEqual(float(evaluation.metrics["earnings_financial_series_continuity_score"]), 15.0)
        self.assertGreaterEqual(
            float(
                evaluation.metrics["earnings_strategy_factor_breakdown"]["persistent_quality"]["weighted_score"]
            ),
            6.0,
        )

    def test_evaluate_candidate_records_surprise_history_metrics(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600103",
            stock_name="surprise_history_sample",
            bundle_payload={
                "growth": {"revenue_yoy": 22.0, "net_profit_yoy": 34.0, "roe": 13.0},
                "earnings_quality": {
                    "score_total": 66.0,
                    "verdict": "good",
                    "growth_continuity_score": 21.0,
                    "quarterly_continuity_score": 9.0,
                    "profit_quality_score": 15.0,
                    "profitability_score": 11.0,
                    "disclosure_signal_score": 6.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "expanding"},
                },
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 1500.0},
                    "financial_report_series": [
                        {"report_date": "2026-03-31", "revenue_yoy": 32.0, "net_profit_yoy": 48.0, "roe": 16.0},
                        {"report_date": "2025-12-31", "revenue_yoy": 24.0, "net_profit_yoy": 36.0, "roe": 15.0},
                        {"report_date": "2025-09-30", "revenue_yoy": 18.0, "net_profit_yoy": -6.0, "roe": 10.0},
                        {"report_date": "2025-06-30", "revenue_yoy": 16.0, "net_profit_yoy": 20.0, "roe": 12.0},
                        {"report_date": "2025-03-31", "revenue_yoy": 12.0, "net_profit_yoy": 15.0, "roe": 11.0},
                        {"report_date": "2024-12-31", "revenue_yoy": -2.0, "net_profit_yoy": -8.0, "roe": 6.0},
                    ],
                    "forecast_summary": "earnings beat with improving quality",
                },
                "source_chain": ["earnings_quality:test"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=96e8,
            latest_price=16.8,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertEqual(evaluation.metrics["earnings_surprise_positive_quarter_count"], 4)
        self.assertEqual(evaluation.metrics["earnings_surprise_positive_quarter_streak"], 2)
        self.assertAlmostEqual(float(evaluation.metrics["earnings_surprise_positive_quarter_ratio"]), 4 / 6, places=3)
        self.assertEqual(evaluation.metrics["earnings_surprise_history_quarter_count"], 6)
        self.assertGreater(float(evaluation.metrics["earnings_surprise_history_score"]), 0.0)
        self.assertGreater(
            float(
                evaluation.metrics["earnings_strategy_factor_breakdown"]["surprise_history"]["weighted_score"]
            ),
            0.0,
        )

    def test_parse_args_v2_accepts_recent_event_scope(self) -> None:
        with patch.object(
            sys,
            "argv",
            [
                "select_earnings_surprise_candidates.py",
                "--snapshot-date",
                "2026-04-23",
                "--recent-event-scope",
                "latest_report_period",
            ],
        ):
            args = parse_args_v2()

        self.assertEqual(args.snapshot_date, "2026-04-23")
        self.assertEqual(args.recent_event_scope, "latest_report_period")

    def test_parse_args_v2_accepts_recent_event_max_age_days(self) -> None:
        with patch.object(
            sys,
            "argv",
            [
                "select_earnings_surprise_candidates.py",
                "--recent-event-max-age-days",
                "7",
            ],
        ):
            args = parse_args_v2()

        self.assertEqual(args.recent_event_max_age_days, 7)

    def test_filter_recent_event_catalog_by_scope_applies_recent_announcement_window(self) -> None:
        catalog = {
            "000001": {
                "code": "000001",
                "report_periods": ["20260331"],
                "report_announcement_date": "2026-04-28",
            },
            "000002": {
                "code": "000002",
                "report_periods": ["20260331"],
                "report_announcement_date": "2026-04-21",
            },
            "000003": {
                "code": "000003",
                "report_periods": ["20251231"],
                "report_announcement_date": "2026-04-28",
            },
        }

        filtered = filter_recent_event_catalog_by_scope(
            catalog,
            snapshot_date=date(2026, 4, 28),
            recent_event_scope="latest_report_period",
            recent_event_max_age_days=7,
        )

        self.assertEqual(set(filtered.keys()), {"000001"})

    def test_evaluate_candidate_can_pass_on_earnings_quality_signal(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600011",
            stock_name="涓氱哗璐ㄩ噺鑲?",
            bundle_payload={
                "growth": {},
                "earnings": {
                    "financial_report": {
                        "report_date": "2026-03-31",
                        "net_profit_parent": 260.0,
                        "operating_cash_flow": 420.0,
                    },
                    "financial_report_series": [
                        {
                            "report_date": "2026-03-31",
                            "revenue_yoy": 26.0,
                            "net_profit_yoy": 42.0,
                            "roe": 18.0,
                            "gross_margin": 33.0,
                            "revenue": 1200.0,
                            "net_profit_parent": 260.0,
                            "operating_cash_flow": 420.0,
                        },
                        {
                            "report_date": "2025-12-31",
                            "revenue_yoy": 22.0,
                            "net_profit_yoy": 35.0,
                            "roe": 17.0,
                            "gross_margin": 32.0,
                            "revenue": 1100.0,
                            "net_profit_parent": 230.0,
                            "operating_cash_flow": 360.0,
                        },
                        {
                            "report_date": "2025-09-30",
                            "revenue_yoy": 18.0,
                            "net_profit_yoy": 28.0,
                            "roe": 15.0,
                            "gross_margin": 30.0,
                            "revenue": 980.0,
                            "net_profit_parent": 205.0,
                            "operating_cash_flow": 290.0,
                        },
                        {
                            "report_date": "2025-06-30",
                            "revenue_yoy": 15.0,
                            "net_profit_yoy": 22.0,
                            "roe": 13.0,
                            "gross_margin": 28.0,
                            "revenue": 910.0,
                            "net_profit_parent": 190.0,
                            "operating_cash_flow": 250.0,
                        },
                    ],
                },
                "source_chain": ["earnings_quality:test"],
            },
            criteria=EarningsSurpriseCriteria(require_positive_text=False, require_growth_thresholds=False),
            total_market_cap=95e8,
            latest_price=16.8,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertTrue(evaluation.passed)
        self.assertTrue(evaluation.metrics["earnings_quality_signal"])
        self.assertIn(evaluation.metrics["earnings_quality_verdict"], {"good", "strong"})
        self.assertGreaterEqual(evaluation.metrics["earnings_quality_score"], 65)
        self.assertGreaterEqual(float(evaluation.metrics["earnings_strategy_score"]), 55.0)
        self.assertEqual(evaluation.metrics["earnings_strategy_gate_status"], "passed_strategy_score")

    def test_evaluate_candidate_blocks_hard_quality_risk_without_text_confirmation(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600012",
            stock_name="风险样本",
            bundle_payload={
                "growth": {"revenue_yoy": -5.0, "net_profit_yoy": -12.0},
                "earnings_quality": {
                    "score_total": 48.0,
                    "verdict": "mixed",
                    "growth_continuity_score": 8.0,
                    "quarterly_continuity_score": 2.0,
                    "profit_quality_score": 0.0,
                    "profitability_score": 6.0,
                    "disclosure_signal_score": 0.0,
                    "metrics": {"cycle_phase": "downcycle"},
                    "cycle_analysis": {"phase": "downcycle", "score": -6},
                    "quarterly_evidence": {"latest_trend": "deteriorating", "dual_positive_streak": 0},
                    "positive_signals": [],
                    "risk_flags": [
                        "cycle_phase_downcycle",
                        "operating_cash_flow_non_positive",
                        "net_profit_yoy_non_positive",
                    ],
                },
                "earnings": {
                    "financial_report": {
                        "report_date": "2026-03-31",
                        "net_profit_parent": -80.0,
                        "operating_cash_flow": -20.0,
                    },
                    "forecast_summary": "",
                },
                "source_chain": ["earnings_quality:test"],
            },
            criteria=EarningsSurpriseCriteria(require_positive_text=False, require_growth_thresholds=False),
            total_market_cap=42e8,
            latest_price=8.6,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertFalse(evaluation.passed)
        self.assertTrue(evaluation.metrics["earnings_hard_risk_blocked"])
        self.assertEqual(evaluation.metrics["earnings_strategy_gate_status"], "blocked_quality_risk")
        self.assertEqual(evaluation.failure_reason, "hard earnings-quality risk gate blocked candidate")

    def test_evaluate_candidate_rejects_negative_text_signal(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600002",
            stock_name="测试股份2",
            bundle_payload={
                "growth": {"revenue_yoy": 30.0, "net_profit_yoy": 45.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "公司业绩预减，净利润同比下降",
                },
                "source_chain": [],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=60e8,
            latest_price=9.2,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertFalse(evaluation.passed)
        self.assertEqual(evaluation.failure_reason, "negative earnings text detected")

    def test_duplicate_event_key_is_skipped_by_default(self) -> None:
        self.db.upsert_signal_snapshot(
            signal_type=SIGNAL_TYPE,
            signal_date="2026-04-06",
            code="600003",
            name="重复事件股",
            criteria_payload={"signal_type": SIGNAL_TYPE},
            metrics_payload={"event_key": "event_date:2026-03-31", "close": 10.0},
            cause_payload={"reason_summary": "old"},
            history_payload={"previous_hit_count": 0},
        )

        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600003",
            stock_name="重复事件股",
            bundle_payload={
                "growth": {"revenue_yoy": 20.0, "net_profit_yoy": 25.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": [],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=50e8,
            latest_price=10.5,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertFalse(evaluation.passed)
        self.assertTrue(evaluation.metrics["duplicate_event"])
        self.assertEqual(evaluation.failure_reason, "same event key already recorded in history")

    def test_duplicate_event_can_pass_again_after_cooldown(self) -> None:
        self.db.upsert_signal_snapshot(
            signal_type=SIGNAL_TYPE,
            signal_date="2026-04-01",
            code="600033",
            name="冷却后重入样本",
            criteria_payload={"signal_type": SIGNAL_TYPE},
            metrics_payload={"event_key": "event_date:2026-04-18", "close": 10.0},
            cause_payload={"reason_summary": "old"},
            history_payload={"previous_hit_count": 0},
        )

        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600033",
            stock_name="冷却后重入样本",
            bundle_payload={
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 35.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_announcement_date": "2026-04-18",
                    "forecast_summary": "业绩预增",
                },
                "source_chain": [],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=50e8,
            latest_price=10.5,
            snapshot_date=date(2026, 4, 7),
            db=self.db,
        )

        self.assertTrue(evaluation.passed)
        self.assertTrue(evaluation.metrics["duplicate_event"])
        self.assertEqual(evaluation.metrics["earnings_strategy_gate_status"], "passed_duplicate_event_after_cooldown")

    def test_persist_and_performance_report_work_for_earnings_surprise_signal(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600004",
            stock_name="景气行业股",
            bundle_payload={
                "growth": {"revenue_yoy": 15.0, "net_profit_yoy": 28.0, "roe": 12.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 2000.0},
                    "forecast_summary": "一季报业绩预增，表现超预期",
                },
                "source_chain": ["earnings_forecast:akshare"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=90e8,
            latest_price=10.0,
            snapshot_date=date(2026, 4, 1),
            db=self.db,
        )
        self.assertTrue(evaluation.passed)

        selected_df = persist_selected_evaluations(
            [evaluation],
            signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 1),
            criteria_payload={"signal_type": SIGNAL_TYPE, "criteria": {}},
            history_lookback_days=365,
            db=self.db,
        )
        self.assertEqual(len(selected_df), 1)

        self._seed_daily_bars(
            code="600004",
            rows=[
                (date(2026, 4, 2), 11.0, 10.1, 10.8),
                (date(2026, 4, 3), 11.5, 10.4, 11.2),
            ],
        )

        report = build_report(
            db=self.db,
            signal_type=SIGNAL_TYPE,
            profile_name=None,
            start_date="2026-04-01",
            end_date="2026-04-01",
            code=None,
            codes=None,
            limit=None,
            eval_windows=[1],
            neutral_band_pct=2.0,
            detail_limit=2,
        )

        self.assertEqual(report["snapshot_count"], 1)
        one_day = report["window_summaries"][0]
        self.assertEqual(one_day["completed_count"], 1)
        self.assertAlmostEqual(one_day["avg_stock_return_pct"], 8.0)

    def test_build_history_payload_counts_previous_hits(self) -> None:
        event_key = build_event_key(
            event_date="2025-12-31",
            report_date="2025-12-31",
            forecast_summary="",
            quick_report_summary="",
            revenue_yoy=12.0,
            net_profit_yoy=25.0,
        )
        self.db.upsert_signal_snapshot(
            signal_type=SIGNAL_TYPE,
            signal_date="2026-03-01",
            code="600005",
            name="历史命中股",
            criteria_payload={"signal_type": SIGNAL_TYPE},
            metrics_payload={"event_key": event_key, "close": 8.0},
            history_payload={"previous_hit_count": 0},
        )
        self.db.upsert_signal_snapshot(
            signal_type=SIGNAL_TYPE,
            signal_date="2026-03-20",
            code="600005",
            name="历史命中股",
            criteria_payload={"signal_type": SIGNAL_TYPE},
            metrics_payload={"event_key": "event_date:2026-03-31", "close": 9.0},
            history_payload={"previous_hit_count": 1},
        )

        history_payload = build_history_payload(
            self.db,
            signal_type=SIGNAL_TYPE,
            stock_code="600005",
            snapshot_date=date(2026, 4, 7),
            lookback_days=365,
        )

        self.assertEqual(history_payload["previous_hit_count"], 2)
        self.assertEqual(history_payload["latest_previous_hit_date"], "2026-03-20")

    def test_relaxed_profile_can_pass_when_balanced_profile_blocks_same_bundle(self) -> None:
        bundle_payload = {
            "growth": {"revenue_yoy": 8.0, "net_profit_yoy": 12.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "quick_report_announcement_date": "2026-04-18",
            },
            "earnings_quality": {
                "score_total": 52.0,
                "verdict": "weak",
                "growth_continuity_score": 14.0,
                "profit_quality_score": 10.0,
                "profitability_score": 8.0,
                "disclosure_signal_score": 2.0,
                "risk_flags": [],
                "cycle_analysis": {"phase": "neutral"},
            },
            "source_chain": ["test"],
        }

        balanced = evaluate_earnings_surprise_candidate(
            stock_code="600021",
            stock_name="策略分档样本",
            bundle_payload=bundle_payload,
            criteria=build_criteria_from_args(
                argparse.Namespace(
                    strategy_profile="balanced",
                    min_revenue_yoy=None,
                    min_net_profit_yoy=None,
                    min_roe=None,
                    require_positive_text=None,
                    require_growth_thresholds=None,
                    strategy_direct_pass_score=None,
                    strategy_watch_pass_score=None,
                    max_total_mv_yi=None,
                    disable_event_dedupe=False,
                )
            ),
            total_market_cap=50e8,
            latest_price=9.8,
            snapshot_date=date(2026, 4, 19),
            db=self.db,
        )
        relaxed = evaluate_earnings_surprise_candidate(
            stock_code="600021",
            stock_name="策略分档样本",
            bundle_payload=bundle_payload,
            criteria=build_criteria_from_args(
                argparse.Namespace(
                    strategy_profile="relaxed",
                    min_revenue_yoy=None,
                    min_net_profit_yoy=None,
                    min_roe=None,
                    require_positive_text=None,
                    require_growth_thresholds=None,
                    strategy_direct_pass_score=None,
                    strategy_watch_pass_score=None,
                    max_total_mv_yi=None,
                    disable_event_dedupe=False,
                )
            ),
            total_market_cap=50e8,
            latest_price=9.8,
            snapshot_date=date(2026, 4, 19),
            db=self.db,
        )

        self.assertFalse(balanced.passed)
        self.assertTrue(balanced.metrics["require_quality_confirmation_for_watch"])
        self.assertEqual(
            balanced.metrics["earnings_strategy_gate_status"],
            "blocked_missing_quality_confirmation",
        )
        self.assertTrue(relaxed.passed)
        self.assertFalse(relaxed.metrics["require_quality_confirmation_for_watch"])
        self.assertEqual(relaxed.metrics["strategy_profile"], "relaxed")
        self.assertEqual(relaxed.metrics["earnings_strategy_gate_status"], "passed_watch_with_confirmation")

    def test_balanced_profile_watch_can_pass_with_strong_text_and_growth_confirmation(self) -> None:
        balanced = evaluate_earnings_surprise_candidate(
            stock_code="600034",
            stock_name="balanced_watch_strong_confirmation",
            bundle_payload={
                "growth": {"revenue_yoy": 10.5, "net_profit_yoy": 21.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_announcement_date": "2025-12-20",
                    "forecast_summary": "beat improve",
                },
                "earnings_quality": {
                    "score_total": 52.0,
                    "verdict": "weak",
                    "growth_continuity_score": 14.0,
                    "profit_quality_score": 10.0,
                    "profitability_score": 8.0,
                    "disclosure_signal_score": 2.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "neutral"},
                },
                "source_chain": ["test"],
            },
            criteria=build_criteria_from_args(
                argparse.Namespace(
                    strategy_profile="balanced",
                    min_revenue_yoy=None,
                    min_net_profit_yoy=None,
                    min_roe=None,
                    require_positive_text=None,
                    require_growth_thresholds=None,
                    strategy_direct_pass_score=None,
                    strategy_watch_pass_score=None,
                    max_total_mv_yi=None,
                    disable_event_dedupe=False,
                )
            ),
            total_market_cap=50e8,
            latest_price=9.8,
            snapshot_date=date(2026, 4, 19),
            db=self.db,
        )

        self.assertTrue(balanced.passed)
        self.assertFalse(balanced.metrics["earnings_quality_signal"])
        self.assertTrue(balanced.metrics["positive_text_signal"])
        self.assertTrue(balanced.metrics["growth_signal"])
        self.assertEqual(balanced.metrics["earnings_strategy_gate_status"], "passed_watch_with_confirmation")

    def test_balanced_profile_direct_score_blocks_weak_quality_candidate(self) -> None:
        balanced = evaluate_earnings_surprise_candidate(
            stock_code="603826",
            stock_name="weak_quality_direct_pass",
            bundle_payload={
                "growth": {"revenue_yoy": 48.5, "net_profit_yoy": 279.5},
                "earnings": {
                    "financial_report": {"report_date": "2026-06-30"},
                    "forecast_announcement_date": "2026-07-08",
                    "forecast_summary": "业绩增长",
                },
                "earnings_quality": {
                    "score_total": 43.0,
                    "verdict": "weak",
                    "growth_continuity_score": 18.0,
                    "profit_quality_score": 8.0,
                    "profitability_score": 7.0,
                    "disclosure_signal_score": 4.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "unavailable"},
                },
                "source_chain": ["test"],
            },
            criteria=build_criteria_from_args(
                argparse.Namespace(
                    strategy_profile="balanced",
                    min_revenue_yoy=None,
                    min_net_profit_yoy=None,
                    min_roe=None,
                    require_positive_text=None,
                    require_growth_thresholds=None,
                    strategy_direct_pass_score=None,
                    strategy_watch_pass_score=None,
                    max_total_mv_yi=None,
                    disable_event_dedupe=False,
                )
            ),
            total_market_cap=225e8,
            latest_price=22.9,
            snapshot_date=date(2026, 7, 10),
            db=self.db,
        )

        self.assertGreaterEqual(float(balanced.metrics["earnings_strategy_score"]), 55.0)
        self.assertFalse(balanced.metrics["earnings_quality_signal"])
        self.assertTrue(balanced.metrics["earnings_direct_quality_floor_required"])
        self.assertFalse(balanced.metrics["earnings_direct_quality_floor_ready"])
        self.assertFalse(balanced.passed)
        self.assertEqual(balanced.metrics["earnings_strategy_gate_status"], "blocked_direct_quality_floor")
        self.assertEqual(balanced.failure_reason, "direct score reached but missing quality floor")

    def test_recent_earnings_overlay_updates_bundle_with_latest_announcement(self) -> None:
        merged = apply_recent_earnings_event_overlay(
            {
                "growth": {"revenue_yoy": 12.0, "net_profit_yoy": 18.0},
                "earnings": {
                    "financial_report": {"report_date": "2025-12-31"},
                    "forecast_announcement_date": "2026-01-15",
                    "forecast_summary": "old forecast",
                },
                "source_chain": ["adapter"],
            },
            {
                "forecast_announcement_date": "2026-04-18",
                "forecast_summary": "latest forecast summary",
                "quick_report_announcement_date": "2026-04-19",
                "quick_report_summary": "latest quick report",
                "revenue_yoy": 25.0,
                "net_profit_yoy": 38.0,
                "roe": 9.5,
                "sources": ["stock_yjyg_em:20260331", "stock_yjkb_em:20260331"],
            },
        )

        self.assertEqual(merged["earnings"]["forecast_announcement_date"], "2026-04-18")
        self.assertEqual(merged["earnings"]["quick_report_announcement_date"], "2026-04-19")
        self.assertEqual(merged["growth"]["revenue_yoy"], 25.0)
        self.assertEqual(merged["growth"]["net_profit_yoy"], 38.0)
        self.assertEqual(merged["growth"]["roe"], 9.5)
        self.assertIn("stock_yjyg_em:20260331", merged["source_chain"])

    def test_recent_earnings_overlay_clears_stale_quick_report_when_current_scope_only_has_forecast(self) -> None:
        merged = apply_recent_earnings_event_overlay(
            {
                "growth": {"revenue_yoy": 12.0, "net_profit_yoy": 18.0},
                "earnings": {
                    "financial_report": {"report_date": "2025-12-31"},
                    "forecast_announcement_date": "2026-01-15",
                    "forecast_summary": "old forecast",
                    "quick_report_announcement_date": "2022-02-22",
                    "quick_report_summary": "2022 stale quick report",
                },
                "source_chain": ["adapter"],
            },
            {
                "forecast_announcement_date": "2026-04-18",
                "forecast_summary": "latest forecast summary",
                "net_profit_yoy": 38.0,
                "sources": ["stock_yjyg_em:20260331"],
            },
        )

        self.assertEqual(merged["earnings"]["forecast_announcement_date"], "2026-04-18")
        self.assertEqual(merged["earnings"]["forecast_summary"], "latest forecast summary")
        self.assertNotIn("quick_report_announcement_date", merged["earnings"])
        self.assertNotIn("quick_report_summary", merged["earnings"])

    def test_evaluate_candidate_prefers_latest_forecast_date_over_stale_quick_report(self) -> None:
        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="600032",
            stock_name="stale_quick_report_sample",
            bundle_payload={
                "growth": {"revenue_yoy": 20.0, "net_profit_yoy": 32.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_announcement_date": "2026-04-18",
                    "forecast_summary": "业绩预增",
                    "quick_report_announcement_date": "2022-02-22",
                    "quick_report_summary": "",
                },
                "source_chain": ["test"],
            },
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=50e8,
            latest_price=10.2,
            snapshot_date=date(2026, 4, 19),
            db=self.db,
        )

        self.assertEqual(evaluation.metrics["event_date"], "2026-04-18")

    def test_signal_fundamental_snapshot_cache_round_trip(self) -> None:
        self.db.upsert_signal_fundamental_snapshot(
            signal_type=SIGNAL_TYPE,
            snapshot_date="2026-04-19",
            code="600031",
            name="缓存样本",
            bundle_payload={"growth": {"revenue_yoy": 20.0}},
            quote_payload={"latest_price": 12.3, "total_market_cap": 88e8},
        )

        cached = self.db.get_signal_fundamental_snapshot(
            signal_type=SIGNAL_TYPE,
            snapshot_date="2026-04-19",
            code="600031",
        )

        self.assertIsNotNone(cached)
        self.assertEqual(cached["name"], "缓存样本")
        self.assertEqual(cached["bundle_payload"]["growth"]["revenue_yoy"], 20.0)
        self.assertEqual(cached["quote_payload"]["latest_price"], 12.3)

    def test_load_or_fetch_signal_fundamental_snapshot_refreshes_when_cached_blocks_missing(self) -> None:
        self.db.upsert_signal_fundamental_snapshot(
            signal_type=SIGNAL_TYPE,
            snapshot_date="2026-04-19",
            code="600088",
            name="块覆盖不足样本",
            bundle_payload={"growth": {"revenue_yoy": 12.0}},
            quote_payload={
                "latest_price": 12.3,
                "total_market_cap": 88e8,
                "scan_depth": "low",
                "enabled_blocks": ["financial"],
            },
        )
        adapter = Mock()
        adapter.get_fundamental_bundle.return_value = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 26.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "latest forecast",
            },
            "source_chain": ["adapter"],
        }

        payload = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600088",
            stock_name="块覆盖不足样本",
            total_market_cap=88e8,
            latest_price=12.3,
            adapter=adapter,
            recent_event_payload=None,
            scan_depth="medium",
            required_blocks=("financial", "forecast", "quick_report"),
        )

        self.assertEqual(payload["cache_source"], "fresh_bundle_fetch")
        adapter.get_fundamental_bundle.assert_called_once()

    def test_load_or_fetch_low_depth_prefers_recent_overlay_and_skips_forecast_quick_fetch(self) -> None:
        adapter = Mock()
        adapter.get_fundamental_bundle.return_value = {
            "growth": {"revenue_yoy": 10.0, "net_profit_yoy": 15.0, "roe": 7.0},
            "earnings": {"financial_report": {"report_date": "2026-03-31"}},
            "source_chain": ["adapter"],
        }
        recent_event_payload = {
            "forecast_announcement_date": "2026-04-18",
            "forecast_summary": "latest forecast summary",
            "quick_report_announcement_date": "2026-04-19",
            "quick_report_summary": "latest quick report",
            "revenue_yoy": 25.0,
            "net_profit_yoy": 38.0,
            "roe": 9.5,
            "sources": ["stock_yjyg_em:20260331", "stock_yjkb_em:20260331"],
        }

        first = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600066",
            stock_name="事件覆盖样本",
            total_market_cap=55e8,
            latest_price=11.2,
            adapter=adapter,
            recent_event_payload=recent_event_payload,
            scan_depth="low",
            required_blocks=("financial", "forecast", "quick_report"),
        )
        second = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600066",
            stock_name="事件覆盖样本",
            total_market_cap=55e8,
            latest_price=11.2,
            adapter=adapter,
            recent_event_payload=recent_event_payload,
            scan_depth="low",
            required_blocks=("financial", "forecast", "quick_report"),
        )

        self.assertEqual(adapter.get_fundamental_bundle.call_count, 0)
        self.assertEqual(first["cache_source"], "recent_event_overlay_only")
        self.assertEqual(second["cache_source"], "same_day_cache")
        self.assertEqual(second["bundle_payload"]["earnings"]["forecast_announcement_date"], "2026-04-18")
        self.assertEqual(second["bundle_payload"]["earnings"]["quick_report_announcement_date"], "2026-04-19")

    def test_load_or_fetch_can_read_cross_day_cache_without_persisting_snapshot_cache(self) -> None:
        self.db.upsert_signal_fundamental_snapshot(
            signal_type=SIGNAL_TYPE,
            snapshot_date="2026-04-18",
            code="600077",
            name="只读缓存样本",
            bundle_payload={
                "growth": {"revenue_yoy": 30.0, "net_profit_yoy": 45.0, "roe": 10.0},
                "earnings": {"forecast_summary": "profit growth"},
                "source_chain": ["cached"],
            },
            quote_payload={
                "latest_price": 12.3,
                "total_market_cap": 88e8,
                "scan_depth": "low",
                "enabled_blocks": ["financial", "forecast", "quick_report"],
                "recent_event_fingerprint": "",
                "bundle_refreshed_at": "2026-04-18T12:00:00",
            },
        )
        adapter = Mock()
        adapter.get_fundamental_bundle.side_effect = AssertionError("cross-day cache should be reused")

        payload = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600077",
            stock_name="只读缓存样本",
            total_market_cap=88e8,
            latest_price=12.3,
            adapter=adapter,
            recent_event_payload=None,
            scan_depth="low",
            required_blocks=("financial", "forecast", "quick_report"),
            persist_snapshot_cache=False,
        )

        self.assertEqual(payload["cache_source"], "cross_day_cache")
        adapter.get_fundamental_bundle.assert_not_called()
        self.assertIsNone(
            self.db.get_signal_fundamental_snapshot(
                signal_type=SIGNAL_TYPE,
                snapshot_date="2026-04-19",
                code="600077",
            )
        )

    def test_load_or_fetch_low_depth_can_bootstrap_from_recent_actual_report_without_fetch(self) -> None:
        adapter = Mock()
        adapter.get_fundamental_bundle.side_effect = AssertionError("adapter fetch should be skipped")
        recent_event_payload = {
            "report_announcement_date": "2026-04-28",
            "report_date": "2026-03-31",
            "report_summary": "actual report revenue_yoy=22.0, net_profit_yoy=36.0, roe=11.5",
            "revenue": 1200.0,
            "revenue_yoy": 22.0,
            "net_profit_parent": 180.0,
            "net_profit_yoy": 36.0,
            "roe": 11.5,
            "sources": ["stock_yjbb_em:20260331"],
        }

        payload = load_or_fetch_signal_fundamental_snapshot(
            db=None,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 29),
            stock_code="600099",
            stock_name="recent_actual_overlay_only",
            total_market_cap=66e8,
            latest_price=13.4,
            adapter=adapter,
            recent_event_payload=recent_event_payload,
            scan_depth="low",
            required_blocks=("financial", "forecast", "quick_report"),
        )

        self.assertEqual(payload["cache_source"], "recent_event_overlay_only")
        self.assertFalse(payload["from_cache"])
        self.assertFalse(payload["fundamental_refreshed"])
        self.assertEqual(payload["bundle_payload"]["growth"]["revenue_yoy"], 22.0)
        self.assertEqual(payload["bundle_payload"]["growth"]["net_profit_yoy"], 36.0)
        self.assertEqual(payload["bundle_payload"]["earnings"]["report_announcement_date"], "2026-04-28")
        self.assertEqual(payload["bundle_payload"]["earnings"]["financial_report"]["report_date"], "2026-03-31")
        self.assertIn("stock_yjbb_em:20260331", payload["bundle_payload"]["source_chain"])

    def test_scan_market_low_depth_uses_core_fundamental_blocks(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031"],
                "name": ["scan_depth_sample"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )
        bundle_payload = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "业绩预增",
            },
            "source_chain": ["test"],
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ) as bundle_fetch, patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
            )

        self.assertEqual(len(run_result.selected), 1)
        self.assertEqual(
            bundle_fetch.call_args.kwargs["enabled_blocks"],
            ("financial", "forecast", "quick_report"),
        )

    def test_scan_market_low_depth_recent_actual_overlay_skips_bundle_fetch_for_dbless_run(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600099"],
                "name": ["recent_actual_overlay_only"],
                "total_mv": [66e8],
                "latest_price": [13.4],
            }
        )
        recent_event_catalog = {
            "600099": {
                "report_announcement_date": "2026-04-28",
                "report_date": "2026-03-31",
                "report_summary": "actual report revenue_yoy=22.0, net_profit_yoy=36.0, roe=11.5",
                "revenue": 1200.0,
                "revenue_yoy": 22.0,
                "net_profit_parent": 180.0,
                "net_profit_yoy": 36.0,
                "roe": 11.5,
                "sources": ["stock_yjbb_em:20260331"],
            }
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            side_effect=AssertionError("bundle fetch should be skipped"),
        ), patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value=recent_event_catalog,
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 29),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=None,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                recent_event_scope="latest_report_period",
                recent_event_max_age_days=7,
            )

        self.assertEqual(run_result.universe_size, 1)
        self.assertEqual(run_result.evaluated_count, 1)
        self.assertEqual(len(run_result.selected), 1)

    def test_scan_market_uses_fast_a_share_manager_for_full_market_scan(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031"],
                "name": ["fast_manager_sample"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )
        bundle_payload = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "业绩预增",
            },
            "source_chain": ["test"],
        }
        fast_manager = object()

        with patch(
            "scripts.select_earnings_surprise_candidates.KlineSelectorService.build_fast_a_share_manager",
            return_value=fast_manager,
        ) as build_fast_manager, patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ), patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
            )

        build_fast_manager.assert_called_once()

    def test_signal_snapshot_upsert_retries_after_sqlite_write_failure(self) -> None:
        db = Mock()
        db._is_sqlite_engine = True
        db._sqlite_write_retry_max = 2
        db._sqlite_write_retry_base_delay = 0.01
        db.upsert_signal_fundamental_snapshot.side_effect = [0, 0, 1]
        session = Mock()

        with patch("scripts.select_earnings_surprise_candidates.time.sleep") as sleep_mock:
            saved_count = _upsert_signal_fundamental_snapshot_with_retry(
                db=db,
                signal_type=SIGNAL_TYPE,
                snapshot_date=date(2026, 4, 19),
                code="600031",
                name="retry_sample",
                bundle_payload={"growth": {"revenue_yoy": 18.0}},
                quote_payload={"latest_price": 10.5},
                session=session,
                auto_commit=False,
            )

        self.assertEqual(saved_count, 1)
        self.assertEqual(db.upsert_signal_fundamental_snapshot.call_count, 3)
        self.assertEqual(session.rollback.call_count, 2)
        self.assertEqual(sleep_mock.call_count, 2)

    def test_scan_market_recent_event_prefilter_skips_codes_without_recent_event(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031", "600032"],
                "name": ["prefilter_hit", "prefilter_miss"],
                "total_mv": [52e8, 53e8],
                "latest_price": [10.5, 10.8],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "涓氱哗棰勫",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={"600031": {"forecast_announcement_date": "2026-04-18"}},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.evaluated_count, 1)
        self.assertEqual(len(run_result.selected), 1)
        self.assertEqual(run_result.selected[0].stock_code, "600031")

    def test_scan_market_recent_event_prefilter_falls_back_when_catalog_empty(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600041", "600042"],
                "name": ["prefilter_fallback_a", "prefilter_fallback_b"],
                "total_mv": [52e8, 53e8],
                "latest_price": [10.5, 10.8],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "涓氱哗棰勫",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.evaluated_count, 2)
        self.assertEqual(len(run_result.selected), 2)

    def test_scan_market_latest_report_period_scope_only_keeps_current_report_period_events(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031", "600032"],
                "name": ["current_period_hit", "old_period_hit"],
                "total_mv": [52e8, 53e8],
                "latest_price": [10.5, 10.8],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "娑撴氨鍝楁０鍕杻",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={
                "600031": {"forecast_announcement_date": "2026-04-18", "report_periods": ["20260331"]},
                "600032": {"forecast_announcement_date": "2026-02-18", "report_periods": ["20251231"]},
            },
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                recent_event_scope="latest_report_period",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.evaluated_count, 1)
        self.assertEqual(len(run_result.selected), 1)
        self.assertEqual(run_result.selected[0].stock_code, "600031")

    def test_scan_market_latest_report_period_scope_requests_current_period_catalog_only(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031"],
                "name": ["current_period_hit"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "current period positive guidance",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={
                "600031": {"forecast_announcement_date": "2026-04-18", "report_periods": ["20260331"]},
            },
        ) as build_catalog:
            scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                recent_event_scope="latest_report_period",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(
            build_catalog.call_args.kwargs.get("period_list_override"),
            ["20260331"],
        )

    def test_scan_market_latest_report_period_scope_does_not_fallback_when_catalog_empty(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600041", "600042"],
                "name": ["scope_empty_a", "scope_empty_b"],
                "total_mv": [52e8, 53e8],
                "latest_price": [10.5, 10.8],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "娑撴氨鍝楁０鍕杻",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                recent_event_scope="latest_report_period",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.evaluated_count, 0)
        self.assertEqual(len(run_result.selected), 0)

    def test_scan_market_low_depth_recent_event_candidate_prefilter_skips_obvious_weak_events(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600051", "600052"],
                "name": ["positive_event", "weak_event"],
                "total_mv": [52e8, 53e8],
                "latest_price": [10.5, 10.8],
            }
        )

        loaded_codes = []

        def _bundle_loader(code: str) -> dict:
            loaded_codes.append(code)
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={
                "600051": {
                    "forecast_announcement_date": "2026-04-18",
                    "forecast_summary": "业绩预增",
                    "net_profit_yoy": 35.0,
                },
                "600052": {
                    "forecast_announcement_date": "2026-04-18",
                    "forecast_summary": "业绩预减",
                    "revenue_yoy": -8.0,
                    "net_profit_yoy": -25.0,
                },
            },
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.evaluated_count, 1)
        self.assertEqual(len(run_result.selected), 1)
        self.assertEqual(run_result.selected[0].stock_code, "600051")
        self.assertEqual(loaded_codes, ["600051"])

    def test_scan_market_returns_phase_timing_metrics(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600061"],
                "name": ["timing_sample"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "earnings_quality": {
                    "score_total": 68.0,
                    "verdict": "good",
                    "growth_continuity_score": 16.0,
                    "profit_quality_score": 14.0,
                    "profitability_score": 11.0,
                    "disclosure_signal_score": 4.0,
                    "risk_flags": [],
                    "cycle_analysis": {"phase": "expanding"},
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={"600061": {"forecast_announcement_date": "2026-04-18", "forecast_summary": "业绩预增"}},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
                bundle_loader=_bundle_loader,
            )

        self.assertIn("fundamental_fetch", run_result.phase_timing_sec)
        self.assertIn("evaluate_candidate", run_result.phase_timing_sec)
        self.assertIn("capital_profile", run_result.phase_timing_sec)
        self.assertGreaterEqual(run_result.phase_timing_sec["fundamental_fetch"], 0.0)
        self.assertGreaterEqual(run_result.phase_timing_sec["evaluate_candidate"], 0.0)
        self.assertGreaterEqual(run_result.phase_timing_sec["capital_profile"], 0.0)

    def test_same_day_bundle_cache_overlay_refresh_marks_cache_source_without_refetch(self) -> None:
        adapter = Mock()
        adapter.get_fundamental_bundle.return_value = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 26.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_announcement_date": "2026-04-15",
                "forecast_summary": "old forecast",
            },
            "source_chain": ["adapter"],
        }

        first = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600031",
            stock_name="缂撳瓨鏇存柊鏍锋湰",
            total_market_cap=88e8,
            latest_price=12.3,
            adapter=adapter,
            recent_event_payload={
                "forecast_announcement_date": "2026-04-18",
                "forecast_summary": "latest forecast summary",
                "sources": ["stock_yjyg_em:20260331"],
            },
        )
        second = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600031",
            stock_name="缂撳瓨鏇存柊鏍锋湰",
            total_market_cap=88e8,
            latest_price=12.3,
            adapter=adapter,
            recent_event_payload={
                "forecast_announcement_date": "2026-04-18",
                "forecast_summary": "latest forecast summary",
                "quick_report_announcement_date": "2026-04-19",
                "quick_report_summary": "latest quick report",
                "sources": ["stock_yjkb_em:20260331"],
            },
        )

        self.assertEqual(adapter.get_fundamental_bundle.call_count, 1)
        self.assertEqual(first["cache_source"], "fresh_bundle_fetch")
        self.assertEqual(second["cache_source"], "bundle_cache_overlay_refresh")
        self.assertEqual(
            second["bundle_payload"]["earnings"]["quick_report_announcement_date"],
            "2026-04-19",
        )

    def test_cross_day_cache_reuse_when_recent_event_fingerprint_unchanged(self) -> None:
        recent_event_payload = {
            "forecast_announcement_date": "2026-04-18",
            "forecast_summary": "latest forecast summary",
            "quick_report_announcement_date": "2026-04-19",
            "quick_report_summary": "latest quick report",
            "sources": ["stock_yjyg_em:20260331", "stock_yjkb_em:20260331"],
        }
        self.db.upsert_signal_fundamental_snapshot(
            signal_type=SIGNAL_TYPE,
            snapshot_date="2026-04-18",
            code="600077",
            name="跨天复用样本",
            bundle_payload={
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 26.0, "roe": 9.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "latest forecast summary",
                    "quick_report_summary": "latest quick report",
                },
                "source_chain": ["adapter"],
            },
            quote_payload={
                "enabled_blocks": ["financial"],
                "scan_depth": "low",
                "recent_event_payload": dict(recent_event_payload),
                "recent_event_latest_announcement_date": "2026-04-19",
            },
        )

        adapter = Mock()
        adapter.get_fundamental_bundle.return_value = {
            "growth": {"revenue_yoy": 10.0, "net_profit_yoy": 15.0, "roe": 7.0},
            "earnings": {"financial_report": {"report_date": "2026-03-31"}},
            "source_chain": ["adapter"],
        }

        payload = load_or_fetch_signal_fundamental_snapshot(
            db=self.db,
            cache_signal_type=SIGNAL_TYPE,
            snapshot_date=date(2026, 4, 19),
            stock_code="600077",
            stock_name="跨天复用样本",
            total_market_cap=60e8,
            latest_price=10.2,
            adapter=adapter,
            recent_event_payload=recent_event_payload,
            scan_depth="low",
            required_blocks=("financial", "forecast", "quick_report"),
        )

        self.assertEqual(payload["cache_source"], "cross_day_cache")
        adapter.get_fundamental_bundle.assert_not_called()
        self.assertEqual(payload["bundle_payload"]["earnings"]["quick_report_announcement_date"], "2026-04-19")

    def test_scan_market_same_day_rerun_reuses_cached_capital_profile_within_ttl(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031"],
                "name": ["capital_cache_sample"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )
        bundle_payload = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "涓氱哗棰勫",
            },
            "source_chain": ["test"],
        }
        capital_profile = {
            "capital_consensus_score": 2,
            "capital_profile_score": 61.0,
            "capital_flow_score": 2,
            "relative_strength_score": 2,
            "liquidity_score": 2,
            "capital_profile_summary": "璧勯噾绋冲畾",
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ) as bundle_fetch, patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value=capital_profile,
        ) as build_capital, patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            first = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
            )
            second = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
            )

        self.assertEqual(bundle_fetch.call_count, 2)
        self.assertEqual(build_capital.call_count, 1)
        self.assertFalse(first.selected[0].metrics["capital_profile_cache_hit"])
        self.assertTrue(second.selected[0].metrics["capital_profile_cache_hit"])
        self.assertEqual(second.selected[0].metrics["cache_source"], "same_day_cache")

    def test_performance_report_includes_efficiency_summary_from_cache_metrics(self) -> None:
        self.db.upsert_signal_snapshot(
            signal_type=SIGNAL_TYPE,
            signal_date="2026-04-01",
            code="600099",
            name="efficiency_sample",
            criteria_payload={"signal_type": SIGNAL_TYPE, "criteria": {}},
            metrics_payload={
                "close": 10.0,
                "cache_source": "same_day_cache",
                "bundle_refreshed_at": "2026-04-01T09:35:00",
                "capital_profile_refreshed_at": "2026-04-01T09:36:00",
                "capital_profile_cache_hit": True,
            },
            cause_payload={"reason_summary": "cache observed"},
            history_payload={"previous_hit_count": 0},
        )
        self._seed_daily_bars(
            code="600099",
            rows=[(date(2026, 4, 2), 10.8, 10.0, 10.6)],
        )

        report = build_report(
            db=self.db,
            signal_type=SIGNAL_TYPE,
            profile_name=None,
            start_date="2026-04-01",
            end_date="2026-04-01",
            code=None,
            codes=None,
            limit=None,
            eval_windows=[1],
            neutral_band_pct=2.0,
            detail_limit=2,
        )

        self.assertEqual(report["efficiency_summary"]["cache_observed_rows"], 1)
        self.assertEqual(report["efficiency_summary"]["cache_hit_ratio_pct"], 100.0)
        self.assertEqual(report["efficiency_summary"]["fundamental_refresh_count"], 0)
        self.assertEqual(report["efficiency_summary"]["quote_capital_refresh_count"], 0)

    def test_recent_report_period_resolution_handles_incomplete_quarter(self) -> None:
        self.assertEqual(_latest_completed_quarter_end(date(2026, 4, 19)), date(2026, 3, 31))
        self.assertEqual(_latest_completed_quarter_end(date(2026, 1, 15)), date(2025, 12, 31))
        self.assertEqual(
            resolve_recent_report_periods(date(2026, 4, 19), count=3),
            ["20260331", "20251231", "20250930"],
        )

    def test_recent_event_catalog_report_period_count_tracks_lookback_window(self) -> None:
        fake_ak = types.SimpleNamespace(
            stock_yjyg_em=lambda date: pd.DataFrame(),
            stock_yjkb_em=lambda date: pd.DataFrame(),
        )
        with patch.dict(sys.modules, {"akshare": fake_ak}), patch(
            "scripts.select_earnings_surprise_candidates.resolve_recent_report_periods",
            return_value=[],
        ) as resolve_periods:
            build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 19),
                lookback_days=120,
            )

        self.assertEqual(resolve_periods.call_count, 1)
        self.assertEqual(resolve_periods.call_args.kwargs.get("count"), 4)

    def test_recent_event_catalog_period_override_limits_fetch_to_target_period(self) -> None:
        fetched_periods: list[str] = []

        def _fake_stock_yjyg_em(*, date: str) -> pd.DataFrame:
            fetched_periods.append(f"yjyg:{date}")
            return pd.DataFrame()

        def _fake_stock_yjkb_em(*, date: str) -> pd.DataFrame:
            fetched_periods.append(f"yjkb:{date}")
            return pd.DataFrame()

        def _fake_stock_yjbb_em(*, date: str) -> pd.DataFrame:
            fetched_periods.append(f"yjbb:{date}")
            return pd.DataFrame()

        fake_ak = types.SimpleNamespace(
            stock_yjyg_em=_fake_stock_yjyg_em,
            stock_yjkb_em=_fake_stock_yjkb_em,
            stock_yjbb_em=_fake_stock_yjbb_em,
        )
        cache_dir = Path(self._temp_dir.name) / "period_override_catalog_cache"

        with patch.dict(sys.modules, {"akshare": fake_ak}):
            build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 5, 7),
                lookback_days=120,
                cache_dir=cache_dir,
                force_refresh=True,
                period_list_override=["20260331"],
            )

        self.assertEqual(
            fetched_periods,
            ["yjyg:20260331", "yjkb:20260331", "yjbb:20260331"],
        )

    def test_recent_event_catalog_uses_disk_cache_for_repeated_same_snapshot(self) -> None:
        calls = {"yjyg": 0, "yjkb": 0}

        def _fake_stock_yjyg_em(*, date: str) -> pd.DataFrame:
            calls["yjyg"] += 1
            return pd.DataFrame(
                {
                    "股票代码": ["600301"],
                    "股票简称": ["cache_sample"],
                    "公告日期": ["2026-04-18"],
                    "预测指标": ["净利润"],
                    "业绩变动": ["业绩预增"],
                    "业绩变动原因": ["主营增长"],
                    "业绩变动幅度": [28.0],
                }
            )

        def _fake_stock_yjkb_em(*, date: str) -> pd.DataFrame:
            calls["yjkb"] += 1
            return pd.DataFrame(
                {
                    "股票代码": ["600301"],
                    "股票简称": ["cache_sample"],
                    "公告日期": ["2026-04-19"],
                    "营业收入-同比增长": [18.0],
                    "净利润-同比增长": [32.0],
                    "净资产收益率": [9.2],
                }
            )

        fake_ak = types.SimpleNamespace(
            stock_yjyg_em=_fake_stock_yjyg_em,
            stock_yjkb_em=_fake_stock_yjkb_em,
        )
        cache_dir = Path(self._temp_dir.name) / "recent_event_catalog_cache"
        with patch.dict(sys.modules, {"akshare": fake_ak}):
            first = build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 19),
                lookback_days=120,
                cache_dir=cache_dir,
            )
            first_calls = dict(calls)
            second = build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 19),
                lookback_days=120,
                cache_dir=cache_dir,
            )

        self.assertIn("600301", first)
        self.assertEqual(first, second)
        self.assertGreater(first_calls["yjyg"], 0)
        self.assertGreater(first_calls["yjkb"], 0)
        self.assertEqual(calls["yjyg"], first_calls["yjyg"])
        self.assertEqual(calls["yjkb"], first_calls["yjkb"])

    def test_recent_event_catalog_refreshes_same_snapshot_when_cache_too_old(self) -> None:
        calls = {"yjyg": 0, "yjkb": 0}

        def _fake_stock_yjyg_em(*, date: str) -> pd.DataFrame:
            calls["yjyg"] += 1
            return pd.DataFrame(
                {
                    "股票代码": ["600301"],
                    "股票简称": ["cache_sample"],
                    "公告日期": ["2026-04-18"],
                    "预测指标": ["净利润"],
                    "业绩变动": ["业绩预增"],
                    "业绩变动原因": ["主营增长"],
                    "业绩变动幅度": [28.0],
                }
            )

        def _fake_stock_yjkb_em(*, date: str) -> pd.DataFrame:
            calls["yjkb"] += 1
            return pd.DataFrame(
                {
                    "股票代码": ["600301"],
                    "股票简称": ["cache_sample"],
                    "公告日期": ["2026-04-19"],
                    "营业收入-同比增长": [18.0],
                    "净利润-同比增长": [32.0],
                    "净资产收益率": [9.2],
                }
            )

        fake_ak = types.SimpleNamespace(
            stock_yjyg_em=_fake_stock_yjyg_em,
            stock_yjkb_em=_fake_stock_yjkb_em,
        )
        cache_dir = Path(self._temp_dir.name) / "recent_event_catalog_refresh_cache"
        with patch.dict(sys.modules, {"akshare": fake_ak}):
            first = build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 19),
                lookback_days=120,
                cache_dir=cache_dir,
            )
            first_calls = dict(calls)
            cache_file = cache_dir / "lookback_120.json"
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            payload["refreshed_at"] = (
                datetime.now() - timedelta(hours=1)
            ).isoformat(timespec="seconds")
            cache_file.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            second = build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 19),
                lookback_days=120,
                cache_dir=cache_dir,
                max_same_day_cache_age_seconds=60,
            )

        self.assertIn("600301", first)
        self.assertEqual(first, second)
        self.assertGreater(calls["yjyg"], first_calls["yjyg"])
        self.assertGreater(calls["yjkb"], first_calls["yjkb"])

    def test_recent_event_catalog_includes_actual_report_announcements(self) -> None:
        calls = {"yjbb": 0}

        def _empty_frame(*args, **kwargs) -> pd.DataFrame:
            return pd.DataFrame()

        def _fake_stock_yjbb_em(*, date: str) -> pd.DataFrame:
            calls["yjbb"] += 1
            return pd.DataFrame(
                {
                    "股票代码": ["002384"],
                    "股票简称": ["东山精密"],
                    "营业总收入-营业总收入": [131.38e8],
                    "营业总收入-同比增长": [52.72],
                    "净利润-净利润": [11.1e8],
                    "净利润-同比增长": [143.47],
                    "净资产收益率": [6.62],
                    "最新公告日期": ["2026-04-27"],
                }
            )

        fake_ak = types.SimpleNamespace(
            stock_yjyg_em=_empty_frame,
            stock_yjkb_em=_empty_frame,
            stock_yjbb_em=_fake_stock_yjbb_em,
        )
        cache_dir = Path(self._temp_dir.name) / "actual_report_event_cache"

        with patch.dict(sys.modules, {"akshare": fake_ak}):
            catalog = build_recent_earnings_event_catalog(
                snapshot_date=date(2026, 4, 27),
                lookback_days=120,
                cache_dir=cache_dir,
                force_refresh=True,
            )

        self.assertIn("002384", catalog)
        payload = catalog["002384"]
        self.assertEqual(payload["report_announcement_date"], "2026-04-27")
        self.assertEqual(payload["report_date"], "2026-03-31")
        self.assertEqual(payload["revenue_yoy"], 52.72)
        self.assertEqual(payload["net_profit_yoy"], 143.47)
        self.assertIn("stock_yjbb_em:20260331", payload["sources"])
        self.assertGreater(calls["yjbb"], 0)

    def test_actual_report_overlay_supersedes_stale_forecast_event(self) -> None:
        merged = apply_recent_earnings_event_overlay(
            {
                "growth": {"revenue_yoy": 9.12, "net_profit_yoy": 22.43, "roe": 6.62},
                "earnings": {
                    "financial_report": {"report_date": "2025-12-31"},
                    "forecast_announcement_date": "2026-04-08",
                    "forecast_summary": "old forecast",
                    "quick_report_announcement_date": "2026-04-08",
                    "quick_report_summary": "old quick report",
                },
                "source_chain": ["adapter"],
            },
            {
                "report_announcement_date": "2026-04-27",
                "report_date": "2026-03-31",
                "report_summary": "正式财报披露，营收增长52.72%，净利润增长143.47%",
                "revenue_yoy": 52.72,
                "net_profit_yoy": 143.47,
                "roe": 6.62,
                "revenue": 131.38e8,
                "net_profit_parent": 11.1e8,
                "sources": ["stock_yjbb_em:20260331"],
            },
        )

        self.assertNotIn("forecast_announcement_date", merged["earnings"])
        self.assertNotIn("quick_report_announcement_date", merged["earnings"])
        self.assertEqual(merged["earnings"]["report_announcement_date"], "2026-04-27")
        self.assertEqual(merged["earnings"]["financial_report"]["report_date"], "2026-03-31")
        self.assertEqual(merged["growth"]["revenue_yoy"], 52.72)

        evaluation = evaluate_earnings_surprise_candidate(
            stock_code="002384",
            stock_name="东山精密",
            bundle_payload=merged,
            criteria=EarningsSurpriseCriteria(),
            total_market_cap=500e8,
            latest_price=32.0,
            snapshot_date=date(2026, 4, 27),
            db=self.db,
        )

        self.assertTrue(evaluation.passed)
        self.assertEqual(evaluation.metrics["event_date"], "2026-04-27")
        self.assertTrue(evaluation.metrics["growth_signal"])

    def test_overlay_infers_actual_report_when_financial_block_has_current_period(self) -> None:
        merged = apply_recent_earnings_event_overlay(
            {
                "growth": {"revenue_yoy": 52.72, "net_profit_yoy": 143.47, "roe": 6.62},
                "earnings": {
                    "financial_report": {
                        "report_date": "2026-03-31",
                        "revenue": 131.38e8,
                        "net_profit_parent": 11.1e8,
                        "roe": 6.62,
                    },
                    "forecast_announcement_date": "2026-04-08",
                    "forecast_summary": "old forecast",
                },
                "source_chain": ["adapter"],
            },
            {
                "forecast_announcement_date": "2026-04-08",
                "forecast_summary": "forecast for current quarter",
                "net_profit_yoy": 22.43,
                "sources": ["stock_yjyg_em:20260331"],
                "report_periods": ["20260331"],
            },
            report_announcement_fallback_date=date(2026, 4, 27),
        )

        self.assertEqual(merged["earnings"]["report_announcement_date"], "2026-04-27")
        self.assertEqual(merged["earnings"]["financial_report"]["report_date"], "2026-03-31")
        self.assertEqual(merged["growth"]["revenue_yoy"], 52.72)
        self.assertEqual(merged["growth"]["net_profit_yoy"], 143.47)
        self.assertNotIn("forecast_announcement_date", merged["earnings"])

    def test_non_default_profiles_use_profile_specific_signal_type(self) -> None:
        self.assertEqual(resolve_signal_type_for_profile("balanced"), SIGNAL_TYPE)
        self.assertEqual(resolve_signal_type_for_profile("strict"), "earnings_surprise_strict")
        self.assertEqual(resolve_signal_type_for_profile("loose"), "earnings_surprise_relaxed")

    def test_scan_market_high_depth_enriches_full_blocks_only_for_near_pass_candidates(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600401"],
                "name": ["high_depth_sample"],
                "total_mv": [45e8],
                "latest_price": [12.1],
            }
        )
        bundle_payload = {
            "growth": {"revenue_yoy": 22.0, "net_profit_yoy": 35.0, "roe": 10.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "业绩预增",
                "quick_report_summary": "业绩快报向好",
            },
            "source_chain": ["test"],
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ) as bundle_fetch, patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="high",
            )

        self.assertEqual(len(run_result.selected), 1)
        self.assertEqual(bundle_fetch.call_count, 2)
        self.assertEqual(
            bundle_fetch.call_args_list[0].kwargs["enabled_blocks"],
            ("financial", "forecast", "quick_report"),
        )
        self.assertEqual(
            bundle_fetch.call_args_list[1].kwargs["enabled_blocks"],
            ("financial", "forecast", "quick_report", "dividend", "institution", "top10"),
        )

    def test_scan_market_prefers_spot_enriched_universe(self) -> None:
        snapshot_date = date(2026, 4, 22)
        universe_df = pd.DataFrame(
            {
                "code": ["600031"],
                "name": ["spot_first_case"],
                "total_mv": [52e8],
                "latest_price": [10.5],
                "listed_days": [900],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.KlineSelectorService.get_spot_enriched_a_share_universe",
            return_value=universe_df.copy(),
        ) as spot_mock, patch(
            "scripts.select_earnings_surprise_candidates.KlineSelectorService.get_a_share_universe",
            side_effect=AssertionError("generic universe should not be used"),
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ), patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=snapshot_date,
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=None,
                limit=None,
                max_workers=1,
                scan_depth="high",
                universe_provider=None,
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.universe_size, 1)
        self.assertEqual(spot_mock.call_args.kwargs["as_of_date"], snapshot_date)

    def test_scan_market_single_worker_uses_non_autocommit_snapshot_upserts(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600402"],
                "name": ["batch_write_sample"],
                "total_mv": [42e8],
                "latest_price": [11.4],
            }
        )
        bundle_payload = {
            "growth": {"revenue_yoy": 20.0, "net_profit_yoy": 30.0, "roe": 9.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "业绩预增",
            },
            "source_chain": ["test"],
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ), patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ), patch.object(
            self.db,
            "upsert_signal_fundamental_snapshot",
            wraps=self.db.upsert_signal_fundamental_snapshot,
        ) as upsert_mock:
            scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                scan_depth="low",
            )

        self.assertTrue(upsert_mock.call_count >= 1)
        self.assertTrue(any(call.kwargs.get("auto_commit") is False for call in upsert_mock.call_args_list))

    def test_scan_market_uses_capital_profile_as_sort_tiebreaker(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031", "600032"],
                "name": ["璧勯噾鏇村己", "璧勯噾杈冨急"],
                "total_mv": [52e8, 52e8],
                "latest_price": [10.5, 10.5],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 16.0, "net_profit_yoy": 30.0, "roe": 12.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 1800.0},
                    "forecast_summary": "涓氱哗棰勫",
                },
                "source_chain": ["test"],
            }

        capital_profiles = {
            "600031": {
                "capital_consensus_score": 3,
                "capital_profile_score": 82.0,
                "capital_flow_score": 3,
                "relative_strength_score": 2,
                "liquidity_score": 2,
                "capital_profile_summary": "资金更强",
            },
            "600032": {
                "capital_consensus_score": 1,
                "capital_profile_score": 38.0,
                "capital_flow_score": 1,
                "relative_strength_score": 1,
                "liquidity_score": 1,
                "capital_profile_summary": "资金一般",
            },
        }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            side_effect=lambda stock_code, **kwargs: dict(capital_profiles[stock_code]),
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(len(run_result.selected), 2)
        selected_df = build_selected_dataframe(run_result.selected)
        self.assertEqual(selected_df.iloc[0]["code"], "600031")
        self.assertEqual(selected_df.iloc[0]["capital_consensus_score"], 3)
        self.assertEqual(selected_df.iloc[1]["capital_consensus_score"], 1)

    def test_build_selected_dataframe_prioritizes_fast_review_focus_gate(self) -> None:
        weaker_focus = EarningsSurpriseEvaluation(
            stock_code="600101",
            stock_name="score_only",
            passed=True,
            total_market_cap=45e8,
            metrics={
                "earnings_strategy_score": 95.0,
                "earnings_financial_series_continuity_score": 18.0,
                "earnings_surprise_history_score": 10.0,
                "earnings_post_event_3d_return_pct": 5.0,
                "capital_consensus_score": 1,
                "relative_strength_score": 0,
                "capital_profile_score": 5.0,
                "signal_score": 5.0,
                "earnings_quality_score": 49.0,
                "net_profit_yoy": 80.0,
                "revenue_yoy": 30.0,
                "fast_review_focus_gate_passed": False,
                "fast_review_focus_gate_reason": "earnings_quality_score_below_50",
            },
        )
        stronger_focus = EarningsSurpriseEvaluation(
            stock_code="600102",
            stock_name="focus_ready",
            passed=True,
            total_market_cap=46e8,
            metrics={
                "earnings_strategy_score": 75.0,
                "earnings_financial_series_continuity_score": 14.0,
                "earnings_surprise_history_score": 8.0,
                "earnings_post_event_3d_return_pct": 2.0,
                "capital_consensus_score": 1,
                "relative_strength_score": 1,
                "capital_profile_score": 12.0,
                "signal_score": 4.0,
                "earnings_quality_score": 55.0,
                "earnings_quality_cycle_phase": "reaccelerating",
                "net_profit_yoy": 120.0,
                "revenue_yoy": 35.0,
                "fast_review_focus_gate_passed": True,
                "fast_review_focus_gate_reason": "passed",
            },
        )

        selected_df = build_selected_dataframe([weaker_focus, stronger_focus])

        self.assertEqual(selected_df.iloc[0]["code"], "600102")
        self.assertTrue(bool(selected_df.iloc[0]["fast_review_focus_gate_passed"]))
        self.assertEqual(selected_df.iloc[0]["fast_review_focus_gate_reason"], "passed")
        self.assertEqual(selected_df.iloc[1]["code"], "600101")
        self.assertFalse(bool(selected_df.iloc[1]["fast_review_focus_gate_passed"]))

    def test_scan_market_can_resume_from_checkpoint(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600101", "600102", "600103"],
                "name": ["resume_a", "resume_b", "resume_c"],
                "total_mv": [30e8, 31e8, 32e8],
                "latest_price": [10.0, 10.2, 10.4],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": ["test"],
            }

        checkpoint_path = os.path.join(self._temp_dir.name, "earnings_resume_checkpoint.json")

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            with self.assertRaisesRegex(RuntimeError, "stop after first checkpoint"):
                scan_market(
                    criteria=EarningsSurpriseCriteria(),
                    snapshot_date=date(2026, 4, 19),
                    signal_type=SIGNAL_TYPE,
                    history_lookback_days=365,
                    event_lookback_days=120,
                    db=self.db,
                    limit=None,
                    max_workers=1,
                    universe_provider=lambda: universe_df.copy(),
                    bundle_loader=_bundle_loader,
                    checkpoint_path=checkpoint_path,
                    checkpoint_every=1,
                    on_evaluation=lambda evaluation, completed, total: (
                        (_ for _ in ()).throw(RuntimeError("stop after first checkpoint"))
                        if completed == 1
                        else None
                    ),
                )

            with open(checkpoint_path, "r", encoding="utf-8") as fh:
                checkpoint_payload = json.load(fh)
            self.assertEqual(checkpoint_payload["processed_codes"], ["600101"])

            resumed = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                bundle_loader=_bundle_loader,
                checkpoint_path=checkpoint_path,
                checkpoint_every=1,
                resume=True,
            )

        self.assertEqual(resumed.evaluated_count, 3)
        self.assertEqual(
            {item.stock_code for item in resumed.selected + resumed.failed},
            {"600101", "600102", "600103"},
        )

    def test_scan_market_resume_restores_cache_efficiency_counters(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600111", "600112"],
                "name": ["resume_cache_a", "resume_cache_b"],
                "total_mv": [30e8, 31e8],
                "latest_price": [10.0, 10.2],
            }
        )
        checkpoint_path = os.path.join(self._temp_dir.name, "earnings_resume_cache_checkpoint.json")
        bundle_payload = {
            "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
            "earnings": {
                "financial_report": {"report_date": "2026-03-31"},
                "forecast_summary": "业绩预增",
            },
            "earnings_quality": {
                "score_total": 68.0,
                "verdict": "good",
                "growth_continuity_score": 16.0,
                "profit_quality_score": 14.0,
                "profitability_score": 11.0,
                "disclosure_signal_score": 4.0,
                "risk_flags": [],
                "cycle_analysis": {"phase": "expanding"},
            },
            "source_chain": ["test"],
        }

        with patch(
            "data_provider.fundamental_adapter.AkshareFundamentalAdapter.get_fundamental_bundle",
            return_value=bundle_payload,
        ), patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            with self.assertRaisesRegex(RuntimeError, "stop after first checkpoint"):
                scan_market(
                    criteria=EarningsSurpriseCriteria(),
                    snapshot_date=date(2026, 4, 19),
                    signal_type=SIGNAL_TYPE,
                    history_lookback_days=365,
                    event_lookback_days=120,
                    db=self.db,
                    limit=None,
                    max_workers=1,
                    universe_provider=lambda: universe_df.copy(),
                    checkpoint_path=checkpoint_path,
                    checkpoint_every=1,
                    on_evaluation=lambda _evaluation, completed, _total: (
                        (_ for _ in ()).throw(RuntimeError("stop after first checkpoint"))
                        if completed == 1
                        else None
                    ),
                )

            with open(checkpoint_path, "r", encoding="utf-8") as fh:
                checkpoint_payload = json.load(fh)
            self.assertEqual(checkpoint_payload["fundamental_refresh_count"], 1)
            self.assertEqual(checkpoint_payload["quote_capital_refresh_count"], 1)
            self.assertEqual(checkpoint_payload["bundle_cache_hit_count"], 0)
            self.assertEqual(checkpoint_payload["capital_profile_cache_hit_count"], 0)

            resumed = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                checkpoint_path=checkpoint_path,
                checkpoint_every=1,
                resume=True,
            )

        self.assertEqual(resumed.evaluated_count, 2)
        self.assertEqual(resumed.fundamental_refresh_count, 2)
        self.assertEqual(resumed.quote_capital_refresh_count, 2)
        self.assertEqual(resumed.bundle_cache_hit_count, 0)
        self.assertEqual(resumed.capital_profile_cache_hit_count, 0)

    def test_markdown_report_includes_cache_efficiency_summary(self) -> None:
        run_result = EarningsSurpriseRunResult(
            criteria=EarningsSurpriseCriteria(),
            universe_size=3,
            evaluated_count=2,
            skipped_market_cap_count=1,
            skipped_duplicate_event_count=0,
            selected=[],
            failed=[],
            bundle_cache_hit_count=4,
            fundamental_refresh_count=2,
            quote_capital_refresh_count=3,
            capital_profile_cache_hit_count=5,
            elapsed_seconds=12.345,
            phase_timing_sec={
                "fundamental_fetch": 4.321,
                "evaluate_candidate": 2.222,
                "capital_profile": 1.111,
            },
        )
        selected_df = pd.DataFrame(
            [
                {
                    "code": "600123",
                    "name": "report_sample",
                    "total_market_cap_yi": 52.5,
                    "event_date": "2026-03-31",
                    "report_date": "2026-03-31",
                    "revenue_yoy": 18.0,
                    "net_profit_yoy": 36.0,
                    "roe": 11.0,
                    "earnings_strategy_score": 64.0,
                    "earnings_strategy_gate_status": "passed_strategy_score",
                    "earnings_quality_verdict": "good",
                    "earnings_quality_score": 72.0,
                    "reason_summary": "cache friendly candidate",
                    "latest_previous_hit_date": None,
                    "previous_hit_count": 0,
                }
            ]
        )

        markdown = build_markdown_report(
            run_result,
            selected_df,
            "2026-04-19 10:00:00",
            snapshot_date=date(2026, 4, 19),
            signal_type=SIGNAL_TYPE,
        )

        self.assertIn("- Same-day bundle cache hits: 4", markdown)
        self.assertIn("- Fundamental refresh count: 2", markdown)
        self.assertIn("- Quote/capital refresh count: 3", markdown)
        self.assertIn("- Capital profile cache hits: 5", markdown)
        self.assertIn("- Elapsed seconds: 12.345", markdown)
        self.assertIn("- Phase timing (fundamental_fetch): 4.321s", markdown)
        self.assertIn("- Phase timing (evaluate_candidate): 2.222s", markdown)
        self.assertIn("- Phase timing (capital_profile): 1.111s", markdown)

    def test_markdown_report_uses_readable_chinese_headers(self) -> None:
        run_result = EarningsSurpriseRunResult(
            criteria=EarningsSurpriseCriteria(),
            universe_size=1,
            evaluated_count=1,
            skipped_market_cap_count=0,
            skipped_duplicate_event_count=0,
            selected=[],
            failed=[],
        )

        markdown = build_markdown_report(
            run_result,
            pd.DataFrame(),
            "2026-04-22 14:00:00",
            snapshot_date=date(2026, 4, 22),
            signal_type=SIGNAL_TYPE,
        )

        self.assertIn("# 业绩超预期代理信号结果", markdown)
        self.assertIn("## 当前规则", markdown)
        self.assertIn("## 命中结果", markdown)

    def test_enrich_selected_market_expectation_reference_populates_review_fields(self) -> None:
        evaluation = EarningsSurpriseEvaluation(
            stock_code="300502",
            stock_name="新易盛",
            passed=True,
            metrics={
                "report_date": "2026-03-31",
                "actual_eps": 18.8,
                "reason_summary": "earnings candidate",
            },
        )

        with patch(
            "scripts.select_earnings_surprise_candidates.AkshareFundamentalAdapter.get_market_expectation_snapshot",
            return_value={
                "status": "available",
                "source": "stock_profit_forecast_ths",
                "forecast_year": "2026",
                "institution_count": 19,
                "eps_min": 12.59,
                "eps_mean": 17.54,
                "eps_max": 27.18,
                "industry_avg_eps": 2.86,
                "summary": "2026年EPS一致预期 17.54 元（19家机构；区间 12.59-27.18；行业均值 2.86）",
            },
        ):
            enrich_selected_market_expectation_reference([evaluation], snapshot_date=date(2026, 4, 28))

        self.assertEqual(evaluation.metrics["market_expectation_status"], "available")
        self.assertEqual(evaluation.metrics["market_expectation_source"], "stock_profit_forecast_ths")
        self.assertEqual(evaluation.metrics["market_expectation_year"], "2026")
        self.assertEqual(evaluation.metrics["market_expectation_institution_count"], 19)
        self.assertAlmostEqual(float(evaluation.metrics["market_expectation_eps_mean"]), 17.54, places=2)
        self.assertEqual(evaluation.metrics["market_expectation_reference_label"], "beat_ref")
        self.assertEqual(evaluation.metrics["market_expectation_reference_basis"], "actual_eps_vs_consensus_eps")
        self.assertGreater(float(evaluation.metrics["market_expectation_reference_delta_pct"]), 5.0)
        self.assertIn("2026年EPS一致预期 17.54 元", evaluation.metrics["market_expectation_summary"])

        selected_df = build_selected_dataframe([evaluation])
        self.assertEqual(selected_df.iloc[0]["market_expectation_status"], "available")
        self.assertEqual(selected_df.iloc[0]["market_expectation_year"], "2026")
        self.assertEqual(selected_df.iloc[0]["market_expectation_institution_count"], 19)
        self.assertEqual(selected_df.iloc[0]["market_expectation_reference_label"], "beat_ref")
        self.assertIn("2026年EPS一致预期 17.54 元", selected_df.iloc[0]["market_expectation_summary"])

    def test_enrich_selected_market_expectation_reference_marks_unavailable_when_missing(self) -> None:
        evaluation = EarningsSurpriseEvaluation(
            stock_code="600001",
            stock_name="sample",
            passed=True,
            metrics={"report_date": "2026-03-31"},
        )

        with patch(
            "scripts.select_earnings_surprise_candidates.AkshareFundamentalAdapter.get_market_expectation_snapshot",
            return_value={},
        ):
            enrich_selected_market_expectation_reference([evaluation], snapshot_date=date(2026, 4, 28))

        self.assertEqual(evaluation.metrics["market_expectation_status"], "unavailable")
        self.assertIsNone(evaluation.metrics["market_expectation_summary"])
        selected_df = build_selected_dataframe([evaluation])
        self.assertEqual(selected_df.iloc[0]["market_expectation_status"], "unavailable")

    def test_enrich_selected_market_expectation_reference_can_skip_non_priority_fast_review_rows(self) -> None:
        stronger = EarningsSurpriseEvaluation(
            stock_code="300502",
            stock_name="新易盛",
            passed=True,
            metrics={
                "report_date": "2026-03-31",
                "actual_eps": 18.8,
                "earnings_strategy_score": 91.0,
                "earnings_financial_series_continuity_score": 8.0,
                "reason_summary": "stronger earnings candidate",
            },
        )
        weaker = EarningsSurpriseEvaluation(
            stock_code="600001",
            stock_name="sample",
            passed=True,
            metrics={
                "report_date": "2026-03-31",
                "actual_eps": 1.2,
                "earnings_strategy_score": 58.0,
                "earnings_financial_series_continuity_score": 2.0,
                "reason_summary": "weaker earnings candidate",
            },
        )

        with patch(
            "scripts.select_earnings_surprise_candidates.AkshareFundamentalAdapter.get_market_expectation_snapshot",
            return_value={
                "status": "available",
                "source": "stock_profit_forecast_ths",
                "forecast_year": "2026",
                "institution_count": 19,
                "eps_min": 12.59,
                "eps_mean": 17.54,
                "eps_max": 27.18,
                "industry_avg_eps": 2.86,
                "summary": "2026年EPS一致预期 17.54 元（19家机构；区间 12.59-27.18；行业均值 2.86）",
            },
        ) as expectation_fetch:
            enrich_selected_market_expectation_reference(
                [weaker, stronger],
                snapshot_date=date(2026, 4, 28),
                limit=1,
            )

        self.assertEqual(expectation_fetch.call_count, 1)
        self.assertEqual(stronger.metrics["market_expectation_status"], "available")
        self.assertEqual(weaker.metrics["market_expectation_status"], "skipped_fast_review")
        self.assertIsNone(weaker.metrics["market_expectation_summary"])

    def test_scan_market_low_depth_fast_review_only_full_refreshes_priority_capital_profiles(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600031", "600032"],
                "name": ["priority_full_refresh", "lightweight_only"],
                "total_mv": [52e8, 52e8],
                "latest_price": [10.5, 10.5],
            }
        )

        def _bundle_loader(code: str) -> dict:
            if code == "600031":
                return {
                    "growth": {"revenue_yoy": 28.0, "net_profit_yoy": 52.0, "roe": 15.0},
                    "earnings": {
                        "financial_report": {"report_date": "2026-03-31", "revenue": 1800.0},
                        "forecast_summary": "业绩预增",
                    },
                    "source_chain": ["test"],
                }
            return {
                "growth": {"revenue_yoy": 11.0, "net_profit_yoy": 21.0, "roe": 8.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 900.0},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": ["test"],
            }

        capital_profile_calls: list[tuple[str, dict]] = []

        def _build_capital_profile(stock_code: str, **kwargs):
            capital_profile_calls.append((stock_code, dict(kwargs)))
            if kwargs.get("capital_flow_context"):
                return {
                    "capital_consensus_score": 0,
                    "capital_profile_score": 12.0 if stock_code == "600031" else 8.0,
                    "capital_flow_score": 0,
                    "relative_strength_score": 1,
                    "liquidity_score": 1,
                    "capital_flow_status": "skipped_fast_review",
                    "capital_profile_summary": f"{stock_code} lightweight",
                }
            return {
                "capital_consensus_score": 3,
                "capital_profile_score": 71.0,
                "capital_flow_score": 3,
                "relative_strength_score": 2,
                "liquidity_score": 2,
                "capital_flow_status": "available",
                "capital_profile_summary": f"{stock_code} full",
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            side_effect=_build_capital_profile,
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=None,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                bundle_loader=_bundle_loader,
                scan_depth="low",
                priority_enrichment_top_n=1,
            )

        self.assertEqual(len(run_result.selected), 2)
        self.assertEqual(len(capital_profile_calls), 3)
        lightweight_calls = [item for item in capital_profile_calls if item[1].get("capital_flow_context")]
        full_calls = [item for item in capital_profile_calls if not item[1].get("capital_flow_context")]
        self.assertEqual(len(lightweight_calls), 2)
        self.assertEqual(len(full_calls), 1)
        self.assertEqual(full_calls[0][0], "600031")

        selected_by_code = {item.stock_code: item for item in run_result.selected}
        self.assertEqual(selected_by_code["600031"].metrics["capital_profile_summary"], "600031 full")
        self.assertEqual(selected_by_code["600031"].metrics["capital_profile_mode"], "full_priority_refresh")
        self.assertEqual(selected_by_code["600032"].metrics["capital_profile_summary"], "600032 lightweight")
        self.assertEqual(selected_by_code["600032"].metrics["capital_profile_mode"], "lightweight_fast_review")

    def test_scan_market_failed_candidate_does_not_require_capital_profile_mode(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600041"],
                "name": ["failed_candidate"],
                "total_mv": [52e8],
                "latest_price": [10.5],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": -8.0, "net_profit_yoy": -25.0, "roe": -2.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31", "revenue": 900.0},
                    "forecast_summary": "业绩预减",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            side_effect=AssertionError("capital profile should not run for failed candidate"),
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=None,
                limit=None,
                max_workers=1,
                universe_provider=lambda: universe_df.copy(),
                bundle_loader=_bundle_loader,
                scan_depth="low",
            )

        self.assertEqual(len(run_result.selected), 0)
        self.assertEqual(len(run_result.failed), 1)

    def test_markdown_report_includes_market_expectation_reference_section(self) -> None:
        run_result = EarningsSurpriseRunResult(
            criteria=EarningsSurpriseCriteria(),
            universe_size=1,
            evaluated_count=1,
            skipped_market_cap_count=0,
            skipped_duplicate_event_count=0,
            selected=[],
            failed=[],
        )
        selected_df = pd.DataFrame(
            [
                {
                    "code": "300502",
                    "name": "新易盛",
                    "total_market_cap_yi": 520.0,
                    "event_date": "2026-04-24",
                    "report_date": "2026-03-31",
                    "revenue_yoy": 105.7,
                    "net_profit_yoy": 76.8,
                    "roe": 14.5,
                    "earnings_strategy_score": 91.8,
                    "earnings_strategy_gate_status": "passed_strategy_score",
                    "earnings_quality_verdict": "strong",
                    "earnings_quality_score": 82.0,
                    "reason_summary": "earnings candidate",
                    "latest_previous_hit_date": None,
                    "previous_hit_count": 0,
                    "market_expectation_status": "available",
                    "market_expectation_summary": "2026年EPS一致预期 17.54 元（19家机构；区间 12.59-27.18；行业均值 2.86）",
                }
            ]
        )

        markdown = build_markdown_report(
            run_result,
            selected_df,
            "2026-04-28 15:00:00",
            snapshot_date=date(2026, 4, 28),
            signal_type=SIGNAL_TYPE,
        )

        self.assertIn("## 市场预期参考", markdown)
        self.assertIn("2026年EPS一致预期 17.54 元", markdown)

    def test_scan_market_supports_universe_shards(self) -> None:
        universe_df = pd.DataFrame(
            {
                "code": ["600201", "600202", "600203", "600204"],
                "name": ["shard_a", "shard_b", "shard_c", "shard_d"],
                "total_mv": [30e8, 31e8, 32e8, 33e8],
                "latest_price": [10.0, 10.1, 10.2, 10.3],
            }
        )

        def _bundle_loader(_code: str) -> dict:
            return {
                "growth": {"revenue_yoy": 18.0, "net_profit_yoy": 36.0, "roe": 11.0},
                "earnings": {
                    "financial_report": {"report_date": "2026-03-31"},
                    "forecast_summary": "业绩预增",
                },
                "source_chain": ["test"],
            }

        with patch(
            "scripts.select_earnings_surprise_candidates.CapitalProfileService.build_stock_profile",
            return_value={"capital_consensus_score": 2, "capital_profile_score": 61.0},
        ), patch(
            "scripts.select_earnings_surprise_candidates.build_recent_earnings_event_catalog",
            return_value={},
        ):
            run_result = scan_market(
                criteria=EarningsSurpriseCriteria(),
                snapshot_date=date(2026, 4, 19),
                signal_type=SIGNAL_TYPE,
                history_lookback_days=365,
                event_lookback_days=120,
                db=self.db,
                limit=None,
                max_workers=1,
                shard_count=2,
                shard_index=1,
                universe_provider=lambda: universe_df.copy(),
                bundle_loader=_bundle_loader,
            )

        self.assertEqual(run_result.universe_codes, ["600202", "600204"])
        self.assertEqual([item.stock_code for item in run_result.selected], ["600202", "600204"])


if __name__ == "__main__":
    unittest.main()
