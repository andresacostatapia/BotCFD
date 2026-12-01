"""Pruebas de los datos del gráfico de velas (MetaTrader5 simulado)."""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

import bot_common
import chart_data
import mt5_connector
from tests.fake_mt5 import FakeMT5, _epoch_seconds


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, synthetic_ohlc: pd.DataFrame) -> FakeMT5:
    fake = FakeMT5(synthetic_ohlc)
    monkeypatch.setattr(mt5_connector, "mt5", fake)
    monkeypatch.setattr(mt5_connector, "_connected", False)
    monkeypatch.setattr(mt5_connector.time, "sleep", lambda s: None)
    mt5_connector.connect_mt5_with_retry(max_retries=1, require_demo=True)
    return fake


def test_bar_index() -> None:
    times = pd.Series(pd.date_range("2026-01-01", periods=5, freq="h"))
    assert chart_data.bar_index(times, "2026-01-01 00:00") == 0
    assert chart_data.bar_index(times, "2026-01-01 02:30") == 2
    assert chart_data.bar_index(times, "2025-12-31 23:00") is None
    assert chart_data.bar_index(times, "no es fecha") is None


def test_load_chart_data_with_backtest_and_real_trades(fake: FakeMT5) -> None:
    cfg = {**bot_common.DEFAULT_CONFIG, "symbol": "EURUSD", "timeframe": "H1"}
    evolved = {"accepted": True, "params": {"lookback": 20, "trend": 50, "sl_mult": 1.5, "tp_mult": 2.0}}
    # una operación real del bot dentro de las últimas velas
    t_open = int(_epoch_seconds(fake.df["time"].iloc[-30:-29])[0])
    for entry, ts, price, profit in ((0, t_open, 1.10, 0.0), (1, t_open + 7200, 1.102, 12.5)):
        fake.deals.append(SimpleNamespace(position_id=77, magic=cfg["magic"], entry=entry, type=0,
                                          symbol="EURUSD", volume=0.1, price=price, time=ts,
                                          profit=profit, commission=0.0, swap=0.0))
    data = chart_data.load_chart_data(mt5_connector, cfg, evolved, bars=300)
    assert data["ok"] and len(data["times"]) == 300 == len(data["close"])
    assert data["strategy"] == "ruptura" and data["params_accepted"]
    assert set(data["lines"]) == {"Tendencia SMA 50", "Máximo 20", "Mínimo 20"}
    assert all(len(v) == 300 for v in data["lines"].values())
    assert data["backtest"] and all(0 <= t["entry_idx"] < 300 for t in data["backtest"])
    assert data["summary"]["trades"] == len(data["backtest"])
    real = data["real"]
    assert len(real) == 1 and real[0]["side"] == 1 and real[0]["pnl"] == 12.5
    assert real[0]["exit_idx"] - real[0]["entry_idx"] == 2


def test_load_chart_without_params(fake: FakeMT5) -> None:
    cfg = {**bot_common.DEFAULT_CONFIG, "symbol": "EURUSD"}
    data = chart_data.load_chart_data(mt5_connector, cfg, None, bars=100)
    assert data["ok"] and data["strategy"] is None and data["backtest"] == [] and data["lines"] == {}
    assert len(data["times"]) == 100
