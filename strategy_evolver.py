"""
strategy_evolver.py
===================
Evolución genética de parámetros de una estrategia de cruce de medias + RSI,
con backtest simple y validación Walk-Forward obligatoria.

Backend de optimización
-----------------------
* Principal: ``strategy-genome`` (PyPI, MIT) -> ``strategy_genome.evolve``.
* Alternativo: ``deap`` si ``strategy-genome`` no está instalado o falla.
  Se puede forzar con ``config["evolver_backend"] = "deap"``.

Estrategias (educativas), elegidas con ``config["strategy"]``
-------------------------------------------------------------
* ``cruce_medias`` (tendencia): COMPRA si la SMA rápida cruza al alza la lenta y
  RSI(14) > ``rsi_buy``; VENTA si cruza a la baja y RSI(14) < ``rsi_sell``.
* ``reversion_media`` (corto plazo): COMPRA si el cierre cae bajo la banda inferior
  de Bollinger (``bb_period``, ``bb_std``) con RSI < ``rsi_low``; VENTA si supera la
  banda superior con RSI > ``rsi_high``.
* ``ruptura`` (corto/medio plazo): COMPRA si el cierre supera el máximo de las
  ``lookback`` velas anteriores estando sobre la SMA ``trend``; VENTA si cae bajo
  el mínimo estando bajo la SMA.
* Salida: SL = sl_mult x ATR, TP = tp_mult x ATR. Con ``evolve_sl_tp`` (por
  defecto) ambos multiplicadores se evolucionan (SL 1.0-3.0, TP 1.0-4.0); si no,
  se usan los fijos de la configuración (1.5 / 2.0). El bot en vivo usa los mismos.

Este módulo NO importa MetaTrader5: recibe un DataFrame OHLC por parámetro.
"""

from __future__ import annotations

import logging
import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from bot_common import (
    STOCK_DEFAULT_AVOID_OPEN_MINUTES, STOCK_DEFAULT_FLAT_BEFORE_CLOSE_MINUTES, hour_allowed,
)

logger = logging.getLogger("strategy_evolver")

#: Espacio de búsqueda: nombre -> (tipo, mínimo, máximo)
SEARCH_SPACE: dict[str, tuple[type, float, float]] = {
    "fast": (int, 5, 30),
    "slow": (int, 30, 100),
    "rsi_buy": (float, 40.0, 70.0),
    "rsi_sell": (float, 30.0, 60.0),
}

#: Espacio adicional para las salidas (multiplicadores de ATR), si evolve_sl_tp = true
SLTP_SPACE: dict[str, tuple[type, float, float]] = {
    "sl_mult": (float, 1.0, 3.0),
    "tp_mult": (float, 1.0, 4.0),
}

#: Estrategias disponibles: nombre -> espacio de búsqueda de sus parámetros de entrada.
STRATEGY_SPACES: dict[str, dict[str, tuple[type, float, float]]] = {
    # Tendencia: cruce de medias simples filtrado por RSI (la estrategia original).
    "cruce_medias": SEARCH_SPACE,
    # Reversión a la media: cierre fuera de las bandas de Bollinger con RSI extremo.
    "reversion_media": {
        "bb_period": (int, 10, 50),
        "bb_std": (float, 1.5, 3.0),
        "rsi_low": (float, 15.0, 40.0),
        "rsi_high": (float, 60.0, 85.0),
        # 0 = entra al cerrar FUERA de la banda; 1 = espera a que el precio VUELVA a
        # cerrar dentro (confirmación: evita "cazar cuchillos" en tendencias fuertes).
        "confirm": (int, 0, 1),
    },
    # Ruptura: cierre por encima del máximo (o debajo del mínimo) de las N velas
    # anteriores, a favor de la tendencia (SMA larga).
    "ruptura": {
        "lookback": (int, 10, 100),
        "trend": (int, 20, 200),
    },
    # Retroceso en tendencia: con la media de tendencia a favor, espera un retroceso
    # (RSI de 3 velas en extremo) y entra cuando el precio reanuda la tendencia
    # (cierre por encima del máximo de la vela anterior, o por debajo del mínimo).
    "retroceso": {
        "trend": (int, 50, 250),
        "pb_rsi": (float, 5.0, 40.0),
        "pb_window": (int, 1, 6),
    },
    # Compresión y ruptura: tras un periodo de volatilidad baja (ancho de Bollinger en
    # el percentil bajo de las últimas 100 velas), ruptura del rango de N velas por un
    # margen mínimo (x ATR) y a favor de la tendencia.
    "compresion": {
        "lookback": (int, 10, 60),
        "squeeze_pct": (float, 0.05, 0.5),
        "trend": (int, 50, 300),
        "pen": (float, 0.0, 0.5),
    },
}
STRATEGY_LABELS: dict[str, str] = {
    "cruce_medias": "Cruce de medias + RSI (tendencia)",
    "reversion_media": "Reversión a la media (Bandas de Bollinger + RSI)",
    "ruptura": "Ruptura de rango (máximo/mínimo de N velas + tendencia)",
    "retroceso": "Retroceso en tendencia (media de tendencia + RSI(3) + reanudación)",
    "compresion": "Compresión y ruptura (volatilidad baja -> ruptura a favor de tendencia)",
}
#: Estrategias que siguen la tendencia (el filtro ADX exige ADX > nivel); el resto, ADX < nivel.
TREND_STRATEGIES: tuple[str, ...] = ("cruce_medias", "ruptura", "retroceso", "compresion")
#: Periodo del RSI corto de la estrategia de retroceso y ventanas de la compresión.
PB_RSI_PERIOD: int = 3
SQUEEZE_BB_PERIOD: int = 20
SQUEEZE_RANK_WINDOW: int = 100
SQUEEZE_RECENT_BARS: int = 6
DEFAULT_STRATEGY: str = "cruce_medias"

#: Filtro de régimen: nivel de ADX (tendencia exige ADX > nivel; reversión, ADX < nivel).
REGIME_SPACE: dict[str, tuple[type, float, float]] = {"adx": (float, 15.0, 40.0)}
#: Gestión de la salida (si se evoluciona): break-even y trailing en múltiplos de ATR.
EXIT_SPACES: dict[str, dict[str, tuple[type, float, float]]] = {
    "ninguna": {},
    "breakeven": {"be_mult": (float, 0.5, 2.5)},
    "trailing": {"trail_mult": (float, 1.0, 3.5)},
    # Dejar correr: al alcanzar run_trigger x (distancia al TP) con la tendencia a favor,
    # el TP se amplía run_extend x ATR y el SL pasa a trailing (trail_mult x ATR).
    "dejar_correr": {"run_trigger": (float, 0.5, 0.95), "run_extend": (float, 0.5, 3.0),
                     "trail_mult": (float, 1.0, 3.5)},
}
#: "Dejar correr": ADX mínimo para considerar que la tendencia sigue a favor y
#: máximo de ampliaciones del TP por operación.
RUN_ADX_MIN: float = 20.0
RUN_MAX_EXTENSIONS: int = 5
#: Todas las claves opcionales que pueden aparecer en unos parámetros.
EXTRA_SPACE: dict[str, tuple[type, float, float]] = {
    **SLTP_SPACE, **REGIME_SPACE, **EXIT_SPACES["breakeven"], **EXIT_SPACES["trailing"],
    **EXIT_SPACES["dejar_correr"],
}

RSI_PERIOD: int = 14
#: Tope del PF de entrenamiento usado en la regla "PF validación >= ratio x PF entrenamiento":
#: con entrenamientos espectaculares (PF 5-10) la regla exigiría demasiado; con el tope,
#: un PF de validación >= 0.8 x 2.5 = 2.0 nunca se rechaza por esta regla.
IS_PF_REFERENCE_CAP: float = 2.5
MIN_BARS: int = 300

_DEFAULTS: dict[str, Any] = {
    "commission_per_trade": 0.00007,
    "min_trades": 20,
    "min_trades_oos": 5,
    "fitness_folds": 3,
    "train_ratio": 0.70,
    "oos_pf_ratio_min": 0.80,
    "min_pf_in_sample": 1.0,
    "pf_cap": 10.0,
    "atr_period": 14,
    "sl_atr_mult": 1.5,
    "tp_atr_mult": 2.0,
    "evolve_sl_tp": True,
    "strategy": DEFAULT_STRATEGY,
    "evolver_backend": "auto",
    "evolver_seed": None,
    # Las mejoras están desactivadas por defecto en el evolucionador "suelto";
    # el bot y el laboratorio las activan desde la configuración general.
    "validation_windows": 1,
    "min_pf_oos": 1.0,
    "regime_filter": False,
    "trading_hours": "",
    "exit_management": "ninguna",
    "be_atr_mult": 1.0,
    "trail_atr_mult": 2.0,
    "max_bars_in_trade": 0,
    # Salidas dinámicas (desactivadas por defecto)
    "exit_on_opposite": False,
    "exit_if_losing_bars": 0,
    "run_trigger": 0.8,
    "run_extend_atr": 1.0,
    # Modo acciones (desactivado por defecto; ver asset_config()).
    "session_hours": "",
    "avoid_open_minutes": 0,
    "flat_before_close_minutes": 0,
    "long_only": False,
    "commission_pct": 0.0,
    # Robustez (desactivada en el evolucionador "suelto"; el bot la activa).
    "stability_check": False,
    # Preferencia de frecuencia (0 = sin preferencia): ver make_fitness().
    "min_trades_per_week": 0.0,
    # Optimización del drawdown (ver drawdown_factor()).
    "optimize_drawdown": False,
    "max_dd_losses": 10.0,
}


