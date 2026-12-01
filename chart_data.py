"""
chart_data.py
=============
Datos para el gráfico de velas de un símbolo: velas cerradas, líneas de la
estrategia, operaciones que habría hecho el backtest con los parámetros actuales y
operaciones REALES del bot, todo alineado por vela.

``load_chart_data`` recibe el módulo ``mt5_connector`` ya conectado (se puede probar
con un MetaTrader5 simulado) y devuelve solo tipos simples (listas, dicts).
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from strategy_evolver import (
    IndicatorCache, asset_config, backtest, indicator_lines, strategy_of, warmup_bars,
)


def _clean(values: Any) -> list[float | None]:
    return [None if v is None or not math.isfinite(float(v)) else float(v) for v in values]


def bar_index(times: pd.Series, when: Any) -> int | None:
    """Índice de la vela que contiene ``when`` (la última que abre antes o a esa hora)."""
    try:
        ts = pd.Timestamp(when)
    except (ValueError, TypeError):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    idx = int(times.searchsorted(ts, side="right")) - 1
    return idx if 0 <= idx < len(times) else None


def load_chart_data(mt5c: Any, cfg: dict[str, Any], evolved: dict[str, Any] | None,
                    bars: int = 300) -> dict[str, Any]:
    """
    :param cfg: configuración completa del perfil.
    :param evolved: contenido de evolved_params*.json (o None).
    :param bars: velas a mostrar.
    """
    symbol, timeframe = cfg["symbol"], cfg["timeframe"]
    evolved = evolved or {}
    params = evolved.get("params") if evolved.get("params") else None
    atr_period = int(cfg.get("atr_period", 14))
    warm = (warmup_bars(params) + atr_period + 60) if params else 0
    raw = mt5c.get_rates(symbol, timeframe, int(bars) + warm + 1)
    if raw is None or raw.empty or len(raw) < 3:
        return {"ok": False, "error": f"Sin velas de {symbol} {timeframe}"}
    df = raw.iloc[:-1].reset_index(drop=True)  # solo velas cerradas
    start = max(0, len(df) - int(bars))
    view = df.iloc[start:].reset_index(drop=True)
    times = pd.to_datetime(view["time"])
    if getattr(times.dt, "tz", None) is not None:
        times = times.dt.tz_localize(None)

    out: dict[str, Any] = {
        "ok": True, "symbol": symbol, "timeframe": timeframe,
        "times": [t.strftime("%Y-%m-%d %H:%M") for t in times],
        "open": _clean(view["open"]), "high": _clean(view["high"]),
        "low": _clean(view["low"]), "close": _clean(view["close"]),
        "lines": {}, "backtest": [], "real": [], "summary": {},
        "strategy": strategy_of(params) if params else None,
        "params_accepted": bool(evolved.get("accepted")),
    }

    if params:
        try:
            asset, long_only = mt5c.symbol_asset_info(symbol)
        except Exception:  # noqa: BLE001 - informativo
            asset, long_only = "otro", False
        if cfg.get("asset_class", "auto") != "auto":
            asset = cfg["asset_class"]
        rules = asset_config(cfg, asset, long_only, df)
        cache = IndicatorCache(df, atr_period)
        out["lines"] = {name: _clean(series[start:]) for name, series in indicator_lines(cache, params).items()}
        metrics = backtest(cache, params, start, len(cache), rules)
        out["backtest"] = [{**d, "entry_idx": d["entry_idx"] - start, "exit_idx": d["exit_idx"] - start}
                           for d in metrics.details]
        out["summary"] = {"trades": metrics.trades, "profit_factor": round(metrics.profit_factor, 3),
                          "win_rate": round(metrics.win_rate, 3), "dd_losses": round(metrics.dd_losses, 1)}

    try:
        span_days = max(1.0, (times.iloc[-1] - times.iloc[0]).total_seconds() / 86400)
        deals = mt5c.get_bot_deals(int(cfg["magic"]), days=int(span_days) + 2, limit=None)
    except Exception:  # noqa: BLE001 - sin historial: solo se omiten las operaciones reales
        deals = []
    for deal in deals:
        if deal.get("symbol") != symbol:
            continue
        i0, i1 = bar_index(times, deal.get("open_time")), bar_index(times, deal.get("close_time"))
        if i0 is None and i1 is None:
            continue
        out["real"].append({
            "entry_idx": i0, "exit_idx": i1, "side": 1 if deal.get("side") == "BUY" else -1,
            "entry": float(deal.get("open_price") or 0.0), "exit": float(deal.get("close_price") or 0.0),
            "pnl": float(deal.get("profit") or 0.0), "ticket": deal.get("ticket"),
            "open_time": deal.get("open_time"), "close_time": deal.get("close_time"),
        })
    return out


__all__ = ["load_chart_data", "bar_index"]
