from api.v1.endpoints.workbench import _resample


def test_resample_uses_last_trading_date_and_aggregates_ohlcv():
    bars = [
        {"date": "2026-11-30", "open": 10.0, "high": 10.8, "low": 9.8, "close": 10.5, "volume": 100.0},
        {"date": "2026-12-01", "open": 10.6, "high": 11.2, "low": 10.2, "close": 11.0, "volume": 200.0},
        {"date": "2026-12-02", "open": 11.1, "high": 11.5, "low": 10.9, "close": 11.3, "volume": 150.0},
    ]

    weekly = _resample(bars, "weekly")
    assert weekly == [
        {
            "date": "2026-12-02",
            "open": 10.0,
            "high": 11.5,
            "low": 9.8,
            "close": 11.3,
            "volume": 450.0,
        }
    ]

    monthly = _resample(bars, "monthly")
    assert [bar["date"] for bar in monthly] == ["2026-11-30", "2026-12-02"]