# ---------------------------------------------------------------------------
# Indicadores
# ---------------------------------------------------------------------------
def sma(series: pd.Series, period: int) -> pd.Series:
    """Media móvil simple."""
    return series.rolling(window=int(period), min_periods=int(period)).mean()


def rsi(close: pd.Series, period: int = RSI_PERIOD) -> pd.Series:
    """RSI de Wilder."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - 100.0 / (1.0 + rs)
    # Sin pérdidas en la ventana -> RSI = 100
    return out.where(avg_loss != 0.0, 100.0).where(avg_gain.notna())


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range de Wilder."""
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average Directional Index de Wilder (fuerza de la tendencia, 0-100)."""
    high, low, close = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    up, down = high.diff(), -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    alpha = 1.0 / period
    atr_s = tr.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    plus_di = 100 * plus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / atr_s
    minus_di = 100 * minus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / atr_s
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    return dx.ewm(alpha=alpha, adjust=False, min_periods=period).mean()


class IndicatorCache:
    """Precalcula y cachea indicadores sobre un DataFrame para acelerar el fitness."""

    def __init__(self, df: pd.DataFrame, atr_period: int = 14) -> None:
        """Valida el DataFrame y precalcula RSI y ATR."""
        missing = {"open", "high", "low", "close"} - set(df.columns)
        if missing:
            raise ValueError(f"Faltan columnas OHLC en el DataFrame: {sorted(missing)}")
        self.df = df.reset_index(drop=True)
        self.close = self.df["close"].astype(float)
        self.open_ = self.df["open"].to_numpy(dtype=float)
        self.high = self.df["high"].to_numpy(dtype=float)
        self.low = self.df["low"].to_numpy(dtype=float)
        self.close_np = self.close.to_numpy()
        self.rsi = rsi(self.close).to_numpy()
        self.atr = atr(self.df, atr_period).to_numpy()
        # Spread histórico por vela (precio). Si no viene en los datos, coste 0.
        if "spread_price" in self.df.columns:
            self.spread = self.df["spread_price"].fillna(0.0).to_numpy(dtype=float)
        else:
            self.spread = np.zeros(len(self.df), dtype=float)
        self._sma: dict[int, np.ndarray] = {}
        self._adx: np.ndarray | None = None
        self._allowed: dict[str, np.ndarray] = {}
        n = len(self.df)
        if "time" in self.df.columns:
            times = pd.to_datetime(self.df["time"])
            self.hours = times.dt.hour.to_numpy()
            secs = ((times - pd.Timestamp("1970-01-01", tz=times.dt.tz)) // pd.Timedelta(seconds=1)).to_numpy()
            self.epoch: np.ndarray | None = secs.astype(float)
            diffs = np.diff(secs)
            self.bar_seconds = float(np.median(diffs)) if len(diffs) else 0.0
            # Hueco después de la vela j (cierre de sesión / fin de semana)
            gap = np.zeros(n, dtype=bool)
            if self.bar_seconds > 0 and n > 1:
                gap[:-1] = diffs > 1.5 * self.bar_seconds
        else:
            self.hours = np.full(n, -1)
            self.epoch = None
            self.bar_seconds = 0.0
            gap = np.zeros(n, dtype=bool)
        self.gap_after = gap
        # Velas desde la apertura de la sesión (0 = primera vela tras un hueco) y hasta el cierre
        since = np.zeros(n, dtype=int)
        to_close = np.full(n, 10**9, dtype=int)
        for j in range(1, n):
            since[j] = 0 if gap[j - 1] else since[j - 1] + 1
        last_gap = None
        for j in range(n - 1, -1, -1):
            if gap[j]:
                last_gap = j
            if last_gap is not None:
                to_close[j] = last_gap - j
        self.bars_since_open = since
        self.bars_to_close = to_close
        self._std: dict[int, np.ndarray] = {}
        self._rsi_short: np.ndarray | None = None
        self._width_rank: np.ndarray | None = None
        self._highest: dict[int, np.ndarray] = {}
        self._lowest: dict[int, np.ndarray] = {}

    @property
    def adx(self) -> np.ndarray:
        """ADX(14), calculado bajo demanda."""
        if self._adx is None:
            self._adx = adx(self.df, 14).to_numpy()
        return self._adx

    def session_allowed(self, spec: str) -> np.ndarray:
        """Vector booleano: True si la vela abre dentro del horario permitido."""
        spec = (spec or "").strip()
        if spec not in self._allowed:
            if not spec or (self.hours < 0).all():
                self._allowed[spec] = np.ones(len(self.df), dtype=bool)
            else:
                lookup = np.array([hour_allowed(h, spec) for h in range(24)])
                self._allowed[spec] = lookup[np.clip(self.hours, 0, 23)]
        return self._allowed[spec]

    @property
    def rsi_short(self) -> np.ndarray:
        """RSI de ``PB_RSI_PERIOD`` velas (retrocesos cortos), calculado bajo demanda."""
        if self._rsi_short is None:
            self._rsi_short = rsi(self.close, PB_RSI_PERIOD).to_numpy()
        return self._rsi_short

    @property
    def width_rank(self) -> np.ndarray:
        """
        Percentil (0-1) del ancho de Bollinger(20) de cada vela dentro de las últimas
        ``SQUEEZE_RANK_WINDOW`` velas: valores bajos = volatilidad comprimida.
        """
        if self._width_rank is None:
            mid = self.close.rolling(SQUEEZE_BB_PERIOD, min_periods=SQUEEZE_BB_PERIOD).mean()
            sd = self.close.rolling(SQUEEZE_BB_PERIOD, min_periods=SQUEEZE_BB_PERIOD).std(ddof=0)
            width = (sd / mid.abs().replace(0.0, np.nan))
            self._width_rank = width.rolling(SQUEEZE_RANK_WINDOW, min_periods=SQUEEZE_RANK_WINDOW) \
                .rank(pct=True).to_numpy()
        return self._width_rank

    def rolling_std(self, period: int) -> np.ndarray:
        """Desviación típica móvil del cierre (para Bollinger), cacheada."""
        period = int(period)
        if period not in self._std:
            self._std[period] = self.close.rolling(period, min_periods=period).std(ddof=0).to_numpy()
        return self._std[period]

    def highest(self, lookback: int) -> np.ndarray:
        """Máximo de los ``lookback`` máximos ANTERIORES a cada vela (sin incluirla)."""
        lookback = int(lookback)
        if lookback not in self._highest:
            self._highest[lookback] = (self.df["high"].astype(float)
                                       .rolling(lookback, min_periods=lookback).max()
                                       .shift(1).to_numpy())
        return self._highest[lookback]

    def lowest(self, lookback: int) -> np.ndarray:
        """Mínimo de los ``lookback`` mínimos ANTERIORES a cada vela (sin incluirla)."""
        lookback = int(lookback)
        if lookback not in self._lowest:
            self._lowest[lookback] = (self.df["low"].astype(float)
                                      .rolling(lookback, min_periods=lookback).min()
                                      .shift(1).to_numpy())
        return self._lowest[lookback]

    def sma(self, period: int) -> np.ndarray:
        """SMA cacheada por periodo."""
        period = int(period)
        if period not in self._sma:
            self._sma[period] = sma(self.close, period).to_numpy()
        return self._sma[period]

    def __len__(self) -> int:
        return len(self.df)


# ---------------------------------------------------------------------------
# Señales
# ---------------------------------------------------------------------------
def strategy_of(params: dict[str, Any]) -> str:
    """Deduce la estrategia a partir de las claves de los parámetros."""
    if "bb_period" in params:
        return "reversion_media"
    if "squeeze_pct" in params:
        return "compresion"
    if "pb_rsi" in params:
        return "retroceso"
    if "lookback" in params:
        return "ruptura"
    return "cruce_medias"


def warmup_bars(params: dict[str, Any]) -> int:
    """Velas mínimas para que los indicadores de la estrategia estén calculados."""
    periods = [int(params[k]) for k in ("fast", "slow", "bb_period", "lookback", "trend") if k in params]
    if strategy_of(params) == "compresion":
        periods.append(SQUEEZE_BB_PERIOD + SQUEEZE_RANK_WINDOW + SQUEEZE_RECENT_BARS)
    return max(periods + [RSI_PERIOD]) + 1


def build_search_space(config: dict[str, Any] | None = None) -> dict[str, tuple[type, float, float]]:
    """Espacio de búsqueda de la estrategia elegida; SL/TP (x ATR) si ``evolve_sl_tp``."""
    cfg = {**_DEFAULTS, **(config or {})}
    name = cfg.get("strategy") or DEFAULT_STRATEGY
    if name not in STRATEGY_SPACES:
        raise ValueError(f"Estrategia desconocida: {name!r}. Use una de {list(STRATEGY_SPACES)}")
    space = dict(STRATEGY_SPACES[name])
    if cfg.get("regime_filter"):
        space.update(REGIME_SPACE)
    if cfg.get("evolve_sl_tp"):
        space.update(SLTP_SPACE)
        space.update(EXIT_SPACES.get(str(cfg.get("exit_management", "ninguna")), {}))
    return space


def normalize_params(
    params: dict[str, Any], space: dict[str, tuple[type, float, float]] | None = None
) -> dict[str, Any]:
    """Convierte y limita los parámetros al espacio de búsqueda."""
    if space is None:
        # Solo las claves presentes: parámetros guardados por versiones anteriores
        # (sin genes añadidos después, como ``confirm``) siguen siendo válidos.
        space = {k: v for k, v in {**STRATEGY_SPACES[strategy_of(params)], **EXTRA_SPACE}.items()
                 if k in params}
    out: dict[str, Any] = {}
    for name, (kind, lo, hi) in space.items():
        value = float(params[name])
        value = min(max(value, lo), hi)
        out[name] = int(round(value)) if kind is int else round(value, 4)
    return out


def params_are_valid(params: dict[str, Any]) -> bool:
    """Reglas de coherencia (cruce de medias: la media lenta debe ser mayor que la rápida)."""
    if strategy_of(params) == "cruce_medias":
        return int(params["slow"]) > int(params["fast"])
    return True


def _fresh(cond: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """True en la vela donde ``cond`` pasa de falso a verdadero (y los datos son válidos)."""
    prev = np.roll(cond, 1)
    prev[0] = True  # nunca señal en la primera vela
    valid_prev = np.roll(valid, 1)
    valid_prev[0] = False
    return cond & ~prev & valid & valid_prev


def _recent(cond: np.ndarray, window: int) -> np.ndarray:
    """True en la vela i si ``cond`` se cumplió en alguna de las ``window`` velas ANTERIORES."""
    prev = pd.Series(np.asarray(cond, dtype=float)).shift(1, fill_value=0.0)
    return prev.rolling(max(1, int(window)), min_periods=1).max().to_numpy() > 0


def signal_array(cache: IndicatorCache, params: dict[str, Any]) -> np.ndarray:
    """
    Vector de señales por vela (1 = compra, -1 = venta, 0 = nada).

    La señal de la vela ``i`` sólo usa información disponible al cierre de ``i``.
    La estrategia se deduce de los parámetros (ver ``strategy_of``).
    """
    name = strategy_of(params)
    r = cache.rsi
    c = cache.close_np
    sig = np.zeros(len(cache), dtype=np.int8)

    if name == "cruce_medias":
        fast = cache.sma(int(params["fast"]))
        slow = cache.sma(int(params["slow"]))
        valid = ~(np.isnan(fast) | np.isnan(slow) | np.isnan(r))
        above = fast > slow
        cross_up = _fresh(above, valid)
        cross_dn = _fresh(~above, valid)
        sig[cross_up & (r > float(params["rsi_buy"]))] = 1
        sig[cross_dn & (r < float(params["rsi_sell"]))] = -1

    elif name == "reversion_media":
        period, k = int(params["bb_period"]), float(params["bb_std"])
        mid, sd = cache.sma(period), cache.rolling_std(period)
        lower, upper = mid - k * sd, mid + k * sd
        valid = ~(np.isnan(lower) | np.isnan(r))
        if int(round(float(params.get("confirm", 0)))) >= 1:
            # Confirmación: la vela anterior cerró fuera de la banda con RSI extremo
            # y esta vuelve a cerrar dentro.
            prev_out_low = np.roll((c < lower) & (r < float(params["rsi_low"])), 1)
            prev_out_high = np.roll((c > upper) & (r > float(params["rsi_high"])), 1)
            valid_prev = np.roll(valid, 1)
            prev_out_low[0] = prev_out_high[0] = valid_prev[0] = False
            sig[prev_out_low & valid_prev & valid & (c >= lower)] = 1
            sig[prev_out_high & valid_prev & valid & (c <= upper)] = -1
        else:
            sig[_fresh(c < lower, valid) & (r < float(params["rsi_low"]))] = 1
            sig[_fresh(c > upper, valid) & (r > float(params["rsi_high"]))] = -1

    elif name == "retroceso":
        trend = cache.sma(int(params["trend"]))
        rs = cache.rsi_short
        level, win = float(params["pb_rsi"]), max(1, int(params["pb_window"]))
        n = len(cache)
        slope_ref = np.full(n, np.nan)
        slope_ref[5:] = trend[:-5]
        prev_hi, prev_lo = np.full(n, np.nan), np.full(n, np.nan)
        prev_hi[1:], prev_lo[1:] = cache.high[:-1], cache.low[:-1]
        with np.errstate(invalid="ignore"):
            up = (c > trend) & (trend > slope_ref)
            dn = (c < trend) & (trend < slope_ref)
            # ¿Hubo retroceso (RSI corto extremo) en alguna de las ``win`` velas anteriores?
            dip = _recent(rs <= level, win)
            pop = _recent(rs >= 100.0 - level, win)
            long_c = up & dip & (c > prev_hi)
            short_c = dn & pop & (c < prev_lo)
        valid = ~(np.isnan(trend) | np.isnan(slope_ref) | np.isnan(rs) | np.isnan(prev_hi))
        sig[_fresh(long_c, valid)] = 1
        sig[_fresh(short_c, valid)] = -1

    elif name == "compresion":
        lb = int(params["lookback"])
        hh, ll = cache.highest(lb), cache.lowest(lb)
        trend = cache.sma(int(params["trend"]))
        rank = cache.width_rank
        pen = float(params["pen"]) * cache.atr
        with np.errstate(invalid="ignore"):
            squeeze = np.nan_to_num(rank, nan=1.0) <= float(params["squeeze_pct"])
        # Compresión en alguna de las últimas velas (sin incluir la actual)
        recent = _recent(squeeze, SQUEEZE_RECENT_BARS)
        valid = ~(np.isnan(hh) | np.isnan(ll) | np.isnan(trend) | np.isnan(rank) | np.isnan(pen))
        with np.errstate(invalid="ignore"):
            sig[_fresh(c > hh + pen, valid) & recent & (c > trend)] = 1
            sig[_fresh(c < ll - pen, valid) & recent & (c < trend)] = -1

    elif name == "ruptura":
        hh, ll = cache.highest(int(params["lookback"])), cache.lowest(int(params["lookback"]))
        trend = cache.sma(int(params["trend"]))
        valid = ~(np.isnan(hh) | np.isnan(ll) | np.isnan(trend))
        sig[_fresh(c > hh, valid) & (c > trend)] = 1
        sig[_fresh(c < ll, valid) & (c < trend)] = -1

    if "adx" in params:  # filtro de régimen
        level = float(params["adx"])
        with np.errstate(invalid="ignore"):
            ok = cache.adx > level if name in TREND_STRATEGIES else cache.adx < level
        sig[~np.nan_to_num(ok, nan=0).astype(bool)] = 0

    return sig


def describe_state(cache: IndicatorCache, params: dict[str, Any], i: int) -> tuple[str, str]:
    """
    Texto de los indicadores y de la condición que falta para la próxima señal
    en la vela ``i`` (incluye el filtro ADX si está activo). Devuelve (indicadores, espera).
    """
    ind, wait = _describe_entry(cache, params, i)
    if "adx" in params:
        value, level = float(cache.adx[i]), float(params["adx"])
        need = ">" if strategy_of(params) in TREND_STRATEGIES else "<"
        ok = value < level if need == "<" else value > level
        ind += f" ADX {value:.1f}"
        wait += f" · ADX {value:.1f} (necesita {need} {level:.1f}{': OK' if ok else ': aún no'})"
    return ind, wait


def _describe_entry(cache: IndicatorCache, params: dict[str, Any], i: int) -> tuple[str, str]:
    """Textos de la condición de entrada propia de cada estrategia."""
    name = strategy_of(params)
    c, r = float(cache.close_np[i]), float(cache.rsi[i])
    if name == "cruce_medias":
        fast = float(cache.sma(int(params["fast"]))[i])
        slow = float(cache.sma(int(params["slow"]))[i])
        ind = f"rápida {fast:.6g} lenta {slow:.6g} RSI {r:.1f}"
        if fast > slow:
            wait = (f"rápida > lenta: esperando cruce a la BAJA con RSI < "
                    f"{float(params['rsi_sell']):.1f} (RSI {r:.1f})")
        else:
            wait = (f"rápida < lenta: esperando cruce al ALZA con RSI > "
                    f"{float(params['rsi_buy']):.1f} (RSI {r:.1f})")
        return ind, wait
    if name == "reversion_media":
        period, k = int(params["bb_period"]), float(params["bb_std"])
        mid, sd = float(cache.sma(period)[i]), float(cache.rolling_std(period)[i])
        lower, upper = mid - k * sd, mid + k * sd
        ind = f"banda inf {lower:.6g} media {mid:.6g} banda sup {upper:.6g} RSI {r:.1f}"
        wait = (f"esperando cierre bajo {lower:.6g} con RSI < {float(params['rsi_low']):.1f} "
                f"(compra) o sobre {upper:.6g} con RSI > {float(params['rsi_high']):.1f} "
                f"(venta) · cierre {c:.6g} RSI {r:.1f}")
        if int(round(float(params.get("confirm", 0)))) >= 1:
            wait += " · y luego un cierre de vuelta dentro de la banda (confirmación)"
        return ind, wait
    if name == "retroceso":
        trend = float(cache.sma(int(params["trend"]))[i])
        rs, level = float(cache.rsi_short[i]), float(params["pb_rsi"])
        ind = f"tendencia {trend:.6g} RSI({PB_RSI_PERIOD}) {rs:.1f}"
        if c > trend:
            wait = (f"tendencia alcista: esperando retroceso (RSI({PB_RSI_PERIOD}) <= {level:.1f}, "
                    f"ahora {rs:.1f}) y luego cierre sobre el máximo de la vela anterior")
        else:
            wait = (f"tendencia bajista: esperando rebote (RSI({PB_RSI_PERIOD}) >= {100 - level:.1f}, "
                    f"ahora {rs:.1f}) y luego cierre bajo el mínimo de la vela anterior")
        return ind, wait
    if name == "compresion":
        lb = int(params["lookback"])
        hh, ll = float(cache.highest(lb)[i]), float(cache.lowest(lb)[i])
        trend = float(cache.sma(int(params["trend"]))[i])
        rank = float(cache.width_rank[i])
        ind = (f"máx {lb} velas {hh:.6g} mín {ll:.6g} tendencia {trend:.6g} "
               f"volatilidad en percentil {rank:.0%}")
        side = "ENCIMA del máximo" if c > trend else "DEBAJO del mínimo"
        wait = (f"esperando compresión (percentil <= {float(params['squeeze_pct']):.0%}, ahora "
                f"{rank:.0%}) y cierre por {side} + {float(params['pen']):.2f} x ATR")
        return ind, wait
    hh = float(cache.highest(int(params["lookback"]))[i])
    ll = float(cache.lowest(int(params["lookback"]))[i])
    trend = float(cache.sma(int(params["trend"]))[i])
    ind = f"máx {params['lookback']} velas {hh:.6g} mín {ll:.6g} tendencia {trend:.6g}"
    if c > trend:
        wait = f"tendencia alcista: esperando cierre por ENCIMA de {hh:.6g} (cierre {c:.6g})"
    else:
        wait = f"tendencia bajista: esperando cierre por DEBAJO de {ll:.6g} (cierre {c:.6g})"
    return ind, wait


def indicator_lines(cache: IndicatorCache, params: dict[str, Any]) -> dict[str, np.ndarray]:
    """Líneas de la estrategia para dibujarlas sobre las velas (nombre -> serie)."""
    name = strategy_of(params)
    if name == "cruce_medias":
        return {f"SMA {int(params['fast'])}": cache.sma(int(params["fast"])),
                f"SMA {int(params['slow'])}": cache.sma(int(params["slow"]))}
    if name == "reversion_media":
        period, k = int(params["bb_period"]), float(params["bb_std"])
        mid, sd = cache.sma(period), cache.rolling_std(period)
        return {f"Bollinger {period} sup": mid + k * sd, f"Media {period}": mid,
                f"Bollinger {period} inf": mid - k * sd}
    lines = {f"Tendencia SMA {int(params['trend'])}": cache.sma(int(params["trend"]))}
    if "lookback" in params:
        lb = int(params["lookback"])
        lines[f"Máximo {lb}"] = cache.highest(lb)
        lines[f"Mínimo {lb}"] = cache.lowest(lb)
    return lines


def compute_signal(df: pd.DataFrame, params: dict[str, Any], atr_period: int = 14) -> dict[str, Any]:
    """
    Señal en la ÚLTIMA vela del DataFrame (debe ser una vela cerrada).

    :returns: dict con ``signal`` (1/-1/0), ``atr``, ``close``, ``rsi``, ``strategy``,
              ``indicators`` y ``waiting`` (textos), ``fast_ma``/``slow_ma`` (solo en
              cruce de medias, si no None) y ``bar_time``.
    """
    cache = IndicatorCache(df, atr_period)
    sig = signal_array(cache, params)
    last = len(cache) - 1
    indicators, waiting = describe_state(cache, params, last)
    cross = strategy_of(params) == "cruce_medias"
    return {
        "signal": int(sig[last]),
        "strategy": strategy_of(params),
        "atr": float(cache.atr[last]),
        "close": float(cache.close_np[last]),
        "rsi": float(cache.rsi[last]),
        "fast_ma": float(cache.sma(int(params["fast"]))[last]) if cross else None,
        "slow_ma": float(cache.sma(int(params["slow"]))[last]) if cross else None,
        "indicators": indicators,
        "waiting": waiting,
        # para la gestión dinámica de la salida: fuerza de la tendencia y dirección de la vela
        "adx": float(cache.adx[last]) if math.isfinite(float(cache.adx[last])) else None,
        "bar_dir": float(np.sign(cache.close_np[last] - cache.open_[last])),
        "bar_time": cache.df["time"].iloc[last] if "time" in cache.df.columns else last,
    }


# ---------------------------------------------------------------------------
# Modo acciones
# ---------------------------------------------------------------------------
def detect_session_hours(df: pd.DataFrame, min_share: float = 0.6) -> str:
    """
    Deduce el horario de negociación (hora del servidor) a partir de las velas.

    Devuelve '' si el mercado cotiza (casi) 24 h; si no, 'HH-HH' con las horas en las
    que hay velas en al menos ``min_share`` de los días con datos.
    """
    if df is None or "time" not in df.columns or len(df) < 50:
        return ""
    times = pd.to_datetime(df["time"])
    days = times.dt.normalize()
    n_days = days.nunique()
    if n_days < 3:
        return ""
    per_hour = times.dt.hour.groupby(times.dt.hour).apply(lambda h: days[h.index].nunique())
    active = sorted(int(h) for h, d in per_hour.items() if d >= min_share * n_days)
    if not active or len(active) >= 22:
        return ""
    # Ventana contigua más larga (puede cruzar medianoche)
    hours = set(active)
    best_start, best_len = active[0], 0
    for h in active:
        if (h - 1) % 24 in hours:
            continue
        length = 0
        while (h + length) % 24 in hours and length < 24:
            length += 1
        if length > best_len:
            best_start, best_len = h, length
    return f"{best_start}-{(best_start + best_len) % 24 or 24}"


def asset_config(config: dict[str, Any], asset_class: str, long_only: bool,
                 df: pd.DataFrame | None = None) -> dict[str, Any]:
    """
    Configuración efectiva según el tipo de activo (bot, laboratorio y explorador).

    Para acciones: horario de sesión (el del perfil o el detectado en ``df``),
    evitar la apertura y cerrar antes del cierre (-1 = 15 min), solo compras si el
    bróker no permite vender y comisión en % del precio (``stock_commission_pct``),
    salvo que el perfil fije ``commission_override``. Para el resto, -1 = desactivado.
    """
    cfg = dict(config)
    is_stock = asset_class == "accion"
    for key, default in (("avoid_open_minutes", STOCK_DEFAULT_AVOID_OPEN_MINUTES),
                         ("flat_before_close_minutes", STOCK_DEFAULT_FLAT_BEFORE_CLOSE_MINUTES)):
        value = int(cfg.get(key, -1) if cfg.get(key) is not None else -1)
        cfg[key] = (default if is_stock else 0) if value < 0 else value
    cfg["long_only"] = bool(cfg.get("long_only")) or bool(long_only)
    if is_stock and not str(cfg.get("session_hours") or "").strip() and df is not None:
        cfg["session_hours"] = detect_session_hours(df)
    cfg["commission_pct"] = float(cfg.get("stock_commission_pct", 0.001)) if is_stock else 0.0
    if is_stock:  # en acciones 1 lote = 1 acción: el máximo general (pensado para forex) no sirve
        cfg["max_lot"] = float(cfg.get("stock_max_lot", 1000.0))
    if cfg.get("commission_override") is not None:
        cfg["commission_per_trade"] = float(cfg["commission_override"])
        cfg["commission_pct"] = 0.0
    return cfg


# ---------------------------------------------------------------------------
# Backtest
# ---------------------------------------------------------------------------
@dataclass
class BacktestMetrics:
    """Métricas de un backtest (unidades de precio por 1 unidad de volumen)."""

    trades: int = 0
    wins: int = 0
    losses: int = 0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net_profit: float = 0.0
    profit_factor: float = 0.0
    win_rate: float = 0.0
    max_drawdown: float = 0.0
    #: pérdida media (positiva) y drawdown máximo medido en pérdidas medias (~ veces el riesgo)
    avg_loss: float = 0.0
    dd_losses: float = 0.0
    pnls: list[float] = field(default_factory=list, repr=False)
    #: (vela de entrada, vela de salida, lado) de cada operación
    log: list[tuple[int, int, int]] = field(default_factory=list, repr=False)
    #: detalle de cada operación: velas, lado, precios de entrada/salida, resultado y motivo
    details: list[dict[str, Any]] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict[str, Any]:
        """Representación serializable (redondeada, sin la lista de operaciones)."""
        return {k: (round(v, 6) if isinstance(v, float) else v)
                for k, v in asdict(self).items() if k not in ("pnls", "log", "details")}


def metrics_from_pnls(pnls: list[float], pf_cap: float = 10.0) -> BacktestMetrics:
    """Calcula las métricas a partir de la lista de resultados de cada operación."""
    m = BacktestMetrics(trades=len(pnls), pnls=list(pnls))
    if not pnls:
        return m
    arr = np.asarray(pnls, dtype=float)
    m.wins = int((arr > 0).sum())
    m.losses = int((arr <= 0).sum())
    m.gross_profit = float(arr[arr > 0].sum())
    m.gross_loss = float(-arr[arr <= 0].sum())
    m.net_profit = float(arr.sum())
    m.win_rate = m.wins / m.trades
    if m.gross_loss > 0:
        m.profit_factor = min(m.gross_profit / m.gross_loss, pf_cap)
    else:
        m.profit_factor = pf_cap if m.gross_profit > 0 else 0.0
    equity = np.cumsum(arr)
    m.max_drawdown = float((np.maximum.accumulate(np.maximum(equity, 0.0)) - equity).max())
    if m.losses and m.gross_loss > 0:
        m.avg_loss = m.gross_loss / m.losses
        m.dd_losses = m.max_drawdown / m.avg_loss
    return m


def backtest(
    cache: IndicatorCache,
    params: dict[str, Any],
    start: int,
    end: int,
    config: dict[str, Any] | None = None,
    record_paths: bool = False,
) -> BacktestMetrics:
    """
    Backtest de una posición a la vez en el rango de velas [start, end).

    Con ``record_paths`` cada operación de ``details`` incluye ``path``: su resultado
    flotante al cierre de cada vela, en múltiplos del riesgo inicial (R).

    * Entrada a la apertura de la vela siguiente a la señal, si esa vela está
      dentro del horario permitido (``trading_hours``).
    * SL/TP con el ATR de la vela de la señal (multiplicadores evolucionados o fijos).
    * Si SL y TP se tocan en la misma vela se asume SL (conservador).
    * Gestión de la salida (``exit_management``), aplicada al cierre de cada vela:
      ``breakeven`` mueve el SL a la entrada cuando el precio avanza ``be_mult`` x ATR;
      ``trailing`` arrastra el SL a ``trail_mult`` x ATR del mejor precio;
      ``dejar_correr``: al alcanzar ``run_trigger`` x (distancia al TP) con la tendencia a
      favor (ADX >= ``RUN_ADX_MIN`` y vela cerrada a favor) el TP se amplía
      ``run_extend`` x ATR (hasta ``RUN_MAX_EXTENSIONS`` veces), el SL pasa al menos a la
      entrada y después hace trailing a ``trail_mult`` x ATR.
    * ``exit_on_opposite``: cierre al cierre de la vela en la que la estrategia da la
      señal contraria (y se puede abrir la contraria en la siguiente).
    * ``exit_if_losing_bars`` = N > 0: cierre si tras N velas la operación va perdiendo.
    * ``max_bars_in_trade`` > 0: cierre al cierre de la vela N.
    * Posición abierta al final del rango -> se cierra al último cierre.
    * Coste: ``commission_per_trade`` + spread histórico de la vela de entrada
      + ``commission_pct`` x precio de entrada (acciones).
    * Modo acciones: solo entra dentro de ``session_hours``, no en las primeras
      velas de la sesión (``avoid_open_minutes``) ni justo antes del cierre, cierra al
      final de la sesión (``flat_before_close_minutes``) y, con ``long_only``, solo compra.
    """
    cfg = {**_DEFAULTS, **(config or {})}
    commission = float(cfg["commission_per_trade"])
    sl_mult = float(params.get("sl_mult", cfg["sl_atr_mult"]))
    tp_mult = float(params.get("tp_mult", cfg["tp_atr_mult"]))
    mode = str(cfg.get("exit_management", "ninguna"))
    be_mult = float(params.get("be_mult", cfg["be_atr_mult"]))
    trail_mult = float(params.get("trail_mult", cfg["trail_atr_mult"]))
    max_bars = int(cfg.get("max_bars_in_trade", 0) or 0)
    run_trigger = float(params.get("run_trigger", cfg["run_trigger"]))
    run_extend = float(params.get("run_extend", cfg["run_extend_atr"]))
    opposite = bool(cfg.get("exit_on_opposite"))
    losing_bars = int(cfg.get("exit_if_losing_bars", 0) or 0)
    adx_arr = cache.adx if mode == "dejar_correr" else None

    sig = signal_array(cache, params)
    allowed = (cache.session_allowed(str(cfg.get("trading_hours", "")))
               & cache.session_allowed(str(cfg.get("session_hours", ""))))
    bar_min = cache.bar_seconds / 60.0 if cache.bar_seconds else 0.0
    avoid = int(cfg.get("avoid_open_minutes", 0) or 0)
    if avoid > 0 and bar_min > 0:
        allowed = allowed & (cache.bars_since_open >= math.ceil(avoid / bar_min))
    flat = int(cfg.get("flat_before_close_minutes", 0) or 0)
    flat_bars = max(1, math.ceil(flat / bar_min)) if flat > 0 and bar_min > 0 else 0
    if flat_bars:
        allowed = allowed & (cache.bars_to_close >= flat_bars)  # no entrar justo antes del cierre
    long_only = bool(cfg.get("long_only", False))
    pct = float(cfg.get("commission_pct", 0.0) or 0.0)
    o, hi, lo, c, a = cache.open_, cache.high, cache.low, cache.close_np, cache.atr
    end = min(end, len(cache))

    pnls: list[float] = []
    log: list[tuple[int, int, int]] = []
    details: list[dict[str, Any]] = []
    i = max(start, 1)
    while i < end - 1:
        side = sig[i]
        atr_i = a[i]
        if side == 0 or not allowed[i + 1] or not math.isfinite(atr_i) or atr_i <= 0 \
                or (long_only and side == -1):
            i += 1
            continue
        entry = o[i + 1]
        if side == 1:
            sl, tp = entry - sl_mult * atr_i, entry + tp_mult * atr_i
        else:
            sl, tp = entry + sl_mult * atr_i, entry - tp_mult * atr_i
        best = entry
        sl0 = sl
        extensions = 0
        path: list[float] = []
        risk = sl_mult * atr_i

        exit_price = c[end - 1]
        exit_idx = end - 1
        why = "fin de datos"
        for j in range(i + 1, end):
            if side == 1:
                if lo[j] <= sl:
                    exit_price, exit_idx, why = sl, j, "SL"
                    break
                if hi[j] >= tp:
                    exit_price, exit_idx, why = tp, j, "TP"
                    break
            else:
                if hi[j] >= sl:
                    exit_price, exit_idx, why = sl, j, "SL"
                    break
                if lo[j] <= tp:
                    exit_price, exit_idx, why = tp, j, "TP"
                    break
            if max_bars and (j - i) >= max_bars:
                exit_price, exit_idx, why = c[j], j, "tiempo"
                break
            if flat_bars and cache.bars_to_close[j] < flat_bars:  # cierre antes del fin de sesión
                exit_price, exit_idx, why = c[j], j, "fin de sesión"
                break
            if record_paths:
                path.append(round(float((c[j] - entry) * side / risk), 3) if risk > 0 else 0.0)
            if losing_bars and (j - i) >= losing_bars and (c[j] - entry) * side < 0:
                exit_price, exit_idx, why = c[j], j, "sin avance"
                break
            if opposite and sig[j] == -side:
                exit_price, exit_idx, why = c[j], j, "señal contraria"
                break
            # Gestión de la salida con la información de la vela j (vale desde la j+1).
            if side == 1:
                best = max(best, hi[j])
                if mode == "breakeven" and best - entry >= be_mult * atr_i:
                    sl = max(sl, entry)
                elif mode == "trailing":
                    sl = max(sl, best - trail_mult * atr_i)
            else:
                best = min(best, lo[j])
                if mode == "breakeven" and entry - best >= be_mult * atr_i:
                    sl = min(sl, entry)
                elif mode == "trailing":
                    sl = min(sl, best + trail_mult * atr_i)
            if mode == "dejar_correr":
                trend_ok = (adx_arr is not None and math.isfinite(adx_arr[j]) and adx_arr[j] >= RUN_ADX_MIN
                            and (c[j] - o[j]) * side > 0)
                if (extensions < RUN_MAX_EXTENSIONS and trend_ok
                        and (best - entry) * side >= run_trigger * (tp - entry) * side):
                    tp += side * run_extend * atr_i
                    extensions += 1
                if extensions:  # tras la primera ampliación: SL al menos en la entrada y trailing
                    trail = best - side * trail_mult * atr_i
                    sl = max(sl, entry, trail) if side == 1 else min(sl, entry, trail)

        pnl = (exit_price - entry) * side - commission - cache.spread[i + 1] - pct * entry
        pnls.append(float(pnl))
        log.append((i + 1, exit_idx, int(side)))
        if why == "SL" and sl != sl0:
            why = "break-even" if abs(sl - entry) < 1e-12 else "SL movido (trailing)"
        detail = {"entry_idx": i + 1, "exit_idx": int(exit_idx), "side": int(side),
                  "entry": float(entry), "exit": float(exit_price), "pnl": float(pnl),
                  "reason": why, "extended": extensions,
                  "r": round(float((exit_price - entry) * side / risk), 3) if risk > 0 else 0.0}
        if record_paths:
            detail["path"] = path
        details.append(detail)
        i = max(exit_idx, i + 1)  # tras salir se pueden buscar nuevas señales

    metrics = metrics_from_pnls(pnls, float(cfg["pf_cap"]))
    metrics.log = log
    metrics.details = details
    return metrics


def similar_trades(details: list[dict[str, Any]], bars_open: int, r_now: float,
                   tol: float = 0.25, min_cases: int = 15) -> dict[str, Any]:
    """
    "Operaciones parecidas": entre las operaciones del backtest (con ``path``), las que
    tras ``bars_open`` velas iban a ``r_now`` ± ``tol`` (en múltiplos del riesgo, R).
    Devuelve cuántas son, qué parte acabó ganando, el resultado final medio (lo que
    "valía" mantenerla) y el resultado si se cerrara ahora. Es informativo: con menos de
    ``min_cases`` casos ``enough`` es False (no hay base para sacar conclusiones).
    """
    idx = max(0, int(bars_open) - 1)
    finals = [float(d["r"]) for d in details
              if len(d.get("path") or []) > idx and abs(float(d["path"][idx]) - r_now) <= tol]
    out: dict[str, Any] = {"cases": len(finals), "bars_open": int(bars_open), "r_now": round(float(r_now), 2),
                           "enough": len(finals) >= min_cases}
    if finals:
        arr = np.asarray(finals)
        out.update(win_share=round(float((arr > 0).mean()), 3), mean_final_r=round(float(arr.mean()), 2),
                   median_final_r=round(float(np.median(arr)), 2))
    return out


def fitness_from_metrics(metrics: BacktestMetrics, min_trades: int) -> float:
    """
    Fitness = Profit Factor penalizado por pocas operaciones.

    Si hay menos de ``min_trades`` se multiplica por (trades / min_trades)^2,
    lo que hunde a las "curvas de 1 trade" sin quitar gradiente a la búsqueda.
    """
    if metrics.trades == 0:
        return 0.0
    penalty = min(1.0, metrics.trades / max(1, min_trades)) ** 2
    return float(metrics.profit_factor) * penalty


def span_weeks(cache: IndicatorCache, start: int, end: int) -> float | None:
    """Semanas de calendario entre la vela ``start`` y la ``end - 1`` (None sin fechas)."""
    if cache.epoch is None or end - start < 2:
        return None
    seconds = float(cache.epoch[min(end, len(cache)) - 1] - cache.epoch[start])
    return seconds / (7 * 86400) if seconds > 0 else None


def drawdown_factor(metrics: BacktestMetrics, limit: float) -> float:
    """
    Penalización por drawdown: 1 si el drawdown máximo no supera ``limit`` pérdidas
    medias; si lo supera, (limit / drawdown)^2. Así, a igual Profit Factor, gana la
    combinación con rachas de pérdidas más cortas. Sin límite (<= 0), 1.
    """
    if limit <= 0 or metrics.dd_losses <= limit:
        return 1.0
    return (limit / metrics.dd_losses) ** 2


def frequency_factor(trades: int, weeks: float | None, target: float) -> float:
    """
    Penalización por frecuencia: 1 si se alcanzan ``target`` operaciones por semana;
    si no, (frecuencia / objetivo)^2. Sin objetivo o sin fechas, 1.
    """
    if target <= 0 or not weeks:
        return 1.0
    return min(1.0, (trades / weeks) / target) ** 2


def fold_bounds(start: int, end: int, folds: int) -> list[tuple[int, int]]:
    """Divide [start, end) en ``folds`` tramos consecutivos de tamaño similar."""
    folds = max(1, int(folds))
    edges = np.linspace(start, end, folds + 1).astype(int)
    return [(int(a), int(b)) for a, b in zip(edges[:-1], edges[1:]) if b > a]


def make_fitness(
    cache: IndicatorCache, start: int, end: int, config: dict[str, Any]
) -> Callable[[dict[str, Any]], float]:
    """
    Crea la función de fitness (params -> float) para el rango indicado.

    Con ``fitness_folds`` = 1 el fitness es el PF penalizado de todo el rango.
    Con ``fitness_folds`` = k > 1 el rango de ENTRENAMIENTO se divide en k tramos
    consecutivos y el fitness es el PEOR de los k (cada tramo exige
    ``ceil(min_trades / k)`` operaciones). Así se premian combinaciones estables en
    todo el periodo, no las que tienen un pico de suerte en un solo tramo.
    Nunca se usan datos de validación (out-of-sample).

    Con ``optimize_drawdown`` el fitness de cada tramo se multiplica además por
    ``drawdown_factor`` (penaliza drawdowns de más de ``max_dd_losses`` pérdidas medias).

    Con ``min_trades_per_week`` > 0 el fitness de cada tramo se multiplica por
    ``frequency_factor``: la búsqueda prefiere combinaciones que operan al menos ese
    número de veces por semana (es una preferencia, no un requisito de aceptación).
    """
    min_trades = int(config.get("min_trades", _DEFAULTS["min_trades"]))
    target = float(config.get("min_trades_per_week", 0.0) or 0.0)
    dd_limit = float(config.get("max_dd_losses", 0.0) or 0.0) if config.get("optimize_drawdown") else 0.0
    space = build_search_space(config)
    folds = fold_bounds(start, end, int(config.get("fitness_folds", _DEFAULTS["fitness_folds"])))
    # ceil: la suma de mínimos por tramo nunca queda por debajo de min_trades
    min_trades_fold = max(1, math.ceil(min_trades / len(folds)))

    def _fitness(params: dict[str, Any]) -> float:
        # Sólo las claves presentes: SL/TP ausentes -> se usan los fijos de la configuración.
        p = normalize_params(params, {k: v for k, v in space.items() if k in params})
        if not params_are_valid(p):
            return 0.0  # slow <= fast: inválido
        def _score(a: int, b: int, needed: int) -> float:
            m = backtest(cache, p, a, b, config)
            return (fitness_from_metrics(m, needed) * frequency_factor(m.trades, span_weeks(cache, a, b), target)
                    * drawdown_factor(m, dd_limit))

        if len(folds) == 1:
            return _score(start, end, min_trades)
        return min(_score(a, b, min_trades_fold) for a, b in folds)

    return _fitness


# ---------------------------------------------------------------------------
# Backends de optimización
# ---------------------------------------------------------------------------
def _evolve_strategy_genome(
    fitness: Callable[[dict[str, Any]], float], pop: int, gens: int, seed: int | None,
    search_space: dict[str, tuple[type, float, float]],
) -> tuple[dict[str, Any], float]:
    """Optimiza con strategy-genome. Devuelve (mejores parámetros, fitness)."""
    from strategy_genome import evolve, space as sp

    space = {
        name: (sp.Int(int(lo), int(hi)) if kind is int else sp.Float(float(lo), float(hi)))
        for name, (kind, lo, hi) in search_space.items()
    }
    result = evolve(
        lambda genome: fitness(dict(genome.params)),
        space,
        population=pop,
        generations=gens,
        seed=seed,
        direction="maximize",
    )
    if result.best_params is None:
        raise RuntimeError("strategy-genome no devolvió ningún genoma válido")
    best = normalize_params(result.best_params, search_space)
    return best, fitness(best)


def _evolve_deap(
    fitness: Callable[[dict[str, Any]], float], pop: int, gens: int, seed: int | None,
    search_space: dict[str, tuple[type, float, float]],
) -> tuple[dict[str, Any], float]:
    """Optimiza con DEAP (algoritmo genético simple con elitismo)."""
    from deap import algorithms, base, creator, tools

    names = list(search_space)
    lows = [float(search_space[n][1]) for n in names]
    highs = [float(search_space[n][2]) for n in names]

    # creator.create registra clases globales: sólo una vez por proceso.
    if not hasattr(creator, "MT5BotFitnessMax"):
        creator.create("MT5BotFitnessMax", base.Fitness, weights=(1.0,))
    if not hasattr(creator, "MT5BotIndividual"):
        creator.create("MT5BotIndividual", list, fitness=creator.MT5BotFitnessMax)

    if seed is not None:
        random.seed(seed)  # DEAP usa el módulo random global
    rng = random.Random(seed)

    def _decode(ind: list[float]) -> dict[str, Any]:
        return normalize_params(dict(zip(names, ind)), search_space)

    def _clamp(ind: list[float]) -> list[float]:
        for k, (lo, hi) in enumerate(zip(lows, highs)):
            ind[k] = min(max(ind[k], lo), hi)
        return ind

    def _init() -> Any:
        return creator.MT5BotIndividual(rng.uniform(lo, hi) for lo, hi in zip(lows, highs))

    def _mate(a: Any, b: Any) -> tuple[Any, Any]:
        tools.cxBlend(a, b, alpha=0.3)
        return _clamp(a), _clamp(b)

    def _mutate(ind: Any) -> tuple[Any]:
        sigmas = [(hi - lo) * 0.1 for lo, hi in zip(lows, highs)]
        tools.mutGaussian(ind, mu=0.0, sigma=sigmas, indpb=0.3)
        return (_clamp(ind),)

    toolbox = base.Toolbox()
    toolbox.register("individual", _init)
    toolbox.register("population", tools.initRepeat, list, toolbox.individual)
    toolbox.register("evaluate", lambda ind: (fitness(_decode(ind)),))
    toolbox.register("mate", _mate)
    toolbox.register("mutate", _mutate)
    toolbox.register("select", tools.selTournament, tournsize=3)

    population = toolbox.population(n=pop)
    hof = tools.HallOfFame(1)
    algorithms.eaSimple(
        population, toolbox, cxpb=0.6, mutpb=0.3, ngen=gens, halloffame=hof, verbose=False
    )
    best = _decode(hof[0])
    return best, fitness(best)


def _run_backend(
    backend: str,
    fitness: Callable[[dict[str, Any]], float],
    pop: int,
    gens: int,
    seed: int | None,
    search_space: dict[str, tuple[type, float, float]] | None = None,
) -> tuple[dict[str, Any], float, str]:
    """Ejecuta el backend pedido (con fallback automático en modo 'auto')."""
    backend = (backend or "auto").lower()
    search_space = search_space or dict(STRATEGY_SPACES[DEFAULT_STRATEGY])
    if backend in ("auto", "strategy-genome", "strategy_genome"):
        try:
            best, fit = _evolve_strategy_genome(fitness, pop, gens, seed, search_space)
            return best, fit, "strategy-genome"
        except ImportError:
            if backend != "auto":
                raise
            logger.warning("strategy-genome no está instalado; usando DEAP como alternativa.")
        except Exception:
            if backend != "auto":
                raise
            logger.exception("strategy-genome falló; usando DEAP como alternativa.")
    if backend in ("auto", "deap"):
        best, fit = _evolve_deap(fitness, pop, gens, seed, search_space)
        return best, fit, "deap"
    raise ValueError(f"evolver_backend desconocido: {backend!r}")


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def parameter_stability(
    cache: IndicatorCache, params: dict[str, Any], start: int, end: int, config: dict[str, Any],
    samples: int = 8, spread: float = 0.10, seed: int | None = 0,
) -> dict[str, Any]:
    """
    Prueba de "meseta": evalúa ``samples`` variantes de ``params`` desplazando cada
    parámetro al azar hasta ±``spread`` de su rango. Unos parámetros robustos siguen
    ganando con valores vecinos; si solo funciona el valor exacto es un pico de suerte
    (sobreajuste). Devuelve el PF mediano y mínimo de los vecinos y la fracción con PF >= 1.
    """
    space = build_search_space(config)
    space.update({k: v for k, v in {**STRATEGY_SPACES[strategy_of(params)], **EXTRA_SPACE}.items()
                  if k in params and k not in space})
    keys = [k for k in params if k in space]
    rng = np.random.default_rng(seed)
    pfs: list[float] = []
    for _ in range(max(1, int(samples))):
        cand: dict[str, Any] = {}
        for k in keys:
            kind, lo, hi = space[k]
            if kind is int and hi - lo <= 1:  # genes sí/no (p. ej. ``confirm``): se mantienen
                cand[k] = params[k]
            else:
                cand[k] = float(params[k]) + float(rng.uniform(-spread, spread)) * (hi - lo)
        p = normalize_params(cand, {k: space[k] for k in keys})
        if params_are_valid(p):
            pfs.append(backtest(cache, p, start, end, config).profit_factor)
    if not pfs:
        return {"samples": 0, "median_pf": 0.0, "min_pf": 0.0, "profitable_share": 0.0}
    arr = np.asarray(pfs, dtype=float)
    return {
        "samples": len(pfs),
        "median_pf": round(float(np.median(arr)), 4),
        "min_pf": round(float(arr.min()), 4),
        "profitable_share": round(float((arr >= 1.0).mean()), 3),
    }


def monte_carlo(pnls: list[float], runs: int = 1000, seed: int | None = 0) -> dict[str, Any] | None:
    """
    Remuestreo (bootstrap) de las operaciones de validación: ``runs`` secuencias de la
    misma longitud elegidas al azar con reemplazo. Informa de la probabilidad de acabar
    en pérdidas y del drawdown típico y del peor 5%, medidos en "pérdidas medias"
    (con riesgo fijo por operación, 1 pérdida media ~ 1 x riesgo por operación).
    """
    arr = np.asarray(pnls, dtype=float)
    if len(arr) < 5:
        return None
    rng = np.random.default_rng(seed)
    sims = rng.choice(arr, size=(int(runs), len(arr)), replace=True)
    equity = sims.cumsum(axis=1)
    peak = np.maximum.accumulate(np.maximum(equity, 0.0), axis=1)
    dd = (peak - equity).max(axis=1)
    losses = arr[arr <= 0]
    unit = float(-losses.mean()) if len(losses) and losses.mean() < 0 else float(np.abs(arr).mean())
    unit = unit if unit > 0 else 1.0
    return {
        "runs": int(runs),
        "trades": int(len(arr)),
        "p_loss": round(float((equity[:, -1] <= 0).mean()), 3),
        "dd50_losses": round(float(np.percentile(dd, 50)) / unit, 1),
        "dd95_losses": round(float(np.percentile(dd, 95)) / unit, 1),
    }


def walk_forward_windows(n: int, train_ratio: float, k: int) -> list[tuple[int, int, int]]:
    """
    Ventanas walk-forward ancladas: [(fin_entreno, inicio_test, fin_test), ...].

    El tramo de validación (el ``1 - train_ratio`` final) se divide en ``k`` partes
    consecutivas; cada ventana entrena con todo lo anterior a su parte.
    """
    split = int(n * train_ratio)
    k = max(1, int(k))
    size = (n - split) // k
    out = []
    for i in range(k):
        t0 = split + i * size
        t1 = n if i == k - 1 else split + (i + 1) * size
        out.append((t0, t0, t1))
    return out


def evolve_parameters(
    df: pd.DataFrame,
    pop: int = 20,
    gens: int = 10,
    config: dict[str, Any] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """
    Evoluciona los parámetros y los valida con walk-forward.

    * ``validation_windows`` = 1: un solo corte (70% entrena / 30% valida); los
      parámetros elegidos son los del entrenamiento.
    * ``validation_windows`` = K > 1: walk-forward anclado con K ventanas. Cada una
      evoluciona con los datos anteriores y se valida con su tramo; se juntan todas
      las operaciones de validación. Si el proceso supera la validación, los
      parámetros para operar se evolucionan con TODO el historial (los más recientes).

    Criterios de aceptación: parámetros coherentes, suficientes operaciones,
    PF de entrenamiento >= ``min_pf_in_sample``, PF de validación >= ``min_pf_oos``
    y >= ``oos_pf_ratio_min`` x PF de entrenamiento (con tope ``IS_PF_REFERENCE_CAP``),
    y (con K > 1) al menos el 60%
    de las ventanas con PF >= 1. Con ``stability_check``, además, los parámetros
    vecinos (±10%) deben tener PF mediano >= 1 (ver ``parameter_stability``).
    El resultado incluye un Monte Carlo informativo de la validación (``monte_carlo``).

    :returns: dict con ``accepted``, ``reason``, ``params``, ``in_sample``,
        ``out_of_sample``, ``in_sample_folds``, ``windows``, ``backend``,
        ``strategy``, ``train_bars``, ``test_bars`` y ``validation``.
    """
    cfg = {**_DEFAULTS, **(config or {})}
    if seed is None:
        seed = cfg.get("evolver_seed")

    if df is None or len(df) < MIN_BARS:
        n = 0 if df is None else len(df)
        reason = f"datos insuficientes: {n} velas (mínimo {MIN_BARS})"
        logger.error("Evolución abortada: %s", reason)
        return {"accepted": False, "reason": reason, "params": None,
                "in_sample": None, "out_of_sample": None, "backend": None,
                "strategy": cfg.get("strategy")}

    cache = IndicatorCache(df, int(cfg["atr_period"]))
    n = len(cache)
    split = int(n * float(cfg["train_ratio"]))
    k = int(cfg.get("validation_windows", 1) or 1)
    space = build_search_space(cfg)
    backend_name = str(cfg["evolver_backend"])

    logger.info(
        "Evolucionando parámetros: estrategia %s | %d velas (train %d / test %d) | validación %s | "
        "pop=%d gens=%d | tramos de fitness=%d | SL/TP %s | ADX %s | horario %s | salida %s | backend=%s",
        cfg.get("strategy") or DEFAULT_STRATEGY, n, split, n - split,
        "1 corte" if k == 1 else f"walk-forward {k} ventanas", pop, gens, int(cfg["fitness_folds"]),
        "evolucionados" if cfg.get("evolve_sl_tp") else
        f"fijos ({cfg['sl_atr_mult']}x / {cfg['tp_atr_mult']}x ATR)",
        "sí" if cfg.get("regime_filter") else "no",
        " y ".join(h for h in (cfg.get("trading_hours"), cfg.get("session_hours")) if h) or "24 h",
        cfg.get("exit_management", "ninguna"), backend_name,
    )

    def _evolve(train_end: int, run_seed: int | None) -> tuple[dict[str, Any], float, str]:
        fitness = make_fitness(cache, 0, train_end, cfg)
        return _run_backend(backend_name, fitness, pop, gens, run_seed, space)

    windows_info: list[dict[str, Any]] = []
    if k <= 1:
        best, best_fit, backend = _evolve(split, seed)
        is_m = backtest(cache, best, 0, split, cfg)
        oos_m = backtest(cache, best, split, n, cfg)
        fold_range = (0, split)
        mean_is_pf = is_m.profit_factor
        positive_ok = True
    else:
        oos_pnls: list[float] = []
        is_pfs: list[float] = []
        for w, (train_end, t0, t1) in enumerate(walk_forward_windows(n, float(cfg["train_ratio"]), k)):
            wp, _wf, backend = _evolve(train_end, None if seed is None else int(seed) + w + 1)
            w_is = backtest(cache, wp, 0, train_end, cfg)
            w_oos = backtest(cache, wp, t0, t1, cfg)
            oos_pnls += w_oos.pnls
            is_pfs.append(w_is.profit_factor)
            windows_info.append({
                "train_end": train_end, "test_start": t0, "test_end": t1, "params": wp,
                "pf_is": round(w_is.profit_factor, 4), "trades_is": w_is.trades,
                "pf_oos": round(w_oos.profit_factor, 4), "trades_oos": w_oos.trades,
            })
        oos_m = metrics_from_pnls(oos_pnls, float(cfg["pf_cap"]))
        mean_is_pf = float(np.mean(is_pfs)) if is_pfs else 0.0
        positives = sum(1 for wi in windows_info if wi["trades_oos"] > 0 and wi["pf_oos"] >= 1.0)
        need = math.ceil(0.6 * k)
        positive_ok = positives >= need
        # Parámetros para operar: evolucionados con todo el historial.
        best, best_fit, backend = _evolve(n, seed)
        is_m = backtest(cache, best, 0, n, cfg)
        fold_range = (0, n)

    is_folds = [backtest(cache, best, a, b, cfg).to_dict()
                for a, b in fold_bounds(*fold_range, int(cfg["fitness_folds"]))]
    stability = (parameter_stability(cache, best, fold_range[0], fold_range[1], cfg,
                                     seed=0 if seed is None else int(seed))
                 if cfg.get("stability_check") and params_are_valid(best) else None)
    mc = monte_carlo(oos_m.pnls, seed=0 if seed is None else int(seed))

    reasons: list[str] = []
    if not params_are_valid(best):
        reasons.append(f"parámetros inválidos: {best}")
    if is_m.trades < int(cfg["min_trades"]):
        reasons.append(f"pocas operaciones in-sample ({is_m.trades} < {cfg['min_trades']})")
    if is_m.profit_factor < float(cfg["min_pf_in_sample"]):
        reasons.append(
            f"PF in-sample {is_m.profit_factor:.3f} < mínimo {float(cfg['min_pf_in_sample']):.3f}"
        )
    if oos_m.trades < int(cfg["min_trades_oos"]):
        reasons.append(f"pocas operaciones out-of-sample ({oos_m.trades} < {cfg['min_trades_oos']})")
    if oos_m.profit_factor < float(cfg.get("min_pf_oos", 0.0)):
        reasons.append(f"PF out-of-sample {oos_m.profit_factor:.3f} < mínimo {float(cfg['min_pf_oos']):.2f}")
    threshold = float(cfg["oos_pf_ratio_min"]) * min(mean_is_pf, IS_PF_REFERENCE_CAP)
    if oos_m.profit_factor < threshold:
        reasons.append(
            f"PF out-of-sample {oos_m.profit_factor:.3f} < {float(cfg['oos_pf_ratio_min']):.2f} x "
            f"PF in-sample ({threshold:.3f})"
        )
    if stability is not None and stability["median_pf"] < 1.0:
        reasons.append(
            f"parámetros frágiles: con valores vecinos (±10%) el PF mediano es "
            f"{stability['median_pf']:.3f} < 1"
        )
    if not positive_ok:
        positives = sum(1 for wi in windows_info if wi["trades_oos"] > 0 and wi["pf_oos"] >= 1.0)
        reasons.append(f"solo {positives} de {k} ventanas de validación con PF >= 1")

    accepted = not reasons
    reason = "validación walk-forward superada" if accepted else "; ".join(reasons)
    oos_days = None
    if "time" in cache.df.columns and n - split > 1:
        span = pd.to_datetime(cache.df["time"].iloc[n - 1]) - pd.to_datetime(cache.df["time"].iloc[split])
        oos_days = round(span.total_seconds() / 86400, 2)
    trades_per_week = (round(oos_m.trades / (oos_days / 7), 2) if oos_days and oos_days > 0 else None)
    result = {
        "accepted": accepted,
        "reason": reason,
        "params": best,
        "fitness_in_sample": round(best_fit, 6),
        "in_sample": is_m.to_dict(),
        "in_sample_folds": [
            {"profit_factor": f["profit_factor"], "trades": f["trades"]} for f in is_folds
        ],
        "out_of_sample": oos_m.to_dict(),
        "windows": windows_info,
        "validation": "1 corte" if k <= 1 else f"walk-forward {k} ventanas",
        "backend": backend,
        "strategy": strategy_of(best),
        "train_bars": split if k <= 1 else n,
        "test_bars": n - split,
        "oos_days": oos_days,
        "trades_per_week": trades_per_week,
        "stability": stability,
        "monte_carlo": mc,
    }
    log = logger.info if accepted else logger.warning
    log(
        "Resultado evolución [%s]: %s | params=%s | IS: PF=%.3f trades=%d (por tramo: %s) | "
        "OOS: PF=%.3f trades=%d%s",
        "ACEPTADO" if accepted else "DESCARTADO", reason, best,
        is_m.profit_factor, is_m.trades,
        ", ".join(f"{f['profit_factor']:.2f}/{f['trades']}" for f in is_folds),
        oos_m.profit_factor, oos_m.trades,
        (" | ventanas: " + ", ".join(f"{w['pf_oos']:.2f}/{w['trades_oos']}" for w in windows_info))
        if windows_info else "",
    )
    if stability is not None:
        logger.info("Estabilidad de parámetros (vecinos ±10%%): PF mediano %.3f, mínimo %.3f, "
                    "%.0f%% con PF >= 1", stability["median_pf"], stability["min_pf"],
                    100 * stability["profitable_share"])
    if mc is not None:
        logger.info("Monte Carlo (validación, %d remuestreos): prob. de acabar en pérdidas %.0f%% | "
                    "drawdown típico %.1f y peor 5%% %.1f pérdidas medias",
                    mc["runs"], 100 * mc["p_loss"], mc["dd50_losses"], mc["dd95_losses"])
    return result


__all__ = [
    "SEARCH_SPACE", "SLTP_SPACE", "STRATEGY_SPACES", "TREND_STRATEGIES", "parameter_stability",
    "monte_carlo", "similar_trades", "span_weeks", "frequency_factor", "drawdown_factor", "indicator_lines", "STRATEGY_LABELS", "DEFAULT_STRATEGY",
    "strategy_of", "warmup_bars", "describe_state", "walk_forward_windows", "metrics_from_pnls",
    "REGIME_SPACE", "EXIT_SPACES", "EXTRA_SPACE", "adx", "detect_session_hours", "asset_config", "build_search_space", "evolve_parameters", "backtest", "compute_signal", "signal_array",
    "IndicatorCache", "BacktestMetrics", "fitness_from_metrics", "make_fitness",
    "normalize_params", "params_are_valid", "fold_bounds", "sma", "rsi", "atr",
]
