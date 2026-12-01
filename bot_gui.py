"""
bot_gui.py
==========
Centro de control del MT5 Bot (tkinter, sin dependencias extra).

Pestañas:
* **Operación** (principal): todos los símbolos en una tabla, con interruptores
  *Activo* y *Simulación/REAL*, resumen de la cuenta y, a la derecha, el detalle
  del símbolo seleccionado (situación, posición, log y evolución).
* **Laboratorio**: escáner de combinaciones símbolo x timeframe x estrategia
  (``lab.py``) para decidir qué operar; "Activar seleccionados" crea los perfiles.
* **Estadísticas**: operaciones reales de los bots, curva de resultados y
  comparación con lo esperado en la validación.
* **Configuración general**: lo común a todos los símbolos (riesgo, horario,
  salidas, avisos...). Lo propio de cada símbolo se edita con "Editar…".

Uso:
    python bot_gui.py               (o start_bot.bat, que instala dependencias y lo abre)
    python bot_gui.py --autostart   (inicia los símbolos activos al abrir)

Cada bot es un proceso ``trading_bot.py --config risk_config_<perfil>.json``. La
ventana lee su salida y ``logs/status_<perfil>.json`` y lo detiene creando
``logs/stop_<perfil>.flag``.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Callable

from bot_common import (
    BASE_DIR, DEFAULT_CONFIG, LOG_DIR, MAIN_PROFILE, PROFILE_KEYS, PROFILE_NAME_RE,
    PROFILE_STRATEGIES, VALID_ASSET_CLASSES, VALID_EXIT_MODES, VALID_STRATEGIES, VALID_TIMEFRAMES, config_path_for, list_profiles,
    load_config, load_global_config, migrate_to_global, profile_paths, read_json,
    save_global_config, save_profile, setup_logging, validate_config, write_json_atomic,
)

logger = logging.getLogger("bot_gui")

# ---------------------------------------------------------------------------
# Estilo y textos
# ---------------------------------------------------------------------------
#: Paletas de color. Las constantes C_* de abajo apuntan a la paleta activa y se
#: reasignan al cambiar de tema (``set_palette``); el código las lee al dibujar.
PALETTES: dict[str, dict[str, str]] = {
    "claro": {
        "BG": "#eef1f5", "CARD": "#ffffff", "HEADER": "#1f2a37", "TEXT": "#1f2933", "MUTED": "#6b7785",
        "GREEN": "#1b7f3b", "RED": "#c62828", "ORANGE": "#b26a00", "BLUE": "#1565c0", "GREY": "#7a8591",
        "BORDER": "#d5dbe3", "BORDER2": "#b8c1cc", "GRID": "#e9edf2", "TIP": "#fffbe6",
        "NEUTRAL": "#e3e8ee", "OK_BG": "#e3f4e8", "WARN_BG": "#fdebd3", "FIELD": "#fefefe",
        "SELECT": "#cfe3fa", "TAB": "#dfe4ea", "TAB_OFF": "#e2e7ed", "HOVER": "#d3dbe5",
    },
    "oscuro": {
        "BG": "#161b22", "CARD": "#1f2630", "HEADER": "#0b0f14", "TEXT": "#e6edf3", "MUTED": "#8b98a5",
        "GREEN": "#56d364", "RED": "#ff7b72", "ORANGE": "#e3a33b", "BLUE": "#58a6ff", "GREY": "#8b949e",
        "BORDER": "#30363d", "BORDER2": "#4a5360", "GRID": "#262d36", "TIP": "#2d333b",
        "NEUTRAL": "#262d36", "OK_BG": "#16301f", "WARN_BG": "#3a2b12", "FIELD": "#0d1117",
        "SELECT": "#1f4f80", "TAB": "#262d36", "TAB_OFF": "#10151c", "HOVER": "#2b3441",
    },
}
THEME = "claro"
C_BG = C_CARD = C_HEADER = C_TEXT = C_MUTED = C_GREEN = C_RED = C_ORANGE = C_BLUE = C_GREY = ""
C_BORDER = C_BORDER2 = C_GRID = C_TIP = C_NEUTRAL = C_OK_BG = C_WARN_BG = C_FIELD = C_SELECT = C_TAB = ""
C_TAB_OFF = C_HOVER = ""


def set_palette(name: str) -> dict[str, str]:
    """
    Activa una paleta ('claro' u 'oscuro') reasignando las constantes C_*.
    Devuelve el mapa color anterior -> color nuevo (para recolorear lo ya dibujado).
    """
    global THEME
    name = name if name in PALETTES else "claro"
    old = PALETTES[THEME]
    new = PALETTES[name]
    THEME = name
    for key, value in new.items():
        globals()[f"C_{key}"] = value
    mapping: dict[str, str] = {}
    for key, value in old.items():
        mapping.setdefault(value.lower(), new[key])
    return mapping


def themed(color: str) -> str:
    """Traduce un color de la paleta clara (p. ej. fijado al importar) a la paleta activa."""
    if THEME == "claro" or not color:
        return color
    light = PALETTES["claro"]
    for key, value in light.items():
        if value.lower() == str(color).lower():
            return PALETTES[THEME][key]
    return color


set_palette("claro")

FONT = "Segoe UI"
F_BASE = (FONT, 10)
F_SMALL = (FONT, 9)
F_BOLD = (FONT, 10, "bold")
F_TITLE = (FONT, 15, "bold")
F_SUB = (FONT, 12, "bold")
F_CARD_TITLE = (FONT, 9, "bold")
F_BIG = (FONT, 14, "bold")
F_MONO = ("Consolas", 9)

EXIT_MEANING = {
    0: "detenido correctamente",
    1: "error inesperado (ver log)",
    2: "configuración inválida, símbolo inexistente o cuenta no DEMO",
    3: "no se pudo conectar con MetaTrader 5",
    4: "parámetros descartados por la validación (no opera)",
}

PHASES: dict[str, tuple[str, str]] = {
    "iniciando": ("Iniciando…", C_BLUE),
    "conectando": ("Conectando…", C_BLUE),
    "evolucionando": ("Evolucionando…", C_BLUE),
    "operando": ("Operando", C_GREEN),
    "sin_parametros": ("Sin parámetros (reintentará)", C_ORANGE),
    "pausado_rendimiento": ("Pausado por rendimiento", C_ORANGE),
    "detenido_perdida": ("Detenido por pérdida diaria", C_RED),
    "descartado": ("Descartado por validación", C_ORANGE),
    "error": ("Error", C_RED),
    "finalizado": ("Detenido", C_GREY),
}

STRATEGY_NAMES = {
    "cruce_medias": "Cruce de medias + RSI",
    "reversion_media": "Reversión a la media (Bollinger)",
    "ruptura": "Ruptura de rango",
    "retroceso": "Retroceso en tendencia",
    "compresion": "Compresión y ruptura",
    "auto": "Automática (la mejor validada)",
}
EXIT_NAMES = {"": "La general", "ninguna": "Solo SL/TP", "breakeven": "Break-even", "trailing": "Trailing",
              "dejar_correr": "Dejar correr"}
STRATEGY_SHORT = {"cruce_medias": "Cruce", "reversion_media": "Reversión", "ruptura": "Ruptura",
                  "retroceso": "Retroceso", "compresion": "Compresión", "auto": "Auto"}
ASSET_NAMES = {"auto": "Automático", "forex": "Forex", "indice": "Índice", "materia": "Materia prima",
               "cripto": "Cripto", "accion": "Acción", "otro": "Otro"}

PARAM_LABELS = {
    "fast": "Media rápida (velas)", "slow": "Media lenta (velas)",
    "rsi_buy": "RSI mínimo para comprar", "rsi_sell": "RSI máximo para vender",
    "bb_period": "Periodo Bollinger (velas)", "bb_std": "Ancho bandas (desv. típicas)",
    "rsi_low": "RSI máximo para comprar", "rsi_high": "RSI mínimo para vender",
    "lookback": "Rango de ruptura (velas)", "trend": "Media de tendencia (velas)",
    "confirm": "Esperar vuelta dentro de la banda (1 = sí)",
    "pb_rsi": "Retroceso: RSI(3) por debajo de", "pb_window": "Retroceso reciente (velas)",
    "squeeze_pct": "Compresión: percentil de volatilidad", "pen": "Margen de ruptura (× ATR)",
    "adx": "Nivel ADX (filtro de régimen)", "sl_mult": "Stop loss (× ATR)",
    "tp_mult": "Take profit (× ATR)", "be_mult": "Break-even al avanzar (× ATR)",
    "trail_mult": "Trailing a (× ATR)",
    "run_trigger": "Dejar correr: al % del TP", "run_extend": "Dejar correr: ampliar TP (× ATR)",
}

HOURS_PRESETS = ("24 h", "9-21", "10-19", "8-17", "15-23")
STOP_TIMEOUT_SECONDS = 20
MAX_LOG_LINES = 3000
LAB_RESULTS_PATH = LOG_DIR / "lab_results.json"
LAB_STOP_FLAG = LOG_DIR / "stop_lab.flag"
SCOUT_STATE_PATH = LOG_DIR / "scout_state.json"
SCOUT_DECISIONS_PATH = LOG_DIR / "scout_decisions.json"
SCOUT_NOW_FLAG = LOG_DIR / "scout_now.flag"
SCOUT_STOP_FLAG = LOG_DIR / "stop_scout.flag"


# ---------------------------------------------------------------------------
# Campos de la configuración general
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Field:
    """Un campo editable de la configuración general."""

    key: str
    label: str
    kind: str          # float | int | str | secret | bool | choice | combo | optint
    help: str = ""
    choices: tuple[str, ...] = ()


BASIC_GROUPS: list[tuple[str, list[Field]]] = [
    ("Riesgo", [
        Field("risk_percent", "Riesgo por operación (%)", "float", "% del equity que se arriesga en cada operación de cada símbolo"),
        Field("max_daily_loss_percent", "Pérdida diaria máxima (%)", "float", "Al alcanzarla, TODOS los bots dejan de abrir operaciones hasta el día siguiente"),
        Field("daily_loss_scope", "Pérdida diaria cuenta", "choice",
              "bots: solo el resultado de hoy de las operaciones de los bots (sus operaciones manuales no cuentan). "
              "cuenta: equity de toda la cuenta", ("bots", "cuenta")),
        Field("max_open_positions_total", "Máx. posiciones a la vez", "int", "Entre todos los símbolos. 0 = sin límite"),
        Field("min_lot", "Lote mínimo", "float", "Límite inferior de lote (además del del bróker)"),
        Field("max_lot", "Lote máximo", "float", "Límite superior de lote (forex, índices, materias…)"),
        Field("stock_max_lot", "Lote máximo acciones", "float",
              "En acciones 1 lote = 1 acción: límite de acciones por operación (sustituye a 'Lote máximo')"),
    ]),
    ("Horario y salidas", [
        Field("trading_hours", "Horario (hora servidor)", "combo",
              "Solo abre operaciones en ese horario del servidor del bróker (Pepperstone ≈ GMT+2/+3). "
              "'24 h' = siempre. '10-19' ≈ Londres + Nueva York", HOURS_PRESETS),
        Field("exit_management", "Gestión de la salida", "choice",
              "ninguna: solo SL/TP. breakeven: lleva el SL a la entrada al avanzar. trailing: el SL sigue al "
              "precio. dejar_correr: cerca del TP y con la tendencia a favor amplía el TP y pasa a trailing. "
              "Cada símbolo puede tener la suya (Editar…)", VALID_EXIT_MODES),
        Field("max_bars_in_trade", "Cerrar tras N velas", "int", "Cierre por tiempo. 0 = desactivado"),
        Field("exit_if_losing_bars", "Cerrar si tras N velas pierde", "int",
              "Salida si no avanza: cierra si después de N velas la operación sigue en pérdidas. 0 = desactivado"),
        Field("exit_on_opposite", "Cerrar con la señal contraria", "bool",
              "Cierra si la estrategia da la señal opuesta (y puede abrir la contraria)"),
        Field("min_trades_per_week", "Op. por semana deseadas", "float",
              "La evolución prefiere combinaciones que operen al menos estas veces por semana "
              "(penaliza las que operan menos). Más alto = más operaciones, pero cada una con menos "
              "ventaja. 0 = sin preferencia"),
        Field("regime_filter", "Filtro de régimen (ADX)", "bool", "Estrategias de tendencia solo con ADX alto; reversión solo con ADX bajo (nivel evolucionado)"),
        Field("evolve_sl_tp", "Evolucionar SL, TP y salida", "bool", "El algoritmo elige los multiplicadores de stop loss, take profit, break-even y trailing"),
    ]),
    ("Cuenta, inicio y avisos", [
        Field("require_demo", "Solo cuenta DEMO", "bool", "Los bots no arrancan si la cuenta conectada no es demo "
              "(Laboratorio, Explorador y gráficos solo leen datos y funcionan con cualquier cuenta)"),
        Field("autostart_bots", "Iniciar símbolos activos al abrir", "bool", "Al abrir el Centro de control arranca los símbolos marcados como Activo"),
        Field("telegram_token", "Telegram: token del bot", "secret", "Opcional. Créelo con @BotFather en Telegram"),
        Field("telegram_chat_id", "Telegram: chat id", "str", "Opcional. Su id de chat (p. ej. con @userinfobot)"),
        Field("terminal_path", "Ruta terminal64.exe", "str", "Opcional, si hay varias instalaciones de MT5"),
    ]),
    ("Actualización y apariencia", [
        Field("theme", "Tema de la ventana", "choice",
              "claro u oscuro. Se aplica al guardar, sin cerrar la ventana", ("claro", "oscuro")),
        Field("status_refresh_seconds", "Precios y resultados cada (s)", "int",
              "Cada cuántos segundos los bots en marcha actualizan precio, posiciones, resultado y "
              "cuenta en esta ventana. 0 = solo en cada revisión completa"),
        Field("loop_seconds", "Revisar el mercado cada (s)", "int",
              "Revisión completa del bot: señales, spread, noticias, gestión de posiciones (break-even, "
              "trailing). Además revisa siempre justo después de cada cierre de vela"),
        Field("news_refresh_hours", "Descargar calendario cada (h)", "int",
              "El calendario de noticias se comparte entre todos los bots (una descarga para todos)"),
    ]),
    ("Noticias y correlación", [
        Field("news_filter", "Pausa por noticias económicas", "bool",
              "No abre operaciones cerca de noticias de las divisas del símbolo (EURUSD: EUR y USD; "
              "US500 y oro: USD). Calendario de Forex Factory, descargado por internet"),
        Field("news_impact", "Noticias que cuentan", "choice",
              "alto: solo alto impacto (empleo, IPC, bancos centrales…). medio: también impacto medio",
              ("alto", "medio")),
        Field("news_minutes_before", "Minutos antes", "int", "Sin abrir operaciones desde N minutos antes"),
        Field("news_minutes_after", "Minutos después", "int", "…hasta N minutos después de la noticia"),
        Field("news_protect", "Proteger posiciones antes de la noticia", "bool",
              "Al empezar la pausa previa a una noticia: si va ganando, SL a la entrada (break-even)"),
        Field("news_protect_losing", "…y si va perdiendo", "choice",
              "mantener: se deja con su SL. cerrar: se cierra antes de la noticia", ("mantener", "cerrar")),
        Field("news_close_positions", "Cerrar posiciones antes de la noticia", "bool",
              "Cierra las posiciones del bot al entrar en la ventana previa a la noticia"),
        Field("correlation_filter", "Control de correlación", "bool",
              "No abre si ya hay posiciones de los bots en símbolos muy correlacionados en la misma "
              "dirección (p. ej. comprar EURUSD y GBPUSD, o US500 y US30)"),
        Field("correlation_threshold", "Correlación desde", "float",
              "|correlación| de los rendimientos H1 (últimas 500 velas) a partir de la cual dos símbolos "
              "se consideran ligados. 0.8 = muy parecidos"),
        Field("max_correlated_positions", "Máx. posiciones correlacionadas", "int",
              "Posiciones a la vez dentro de un grupo correlacionado en la misma dirección. 1 = solo una"),
    ]),
    ("Riesgo adaptativo y copias", [
        Field("adaptive_risk", "Reducir riesgo tras pérdidas seguidas", "bool",
              "Tras una racha de pérdidas REALES de un símbolo, ese símbolo arriesga menos por operación. "
              "Una operación ganadora devuelve el riesgo normal"),
        Field("adaptive_risk_after", "A partir de N pérdidas seguidas", "int", "2 = desde la segunda pérdida seguida"),
        Field("adaptive_risk_factor", "Multiplicar el riesgo por", "float",
              "Por cada pérdida desde ahí: 0.5 = la mitad (2 pérdidas -> 50 %, 3 -> 25 %…)"),
        Field("adaptive_risk_min", "Riesgo mínimo (fracción)", "float",
              "Nunca por debajo de esta fracción del riesgo normal (0.25 = 25 %). Si el lote mínimo del "
              "bróker supera ese riesgo, la operación no se abre"),
        Field("auto_backup", "Copia de seguridad diaria automática", "bool",
              "Al abrir el Centro de control, una copia al día en la carpeta 'backups'"),
        Field("backups_keep", "Copias automáticas a conservar", "int", "Las manuales no se borran nunca"),
    ]),
]
ADVANCED_GROUPS: list[tuple[str, list[Field]]] = [
    ("Evolución", [
        Field("history_bars", "Velas de historial", "int", "Velas para evolucionar y validar"),
        Field("population", "Población", "int", "Combinaciones por generación"),
        Field("generations", "Generaciones", "int", "Iteraciones del algoritmo genético"),
        Field("evolver_seed", "Semilla", "optint", "Vacío = aleatoria. Con un número, el resultado es reproducible"),
        Field("evolver_backend", "Motor genético", "choice", "auto usa strategy-genome y, si falla, deap",
              ("auto", "strategy-genome", "deap")),
        Field("lab_workers", "Procesos del laboratorio", "int", "0 = automático (núcleos del PC − 1)"),
    ]),
    ("Validación", [
        Field("validation_windows", "Ventanas walk-forward", "int", "1 = un solo corte 70/30. 3 = más estricto y fiable"),
        Field("train_ratio", "Proporción entrenamiento", "float", "0.7 = 70% entrena / 30% valida"),
        Field("min_pf_oos", "PF validación mínimo", "float", "Profit Factor mínimo en validación (1.0 = no perder)"),
        Field("oos_pf_ratio_min", "PF validación / entreno mín.", "float", "Descarta si PF validación < ratio × PF entrenamiento"),
        Field("min_pf_in_sample", "PF entrenamiento mínimo", "float", "Profit Factor mínimo en el entrenamiento"),
        Field("min_trades", "Mín. operaciones (entreno)", "int", "Menos operaciones penaliza y descarta"),
        Field("min_trades_oos", "Mín. operaciones (validación)", "int", "Mínimo de operaciones de validación"),
        Field("fitness_folds", "Tramos de fitness", "int", "Puntúa por el peor tramo del entrenamiento (1 = desactivado)"),
        Field("optimize_drawdown", "Optimizar también el drawdown", "bool",
              "Además del Profit Factor, penaliza las combinaciones con rachas de pérdidas largas"),
        Field("max_dd_losses", "Drawdown tolerado (pérdidas medias)", "float",
              "Drawdown máximo sin penalización, medido en pérdidas medias (~ veces el riesgo por operación). "
              "Por encima, el fitness baja con el cuadrado del exceso"),
        Field("stability_check", "Rechazar parámetros frágiles", "bool",
              "Prueba valores vecinos (±10%) de los parámetros elegidos: si con ellos se pierde "
              "dinero, era un pico de suerte y se descarta"),
        Field("commission_per_trade", "Comisión por operación (precio)", "float", "Se suma al spread histórico en el backtest"),
        Field("stock_commission_pct", "Comisión acciones (fracción)", "float",
              "Acciones: comisión estimada ida y vuelta como fracción del precio (0.001 = 0,1 %). "
              "Cada símbolo puede fijar la suya en Editar…"),
    ]),
    ("Ejecución", [
        Field("sl_atr_mult", "Stop loss fijo (× ATR)", "float", "Solo si no se evolucionan SL/TP"),
        Field("tp_atr_mult", "Take profit fijo (× ATR)", "float", "Solo si no se evolucionan SL/TP"),
        Field("be_atr_mult", "Break-even fijo (× ATR)", "float", "Solo si no se evoluciona"),
        Field("trail_atr_mult", "Trailing fijo (× ATR)", "float", "Solo si no se evoluciona"),
        Field("run_trigger", "Dejar correr: % del TP", "float",
              "Fracción del TP alcanzada para ampliarlo (0.8 = 80 %). Solo si no se evoluciona"),
        Field("run_extend_atr", "Dejar correr: ampliar TP (× ATR)", "float", "Solo si no se evoluciona"),
        Field("atr_period", "Periodo ATR", "int", "Velas del ATR"),
        Field("heartbeat_seconds", "Mensaje de espera cada (s)", "int", "0 = sin mensajes de espera"),
        Field("deviation", "Deslizamiento máx. (puntos)", "int", "Desviación permitida al enviar órdenes"),
        Field("close_positions_on_error", "Cerrar posiciones si hay error", "bool", "Ante un error inesperado cierra las posiciones del símbolo"),
    ]),
    ("Seguimiento", [
        Field("auto_disable_pf", "Pausar si PF real <", "float", "Pausa un símbolo cuyo PF real con los parámetros actuales cae por debajo. 0 = nunca"),
        Field("auto_disable_min_trades", "…tras N operaciones", "int", "Operaciones reales mínimas antes de evaluar"),
        Field("reevolve_hours", "Re-evolucionar cada (h)", "int", "Busca parámetros nuevos periódicamente (sin posición abierta). 0 = nunca. Si la nueva búsqueda falla, se conservan los actuales mientras sigan funcionando"),
        Field("retry_evolve_hours", "Reintentar si se descarta (h)", "int",
              "Si la validación descarta los parámetros (al iniciar o después), el bot sigue en marcha sin "
              "operar y vuelve a buscar cada N horas. 0 = el bot se detiene"),
        Field("health_check_hours", "Revisar parámetros cada (h)", "int",
              "Comprueba los parámetros con las velas nuevas (operaciones simuladas). Si su PF cae bajo "
              "'Pausar si PF real <', re-evoluciona sin esperar. 0 = nunca"),
        Field("news_url", "URL del calendario", "str", "JSON semanal con el formato de Forex Factory"),
        Field("reuse_evolution", "Reutilizar parámetros al reiniciar", "bool",
              "Al iniciar, usa los parámetros aceptados recientes (misma configuración) en vez de buscar "
              "de nuevo: arranque inmediato y sin 'repetir hasta que salga'"),
    ]),
]
ALL_FIELDS: list[Field] = [f for _, g in BASIC_GROUPS + ADVANCED_GROUPS for f in g]

_FLOAT_RE = re.compile(r"^\d*\.?\d*$")
_INT_RE = re.compile(r"^\d*$")

#: Términos en español -> cómo suelen aparecer en los nombres/descripciones del bróker.
SEARCH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "oro": ("gold", "xau"), "plata": ("silver", "xag"), "petroleo": ("oil", "wti", "brent", "crude"),
    "petróleo": ("oil", "wti", "brent", "crude"), "crudo": ("oil", "wti", "brent", "crude"),
    "gas": ("natgas", "ngas"), "sp500": ("us500", "spx"), "s&p": ("us500", "spx"),
    "nasdaq": ("nas", "ustec", "us100"), "dow": ("us30", "wall"), "dax": ("ger", "de40", "de30"),
    "bitcoin": ("btc",), "ethereum": ("eth",), "euro": ("eur",), "dolar": ("usd",), "dólar": ("usd",),
    "libra": ("gbp",), "yen": ("jpy",), "franco": ("chf",), "cobre": ("copper",),
}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def fmt(value: Any, spec: str = "{:.2f}", empty: str = "—") -> str:
    """Formatea un número o devuelve un guion si no hay dato."""
    if value is None or value == "":
        return empty
    try:
        return spec.format(value)
    except (ValueError, TypeError):
        return str(value)


def fmt_price(value: Any) -> str:
    """Precio con hasta 6 cifras significativas."""
    return fmt(value, "{:.6g}")


def round_sig(value: float, digits: int = 2) -> float:
    """Redondea a ``digits`` cifras significativas (0.000237 -> 0.00024)."""
    if value <= 0:
        return value
    import math

    return round(value, -int(math.floor(math.log10(value))) + digits - 1)


def python_for_children() -> str:
    """Intérprete para lanzar procesos (python.exe aunque la GUI corra con pythonw.exe)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return str(exe)


def pythonw_executable() -> str:
    """pythonw.exe (sin consola) si existe; si no, el intérprete actual."""
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate) if candidate.exists() else str(exe)


def lab_key(r: dict[str, Any]) -> str:
    """Identificador de una fila del laboratorio (incluye el modo de salida si se comparó)."""
    key = f"{r['symbol']}|{r['timeframe']}|{r['strategy']}"
    return key + f"|{r.get('exit')}" if r.get("exit_compared") else key


def describe_params(params: dict[str, Any] | None) -> str:
    """Resumen legible de los parámetros evolucionados (según la estrategia)."""
    if not params:
        return "—"
    if "bb_period" in params:
        text = (f"Bollinger {params.get('bb_period')} × {fmt(params.get('bb_std'), '{:.2f}')} · "
                f"RSI < {fmt(params.get('rsi_low'), '{:.1f}')} compra / "
                f"> {fmt(params.get('rsi_high'), '{:.1f}')} venta")
        if int(params.get("confirm") or 0):
            text += " · con confirmación"
    elif "squeeze_pct" in params:
        text = (f"Compresión (percentil {fmt(params.get('squeeze_pct'), '{:.0%}')}) y ruptura de "
                f"{params.get('lookback')} velas + {fmt(params.get('pen'), '{:.2f}')}× ATR · "
                f"tendencia SMA {params.get('trend')}")
    elif "pb_rsi" in params:
        text = (f"Tendencia SMA {params.get('trend')} · retroceso RSI(3) < "
                f"{fmt(params.get('pb_rsi'), '{:.0f}')} en {params.get('pb_window')} velas")
    elif "lookback" in params:
        text = f"Ruptura de {params.get('lookback')} velas · tendencia SMA {params.get('trend')}"
    else:
        text = (f"Medias {params.get('fast')}/{params.get('slow')} · "
                f"RSI > {fmt(params.get('rsi_buy'), '{:.1f}')} compra / "
                f"< {fmt(params.get('rsi_sell'), '{:.1f}')} venta")
    if "adx" in params:
        text += f" · ADX {fmt(params.get('adx'), '{:.0f}')}"
    if "sl_mult" in params:
        text += (f" · SL {fmt(params.get('sl_mult'), '{:.2f}')}× / "
                 f"TP {fmt(params.get('tp_mult'), '{:.2f}')}× ATR")
    if "be_mult" in params:
        text += f" · BE {fmt(params.get('be_mult'), '{:.2f}')}×"
    if "run_trigger" in params:
        text += (f" · dejar correr al {fmt(params.get('run_trigger'), '{:.0%}')} del TP "
                 f"(+{fmt(params.get('run_extend'), '{:.2f}')}× ATR)")
    if "trail_mult" in params:
        text += f" · trailing {fmt(params.get('trail_mult'), '{:.2f}')}×"
    return text


def profile_name_for_symbol(symbol: str, timeframe: str, existing: set[str],
                            strategy: str | None = None) -> str | None:
    """Nombre de perfil libre: 'gbpusd', 'gbpusd_m5' o 'gbpusd_m5_ruptura'."""
    base = re.sub(r"[^a-z0-9_-]+", "_", symbol.lower()).strip("_-")[:20] or "simbolo"
    options = [base, f"{base}_{timeframe.lower()}"]
    if strategy:
        options.append(f"{base}_{timeframe.lower()}_{STRATEGY_SHORT.get(strategy, strategy)[:8].lower()}")
    for name in options:
        name = re.sub(r"[^a-z0-9_-]+", "_", name)[:31]
        if name != MAIN_PROFILE and PROFILE_NAME_RE.match(name) and name not in existing:
            return name
    return None


def symbol_matches(item: dict[str, Any], query: str) -> bool:
    """True si TODAS las palabras de la búsqueda aparecen en el nombre o la descripción."""
    text = f"{item.get('name', '')} {item.get('description', '')} {item.get('path', '')}".lower()
    for word in query.lower().split():
        options = (word,) + SEARCH_SYNONYMS.get(word, ())
        if not any(opt in text for opt in options):
            return False
    return True


# Las tareas que solo leen datos (lista de símbolos, gráfico, estadísticas, diagnóstico, spread)
# nunca envían órdenes: funcionan también con una cuenta REAL aunque esté marcado "Solo cuenta DEMO".
# Esa opción sigue impidiendo que los bots arranquen en una cuenta real.
READ_ONLY_DEMO = False


def with_mt5(require_demo: bool, terminal_path: str | None,
             task: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
    """
    Conecta a MT5 (en un hilo aparte), ejecuta ``task(mt5_connector)`` y desconecta.
    Devuelve el dict de la tarea con ``ok`` o ``{"ok": False, "error": ...}``.
    """
    try:
        import mt5_connector as mt5c  # import diferido: la ventana abre aunque falte MT5

        if not mt5c.connect_mt5_with_retry(max_retries=2, wait_seconds=1, require_demo=require_demo,
                                           terminal_path=terminal_path or None):
            return {"ok": False, "error": "No se pudo conectar. ¿Está MT5 abierto y con sesión iniciada?"}
        out = task(mt5c)
        out.setdefault("ok", True)
        return out
    except SystemExit as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - se muestra en la ventana
        logger.exception("Error con MT5")
        return {"ok": False, "error": f"Error: {exc}"}
    finally:
        try:
            import mt5_connector as mt5c

            mt5c.safe_shutdown()
        except Exception:  # noqa: BLE001
            pass


def startup_shortcut_path() -> Path | None:
    """Acceso del Centro de control en la carpeta Inicio de Windows (None fuera de Windows)."""
    appdata = os.environ.get("APPDATA")
    if os.name != "nt" or not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "MT5Bot.cmd"


def _mtime(path: Path) -> float:
    """Fecha de modificación de un archivo (0 si no existe)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def read_json_line(line: str) -> dict[str, Any] | None:
    """Parsea una línea JSON (None si está corrupta)."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def profile_config(name: str) -> dict[str, Any] | None:
    """Configuración efectiva de un perfil (general + propia), o None si es inválida."""
    try:
        return load_config(config_path_for(name))
    except (ValueError, FileNotFoundError):
        return None


def next_magic() -> int:
    """Magic number libre (el mayor existente + 1)."""
    magics = [(read_json(config_path_for(n)) or {}).get("magic") for n in list_profiles()]
    return max([m for m in magics if isinstance(m, int)] + [20250100]) + 1


def status_is_fresh(st: dict[str, Any], seconds: int = 180) -> bool:
    """True si el estado se actualizó hace menos de ``seconds`` segundos."""
    try:
        return (datetime.now() - datetime.fromisoformat(st["updated"])).total_seconds() < seconds
    except (KeyError, TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Widgets auxiliares
# ---------------------------------------------------------------------------
class Tooltip:
    """Ayuda emergente al pasar el ratón por un widget."""

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget, self.text = widget, text
        self.tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event: Any = None) -> None:
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=C_TIP, fg=C_TEXT, font=F_SMALL, relief="solid",
                 borderwidth=1, padx=6, pady=3, wraplength=340, justify="left").pack()

    def _hide(self, _event: Any = None) -> None:
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Card(tk.Frame):
    """Tarjeta blanca con título, valor principal y líneas secundarias."""

    def __init__(self, master: tk.Widget, title: str, lines: int = 2) -> None:
        super().__init__(master, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1,
                         padx=12, pady=8)
        tk.Label(self, text=title.upper(), bg=C_CARD, fg=C_MUTED, font=F_CARD_TITLE,
                 anchor="w").pack(fill="x")
        self.main = tk.Label(self, text="—", bg=C_CARD, fg=C_TEXT, font=F_BIG, anchor="w", justify="left")
        self.main.pack(fill="x", pady=(2, 2))
        self.lines: list[tk.Label] = []
        for _ in range(lines):
            lbl = tk.Label(self, text="", bg=C_CARD, fg=C_MUTED, font=F_SMALL, anchor="w",
                           justify="left", wraplength=260)
            lbl.pack(fill="x")
            self.lines.append(lbl)

    def set(self, main: str, color: str = "", *lines: tuple[str, str] | str) -> None:
        """Actualiza el texto principal y las líneas secundarias (texto o (texto, color))."""
        self.main.configure(text=main, fg=themed(color) or C_TEXT)
        for i, lbl in enumerate(self.lines):
            item = lines[i] if i < len(lines) else ""
            text, col = (item, C_MUTED) if isinstance(item, str) else item
            lbl.configure(text=text, fg=themed(col))


#: Números negativos dentro de un texto del log (no fechas como 2026-11-26 ni el "límite -3%").
NEG_NUMBER_RE = re.compile(r"(?<![\w.:/-])(?<!límite )-\d[\d,]*(?:\.\d+)?%?")


def sign_color(value: float | None, neutral: str = "") -> str:
    """Rojo si es negativo, verde si es positivo, ``neutral`` si es cero o desconocido."""
    neutral = themed(neutral) or C_TEXT
    if value is None:
        return neutral
    return C_RED if value < 0 else (C_GREEN if value > 0 else neutral)


def make_tree(master: tk.Widget, columns: list[tuple[str, str, int, str]], height: int = 8) -> ttk.Treeview:
    """Crea un Treeview con scroll. columns = [(id, título, ancho, alineación)]."""
    frame = ttk.Frame(master)
    tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height)
    for cid, title, width, anchor in columns:
        tree.heading(cid, text=title)
        tree.column(cid, width=width, anchor=anchor, stretch=True)
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    tree.frame = frame  # type: ignore[attr-defined]
    color_tree_tags(tree)
    _TREES.append(tree)
    return tree


#: Tablas creadas (para recolorear sus etiquetas al cambiar de tema).
_TREES: list[ttk.Treeview] = []


def color_tree_tags(tree: ttk.Treeview) -> None:
    """Colores de las etiquetas de estado de una tabla según la paleta activa."""
    for tag, color in (("ok", C_GREEN), ("bad", C_RED), ("warn", C_ORANGE), ("idle", C_GREY),
                       ("info", C_BLUE)):
        tree.tag_configure(tag, foreground=color)


class Toast(tk.Toplevel):
    """Aviso emergente en la esquina inferior derecha (se cierra solo o con un clic)."""

    active: list[Toast] = []

    def __init__(self, master: tk.Tk, title: str, text: str, color: str = "",
                 seconds: int = 8) -> None:
        super().__init__(master)
        color = themed(color) or C_BLUE
        self.wm_overrideredirect(True)
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(self, bg=C_CARD, highlightbackground=C_BORDER2, highlightthickness=1)
        frame.pack(fill="both", expand=True)
        tk.Frame(frame, bg=color, width=6).pack(side="left", fill="y")
        body = tk.Frame(frame, bg=C_CARD, padx=10, pady=8)
        body.pack(side="left", fill="both", expand=True)
        tk.Label(body, text=title, bg=C_CARD, fg=color, font=F_BOLD, anchor="w").pack(fill="x")
        tk.Label(body, text=text, bg=C_CARD, fg=C_TEXT, font=F_SMALL, anchor="w", justify="left",
                 wraplength=300).pack(fill="x")
        for w in (self, frame, body):
            w.bind("<Button-1>", lambda _e: self.close())
        while len(Toast.active) >= 4:  # como máximo 4 avisos visibles
            Toast.active[0].close()
        Toast.active.append(self)
        self.update_idletasks()
        width, height = 340, max(64, self.winfo_reqheight())
        index = len(Toast.active) - 1
        x = self.winfo_screenwidth() - width - 16
        y = self.winfo_screenheight() - (height + 10) * (index + 1) - 50
        self.geometry(f"{width}x{height}+{x}+{max(0, y)}")
        self.after(seconds * 1000, self.close)

    def close(self) -> None:
        if self in Toast.active:
            Toast.active.remove(self)
        try:
            self.destroy()
        except tk.TclError:
            pass


class EquityChart(tk.Canvas):
    """Curva de resultado acumulado de las operaciones (dibujada a mano, sin librerías)."""

    def __init__(self, master: tk.Widget, height: int = 220) -> None:
        super().__init__(master, height=height, bg=C_CARD, highlightthickness=1,
                         highlightbackground=C_BORDER)
        self.values: list[float] = []
        self.labels: list[str] = []
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_data(self, labels: list[str], profits: list[float]) -> None:
        """labels/profits en orden cronológico; se dibuja el acumulado."""
        total, acc = 0.0, []
        for p in profits:
            total += p
            acc.append(total)
        self.values, self.labels = acc, labels
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        w, h = max(self.winfo_width(), 200), max(self.winfo_height(), 120)
        pad_l, pad_r, pad_t, pad_b = 60, 16, 16, 26
        if not self.values:
            self.create_text(w / 2, h / 2, text="Sin operaciones cerradas en el periodo",
                             fill=C_MUTED, font=F_BASE)
            return
        vals = [0.0] + self.values
        lo, hi = min(vals), max(vals)
        if hi - lo < 1e-9:
            hi, lo = hi + 1, lo - 1
        sx = (w - pad_l - pad_r) / max(1, len(vals) - 1)

        def y(v: float) -> float:
            return pad_t + (hi - v) / (hi - lo) * (h - pad_t - pad_b)

        for v in (lo, (lo + hi) / 2, hi):
            self.create_line(pad_l, y(v), w - pad_r, y(v), fill=C_GRID)
            self.create_text(pad_l - 6, y(v), text=f"{v:+.0f}", anchor="e",
                             fill=C_RED if v < 0 else C_MUTED, font=F_SMALL)
        self.create_line(pad_l, y(0), w - pad_r, y(0), fill=C_BORDER2, dash=(3, 3))
        pts = [(pad_l + i * sx, y(v)) for i, v in enumerate(vals)]
        color = C_GREEN if vals[-1] >= 0 else C_RED
        # Cada tramo en rojo si termina por debajo de cero (acumulado negativo) y en verde si no.
        for (x0, y0), (x1, y1), v in zip(pts[:-1], pts[1:], vals[1:]):
            seg = C_RED if v < 0 else C_GREEN
            self.create_line(x0, y0, x1, y1, fill=seg, width=2)
        for (px, py), v in zip(pts[1:], vals[1:]):
            dot = C_RED if v < 0 else C_GREEN
            self.create_oval(px - 2, py - 2, px + 2, py + 2, fill=dot, outline=dot)
        self.create_text(w - pad_r, pad_t, text=f"Acumulado {vals[-1]:+.2f}", anchor="ne",
                         fill=color, font=F_BOLD)
        if self.labels:
            self.create_text(pad_l, h - 6, text=self.labels[0], anchor="sw", fill=C_MUTED, font=F_SMALL)
            self.create_text(w - pad_r, h - 6, text=self.labels[-1], anchor="se", fill=C_MUTED, font=F_SMALL)


class SymbolBrowser(tk.Toplevel):
    """
    Buscador de símbolos del bróker.

    * ``mode="create"``: selección múltiple + timeframe, estrategia y simulación
      -> crear un perfil por símbolo.
    * ``mode="pick"``: selección múltiple, devuelve solo los símbolos (laboratorio).
    * ``mode="single"``: elegir un único símbolo.
    """

    def __init__(self, master: tk.Tk, symbols: list[dict[str, Any]], mode: str,
                 existing: set[str], timeframe: str = "M15", strategy: str = "ruptura") -> None:
        super().__init__(master)
        self.mode = mode
        multi = mode in ("create", "pick")
        self.title("Buscador de símbolos" + (" — crear símbolos" if mode == "create" else ""))
        self.configure(bg=C_BG, padx=14, pady=12)
        self.geometry("920x600")
        self.minsize(760, 480)
        self.transient(master)
        self.symbols = symbols
        self.by_name = {d["name"]: d for d in symbols}
        self.existing = existing
        self.result: dict[str, Any] | None = None
        self._after_id: str | None = None
        self._shown = 0

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Buscar:", font=F_BOLD).pack(side="left")
        self.query = tk.StringVar()
        entry = ttk.Entry(top, textvariable=self.query, width=30)
        entry.pack(side="left", padx=(6, 14))
        entry.focus_set()
        ttk.Label(top, text="Categoría:").pack(side="left")
        cats = sorted({d["category"] for d in symbols}, key=str.lower)
        self.category = tk.StringVar(value="Todas")
        ttk.Combobox(top, textvariable=self.category, values=["Todas"] + cats, state="readonly",
                     width=18).pack(side="left", padx=6)
        ttk.Label(top, text="Tipo:").pack(side="left", padx=(8, 0))
        self.asset = tk.StringVar(value="Todos")
        ttk.Combobox(top, textvariable=self.asset, state="readonly", width=12,
                     values=["Todos"] + [ASSET_NAMES[a] for a in VALID_ASSET_CLASSES if a != "auto"]).pack(
            side="left", padx=6)
        self.only_tradable = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Solo operables", variable=self.only_tradable).pack(side="left", padx=8)
        ttk.Label(self, text="Escriba parte del nombre o la descripción, en inglés o español: eur, jpy, "
                             "oro, nasdaq, dax, bitcoin…"
                  + ("  ·  Ctrl/Mayús + clic para elegir varios." if multi else "  ·  Doble clic para elegir."),
                  style="Muted.TLabel").pack(fill="x", pady=(6, 6))

        self.tree = make_tree(self, [
            ("name", "Símbolo", 110, "w"), ("desc", "Descripción", 300, "w"),
            ("cat", "Categoría", 110, "w"), ("type", "Tipo", 90, "w"), ("spread", "Spread actual", 95, "e"),
            ("lot", "Lote mín.", 65, "e"), ("note", "", 130, "w")], height=14)
        self.tree.configure(selectmode="extended" if multi else "browse")
        self.tree.frame.pack(fill="both", expand=True)
        self.tree.tag_configure("existing", foreground=C_GREY)
        self.tree.tag_configure("visible", foreground=C_BLUE)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_count())
        self.tree.bind("<Double-1>", lambda _e: self._ok())
        self.count = ttk.Label(self, text="", style="Muted.TLabel")
        self.count.pack(fill="x", pady=(6, 0))

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(10, 0))
        if mode == "create":
            ttk.Label(bottom, text="Timeframe:").pack(side="left")
            self.tf = tk.StringVar(value=timeframe)
            ttk.Combobox(bottom, textvariable=self.tf, values=list(VALID_TIMEFRAMES), state="readonly",
                         width=6).pack(side="left", padx=(4, 10))
            ttk.Label(bottom, text="Estrategia:").pack(side="left")
            self.strategy = tk.StringVar(value=strategy)
            ttk.Combobox(bottom, textvariable=self.strategy, values=list(PROFILE_STRATEGIES),
                         state="readonly", width=16).pack(side="left", padx=(4, 10))
            self.simulation = tk.BooleanVar(value=True)
            ttk.Checkbutton(bottom, text="Simulación", variable=self.simulation).pack(side="left")
        ttk.Button(bottom, text="Cancelar", command=self.destroy).pack(side="right")
        label = {"create": "Crear", "pick": "Añadir", "single": "Usar este símbolo"}[mode]
        self.ok_button = ttk.Button(bottom, style="Accent.TButton", command=self._ok, text=label)
        self.ok_button.pack(side="right", padx=8)
        self._label = label

        for var in (self.query, self.category, self.only_tradable, self.asset):
            var.trace_add("write", lambda *_a: self._schedule_filter())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._ok())
        self._apply_filter()
        self.update_idletasks()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - self.winfo_width()) // 2)
        y = master.winfo_rooty() + 60
        self.geometry(f"+{x}+{y}")
        self.grab_set()

    def _schedule_filter(self) -> None:
        if self._after_id:
            self.after_cancel(self._after_id)
        self._after_id = self.after(150, self._apply_filter)

    def _apply_filter(self) -> None:
        self._after_id = None
        query, cat = self.query.get().strip(), self.category.get()
        asset_filter = self.asset.get()
        selected = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        shown = 0
        for d in self.symbols:
            if cat != "Todas" and d["category"] != cat:
                continue
            if self.only_tradable.get() and not d.get("tradable", True):
                continue
            if asset_filter != "Todos" and ASSET_NAMES.get(d.get("asset_class", "otro")) != asset_filter:
                continue
            if query and not symbol_matches(d, query):
                continue
            has = d["name"] in self.existing
            note = "ya está en la lista" if has else ("solo compras" if d.get("long_only") else
                                                     ("en Observación" if d.get("visible") else ""))
            tag = "existing" if has else ("visible" if d.get("visible") else "")
            self.tree.insert("", "end", iid=d["name"], tags=(tag,) if tag else (), values=(
                d["name"], d["description"], d["category"], ASSET_NAMES.get(d.get("asset_class", "otro"), ""),
                fmt(d.get("spread"), "{:.6g}", "sin cotización"), fmt(d.get("volume_min"), "{:g}"), note))
            shown += 1
        keep = [i for i in selected if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        self._shown = shown
        self._update_count()

    def _update_count(self) -> None:
        n_sel = len(self.tree.selection())
        self.count.configure(text=f"{self._shown} de {len(self.symbols)} símbolos"
                                  + (f" · {n_sel} seleccionado(s)" if n_sel else ""))
        if self.mode != "single":
            self.ok_button.configure(text=f"{self._label} ({n_sel})" if n_sel else self._label)

    def _ok(self) -> None:
        chosen = [self.by_name[i] for i in self.tree.selection() if i in self.by_name]
        if not chosen:
            messagebox.showinfo("Buscador de símbolos", "Seleccione al menos un símbolo.", parent=self)
            return
        self.result = {"symbols": chosen if self.mode != "single" else chosen[:1]}
        if self.mode == "create":
            self.result.update(timeframe=self.tf.get(), strategy=self.strategy.get(),
                               simulation=bool(self.simulation.get()))
        self.destroy()


class ChartWindow(tk.Toplevel):
    """
    Gráfico de velas de un símbolo con las líneas de su estrategia, las operaciones que
    habría hecho el backtest con los parámetros actuales y las operaciones REALES del bot.
    Rueda del ratón = zoom; arrastrar = desplazar; pasar el ratón = datos de la vela.
    """

    PAD_L, PAD_R, PAD_T, PAD_B = 10, 78, 28, 26
    MIN_VISIBLE = 30

    def __init__(self, master: ControlCenter, profile: str) -> None:
        super().__init__(master)
        self.app = master
        self.profile = profile
        self.data: dict[str, Any] | None = None
        self.first = 0
        self.count = 150
        self._drag_x: int | None = None
        self._hover: int | None = None
        cfg = profile_config(profile) or {}
        self.title(f"Gráfico · {cfg.get('symbol', profile)} {cfg.get('timeframe', '')}")
        self.geometry("1180x680")
        self.configure(bg=C_BG)
        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        self.title_lbl = ttk.Label(top, text=f"{cfg.get('symbol', profile)} {cfg.get('timeframe', '')}",
                                   font=F_SUB)
        self.title_lbl.pack(side="left")
        ttk.Label(top, text="Velas:").pack(side="left", padx=(18, 4))
        self.bars = tk.StringVar(value="500")
        box = ttk.Combobox(top, textvariable=self.bars, values=("200", "500", "1000", "2000"),
                           state="readonly", width=6)
        box.pack(side="left")
        box.bind("<<ComboboxSelected>>", lambda _e: self.load())
        self.show_lines = tk.BooleanVar(value=True)
        self.show_bt = tk.BooleanVar(value=True)
        self.show_real = tk.BooleanVar(value=True)
        for text, var in (("Indicadores", self.show_lines), ("Backtest", self.show_bt),
                          ("Operaciones reales", self.show_real)):
            ttk.Checkbutton(top, text=text, variable=var, command=self.redraw).pack(side="left", padx=(12, 0))
        ttk.Button(top, text="Actualizar", command=self.load).pack(side="right")
        self.summary = ttk.Label(self, text="", style="Muted.TLabel", padding=(10, 0))
        self.summary.pack(fill="x")
        self.canvas = tk.Canvas(self, bg=C_CARD, highlightthickness=1, highlightbackground=C_BORDER)
        self.canvas.pack(fill="both", expand=True, padx=10, pady=(4, 0))
        self.scroll = ttk.Scrollbar(self, orient="horizontal", command=self._on_scroll)
        self.scroll.pack(fill="x", padx=10)
        self.info = ttk.Label(self, text="Cargando velas de MetaTrader 5…", padding=(10, 4, 10, 8))
        self.info.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom(1 / 1.25, e.x))
        self.canvas.bind("<Button-5>", lambda e: self._zoom(1.25, e.x))
        self.canvas.bind("<ButtonPress-1>", lambda e: setattr(self, "_drag_x", e.x))
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda _e: self._set_hover(None))
        self.load()

    # ---------------------------------------------------------------- datos
    def load(self) -> None:
        cfg = profile_config(self.profile)
        if cfg is None:
            self.info.configure(text="Configuración del símbolo no válida.")
            return
        evolved = read_json(profile_paths(config_path_for(self.profile)).evolved) or {}
        bars = int(self.bars.get())
        self.info.configure(text="Cargando velas de MetaTrader 5…")
        g = self.app._gcfg()

        def task(mt5c: Any) -> dict[str, Any]:
            import chart_data

            return chart_data.load_chart_data(mt5c, cfg, evolved, bars)

        def done(res: dict[str, Any]) -> None:
            if not self.winfo_exists():
                return
            if not res.get("ok"):
                self.info.configure(text=f"No se pudo cargar: {res.get('error')}")
                return
            self.set_data(res)

        self.app.run_mt5(READ_ONLY_DEMO, g.get("terminal_path") or None, task, done)

    def set_data(self, data: dict[str, Any]) -> None:
        self.data = data
        n = len(data["times"])
        self.count = min(max(self.MIN_VISIBLE, 150), n)
        self.first = max(0, n - self.count)
        summ = data.get("summary") or {}
        parts = []
        if data.get("strategy"):
            parts.append(f"Estrategia: {STRATEGY_NAMES.get(data['strategy'], data['strategy'])}"
                         + ("" if data.get("params_accepted") else " (parámetros DESCARTADOS)"))
        if summ:
            parts.append(f"Backtest en estas velas: {summ.get('trades')} operaciones · PF "
                         f"{fmt(summ.get('profit_factor'))} · acierto {fmt(summ.get('win_rate'), '{:.0%}')} · "
                         f"drawdown {fmt(summ.get('dd_losses'), '{:.1f}')} pérdidas medias")
        parts.append(f"Operaciones reales: {len(data.get('real') or [])}")
        self.summary.configure(text="   ·   ".join(parts))
        self.info.configure(text="Rueda del ratón: zoom · arrastrar: desplazar · pase el ratón por una vela "
                                 "para ver sus datos. Triángulos huecos = backtest; rellenos = reales.")
        self.redraw()

    # ------------------------------------------------------------ navegación
    def _n(self) -> int:
        return len(self.data["times"]) if self.data else 0

    def _clamp(self) -> None:
        n = self._n()
        self.count = int(min(max(self.MIN_VISIBLE, self.count), max(n, 1)))
        self.first = int(min(max(0, self.first), max(0, n - self.count)))

    def _on_scroll(self, *args: Any) -> None:
        n = self._n()
        if not n:
            return
        if args[0] == "moveto":
            self.first = int(float(args[1]) * n)
        elif args[0] == "scroll":
            step = self.count if args[2] == "pages" else max(1, self.count // 10)
            self.first += int(args[1]) * step
        self._clamp()
        self.redraw()

    def _on_wheel(self, event: Any) -> None:
        self._zoom(1 / 1.25 if event.delta > 0 else 1.25, event.x)

    def _zoom(self, factor: float, x: int) -> None:
        if not self.data:
            return
        anchor = self._index_at(x)
        old = self.count
        self.count = int(round(self.count * factor))
        self._clamp()
        if anchor is not None and old:
            ratio = (anchor - self.first) / old
            self.first = int(round(anchor - ratio * self.count))
        self._clamp()
        self.redraw()

    def _on_drag(self, event: Any) -> None:
        if self._drag_x is None or not self.data:
            return
        width = max(1, self.canvas.winfo_width() - self.PAD_L - self.PAD_R)
        shift = int(round((self._drag_x - event.x) / width * self.count))
        if shift:
            self.first += shift
            self._drag_x = event.x
            self._clamp()
            self.redraw()

    def _index_at(self, x: int) -> int | None:
        if not self.data:
            return None
        width = max(1, self.canvas.winfo_width() - self.PAD_L - self.PAD_R)
        rel = (x - self.PAD_L) / width
        if not 0 <= rel < 1:
            return None
        return min(self._n() - 1, self.first + int(rel * self.count))

    def _on_motion(self, event: Any) -> None:
        self._set_hover(self._index_at(event.x))

    def _set_hover(self, idx: int | None) -> None:
        if idx == self._hover:
            return
        self._hover = idx
        self.redraw()
        if idx is None or not self.data:
            return
        d = self.data
        text = (f"{d['times'][idx]} · O {fmt_price(d['open'][idx])}  H {fmt_price(d['high'][idx])}  "
                f"L {fmt_price(d['low'][idx])}  C {fmt_price(d['close'][idx])}")
        for kind, trades in (("Backtest", d.get("backtest") or []), ("Real", d.get("real") or [])):
            for t in trades:
                if idx in (t.get("entry_idx"), t.get("exit_idx")):
                    side = "COMPRA" if t["side"] == 1 else "VENTA"
                    what = "entrada" if idx == t.get("entry_idx") else "salida"
                    extra = f" ({t['reason']})" if t.get("reason") and what == "salida" else ""
                    text += (f"   |   {kind}: {what} de {side} · {fmt_price(t['entry'])} -> "
                             f"{fmt_price(t['exit'])} · resultado {t['pnl']:+.5g}{extra}")
        self.info.configure(text=text)

    # ----------------------------------------------------------------- dibujo
    def redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        c.configure(bg=C_CARD, highlightbackground=C_BORDER)
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 200)
        d = self.data
        if not d or not d["times"]:
            c.create_text(w / 2, h / 2, text="Sin datos", fill=C_MUTED, font=F_BASE)
            return
        self._clamp()
        n = self._n()
        a, b = self.first, min(n, self.first + self.count)
        self.scroll.set(a / n, b / n)
        lines = d.get("lines") or {} if self.show_lines.get() else {}
        values = [v for v in d["high"][a:b] + d["low"][a:b] if v is not None]
        for series in lines.values():
            values += [v for v in series[a:b] if v is not None]
        for trades, show in ((d.get("backtest") or [], self.show_bt.get()), (d.get("real") or [], self.show_real.get())):
            if show:  # que las entradas/salidas visibles nunca queden fuera de la escala
                for t in trades:
                    if t.get("entry_idx") is not None and a <= t["entry_idx"] < b and t.get("entry"):
                        values.append(t["entry"])
                    if t.get("exit_idx") is not None and a <= t["exit_idx"] < b and t.get("exit"):
                        values.append(t["exit"])
        if not values:
            return
        lo, hi = min(values), max(values)
        margin = (hi - lo) * 0.05 or abs(hi) * 0.001 or 1.0
        lo, hi = lo - margin, hi + margin
        x0, x1 = self.PAD_L, w - self.PAD_R
        y0, y1 = self.PAD_T, h - self.PAD_B
        step = (x1 - x0) / max(1, b - a)

        def X(i: float) -> float:
            return x0 + (i - a + 0.5) * step

        def Y(v: float) -> float:
            return y0 + (hi - v) / (hi - lo) * (y1 - y0)

        # rejilla y escala de precios
        for k in range(6):
            v = lo + (hi - lo) * k / 5
            c.create_line(x0, Y(v), x1, Y(v), fill=C_GRID)
            c.create_text(x1 + 6, Y(v), text=fmt_price(v), anchor="w", fill=C_MUTED, font=F_SMALL)
        label_every = max(1, int(110 / max(step, 0.1)))
        for i in range(a, b, label_every):
            c.create_line(X(i), y0, X(i), y1, fill=C_GRID)
            if X(i) - 40 >= 0:  # sin etiquetas cortadas en el borde izquierdo
                c.create_text(X(i), y1 + 4, text=d["times"][i][5:], anchor="n", fill=C_MUTED, font=F_SMALL)
        if self._hover is not None and a <= self._hover < b:
            c.create_rectangle(X(self._hover) - step / 2, y0, X(self._hover) + step / 2, y1,
                               fill=C_SELECT, outline="")
        # velas
        body = max(1.0, step * 0.65)
        for i in range(a, b):
            o, hh, ll, cl = d["open"][i], d["high"][i], d["low"][i], d["close"][i]
            if None in (o, hh, ll, cl):
                continue
            color = C_GREEN if cl >= o else C_RED
            c.create_line(X(i), Y(hh), X(i), Y(ll), fill=color)
            top, bottom = Y(max(o, cl)), Y(min(o, cl))
            c.create_rectangle(X(i) - body / 2, top, X(i) + body / 2, max(bottom, top + 1),
                               fill=color, outline=color)
        # líneas de la estrategia
        palette = [C_BLUE, C_ORANGE, C_GREY, "#ab47bc", "#26a69a"]
        legend = []
        for k, (name, series) in enumerate(lines.items()):
            color = palette[k % len(palette)]
            pts: list[float] = []
            for i in range(a, b):
                v = series[i]
                if v is None:
                    if len(pts) >= 4:
                        c.create_line(*pts, fill=color, width=1.5)
                    pts = []
                    continue
                pts += [X(i), Y(v)]
            if len(pts) >= 4:
                c.create_line(*pts, fill=color, width=1.5)
            legend.append((name, color))
        # operaciones
        size = max(5.0, min(9.0, step * 0.8))
        for kind, trades, show in (("bt", d.get("backtest") or [], self.show_bt.get()),
                                   ("real", d.get("real") or [], self.show_real.get())):
            if not show:
                continue
            for t in trades:
                ei, xi = t.get("entry_idx"), t.get("exit_idx")
                result_color = C_GREEN if t["pnl"] > 0 else C_RED
                if ei is not None and xi is not None and (a <= ei < b or a <= xi < b):
                    # recortar la línea al área visible (la entrada o la salida pueden quedar fuera)
                    px0, py0, px1, py1 = X(ei), Y(t["entry"]), X(xi), Y(t["exit"])
                    if px1 != px0:
                        for edge in (x0, x1):
                            if (px0 - edge) * (px1 - edge) < 0:
                                yy = py0 + (py1 - py0) * (edge - px0) / (px1 - px0)
                                if px0 < edge if edge == x0 else px0 > edge:
                                    px0, py0 = edge, yy
                                else:
                                    px1, py1 = edge, yy
                    c.create_line(px0, py0, px1, py1, fill=result_color,
                                  dash=(4, 3) if kind == "bt" else (), width=1 if kind == "bt" else 2)
                if ei is not None and a <= ei < b:
                    up = t["side"] == 1
                    px, py = X(ei), Y(t["entry"])
                    pts = ([px, py, px - size, py + size * 1.4, px + size, py + size * 1.4] if up else
                           [px, py, px - size, py - size * 1.4, px + size, py - size * 1.4])
                    color = C_BLUE if up else C_ORANGE
                    c.create_polygon(*pts, outline=color, width=2, fill=color if kind == "real" else "")
                if xi is not None and a <= xi < b:
                    px, py = X(xi), Y(t["exit"])
                    c.create_rectangle(px - size / 2, py - size / 2, px + size / 2, py + size / 2,
                                       outline=result_color, width=2,
                                       fill=result_color if kind == "real" else "")
        # leyenda
        lx = x0 + 6
        legend_items = legend + [("Compra", C_BLUE), ("Venta", C_ORANGE), ("Salida +", C_GREEN),
                                 ("Salida -", C_RED)]
        for name, color in legend_items:
            c.create_rectangle(lx, 8, lx + 10, 18, fill=color, outline=color)
            item = c.create_text(lx + 14, 13, text=name, anchor="w", fill=C_TEXT, font=F_SMALL)
            bbox = c.bbox(item)
            lx = (bbox[2] if bbox else lx + 80) + 14


class DiagnosticsDialog(tk.Toplevel):
    """Ventana con el informe de diagnóstico (coloreado) y botones para copiarlo o repetirlo."""

    COLORS = {"ok": C_GREEN, "warn": C_ORANGE, "bad": C_RED, "info": C_TEXT}

    def __init__(self, master: tk.Tk, rerun: Callable[[], None]) -> None:
        super().__init__(master)
        self.title("Diagnóstico de funciones")
        self.configure(bg=C_BG)
        self.geometry("980x640")
        self.transient(master)
        self._text_report = ""
        top = ttk.Frame(self, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Comprueba lo que no se ve en pantalla: noticias, correlación y el estado interno "
                            "de los bots activos. Los bots deben estar en marcha para ver su parte.",
                  style="Muted.TLabel", wraplength=940).pack(anchor="w")
        body = ttk.Frame(self, padding=(12, 4))
        body.pack(fill="both", expand=True)
        self.text = tk.Text(body, wrap="word", font=F_MONO, bg=C_CARD, relief="flat", padx=10, pady=8)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for level, color in self.COLORS.items():
            color = themed(color)
            self.text.tag_configure(level, foreground=color)
        self.text.tag_configure("title", font=F_BOLD, spacing1=10, spacing3=4)
        bottom = ttk.Frame(self, padding=(12, 6, 12, 12))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Copiar informe", style="Accent.TButton", command=self.copy).pack(side="left")
        ttk.Button(bottom, text="Repetir", command=rerun).pack(side="left", padx=8)
        ttk.Button(bottom, text="Cerrar", command=self.destroy).pack(side="right")
        self.status = ttk.Label(bottom, text="", style="Muted.TLabel")
        self.status.pack(side="left", padx=10)
        self.show_message("Comprobando… (conecta con MT5, descarga el calendario y calcula correlaciones)")

    def show_message(self, message: str, level: str = "info") -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", message + "\n", level)
        self.text.configure(state="disabled")

    def show_report(self, report: list[dict[str, Any]], text_report: str) -> None:
        self._text_report = text_report
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        marks = {"ok": "OK  ", "warn": " !  ", "bad": " X  ", "info": "    "}
        for sec in report:
            self.text.insert("end", sec["title"] + "\n", "title")
            for level, line in sec["lines"]:
                self.text.insert("end", marks.get(level, "    ") + line + "\n", level)
        self.text.configure(state="disabled")
        self.status.configure(text=f"Actualizado {datetime.now():%H:%M:%S}")

    def copy(self) -> None:
        if not self._text_report:
            return
        self.clipboard_clear()
        self.clipboard_append(self._text_report)
        self.status.configure(text="Informe copiado: puede pegarlo en un mensaje")


class TestTradeDialog(tk.Toplevel):
    """Opciones de la operación de prueba: lado, SL/TP en ATR y cierre automático."""

    def __init__(self, master: tk.Tk, cfg: dict[str, Any]) -> None:
        super().__init__(master)
        self.title(f"Operación de prueba — {cfg['symbol']}")
        self.configure(bg=C_BG, padx=16, pady=14)
        self.resizable(False, False)
        self.transient(master)
        self.result: dict[str, Any] | None = None
        ttk.Label(self, text=f"Abre una operación REAL en la cuenta DEMO con el lote mínimo del bróker en "
                             f"{cfg['symbol']}, para comprobar la ejecución sin esperar a una señal.\n"
                             "No cuenta como operación del bot (magic de prueba).", wraplength=420,
                  justify="left").pack(anchor="w")
        grid = ttk.Frame(self)
        grid.pack(fill="x", pady=(10, 0))
        self.side = tk.StringVar(value="Compra")
        self.sl = tk.StringVar(value="1.5")
        self.tp = tk.StringVar(value="2.0")
        self.minutes = tk.StringVar(value="5")
        rows = [("Lado", self.side), ("Stop loss (× ATR)", self.sl), ("Take profit (× ATR)", self.tp),
                ("Cerrar automáticamente tras (min, 0 = no)", self.minutes)]
        for r, (label, var) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=3)
            if var is self.side:
                w: tk.Widget = ttk.Combobox(grid, textvariable=var, values=["Compra", "Venta"], state="readonly",
                                            width=10)
            else:
                w = ttk.Entry(grid, textvariable=var, width=10)
            w.grid(row=r, column=1, sticky="w", padx=(10, 0), pady=3)
        self.error = tk.Label(self, text="", bg=C_BG, fg=C_RED, font=F_SMALL)
        self.error.pack(anchor="w")
        buttons = ttk.Frame(self)
        buttons.pack(anchor="e", pady=(10, 0))
        ttk.Button(buttons, text="Cancelar", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Abrir operación de prueba", style="Accent.TButton", command=self._ok).pack(
            side="right", padx=8)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        self.geometry(f"+{max(0, x)}+{master.winfo_rooty() + 150}")
        self.grab_set()

    def _ok(self) -> None:
        try:
            sl = float(self.sl.get().replace(",", "."))
            tp = float(self.tp.get().replace(",", "."))
            minutes = float(self.minutes.get().replace(",", "."))
            if sl <= 0 or tp <= 0 or minutes < 0:
                raise ValueError
        except ValueError:
            self.error.configure(text="Valores inválidos.")
            return
        self.result = {"side": "buy" if self.side.get() == "Compra" else "sell", "sl_mult": sl,
                       "tp_mult": tp, "minutes": minutes}
        self.destroy()


class ProfileDialog(tk.Toplevel):
    """Edita lo propio de un símbolo: símbolo, timeframe, estrategia, spread, activo, simulación."""

    def __init__(self, master: ControlCenter, name: str) -> None:
        super().__init__(master)
        self.app, self.name = master, name
        self.path = config_path_for(name)
        cfg = profile_config(name) or {**load_global_config(BASE_DIR), **(read_json(self.path) or {})}
        self.title(f"Editar símbolo — perfil '{name}'")
        self.configure(bg=C_BG, padx=16, pady=14)
        self.resizable(False, False)
        self.transient(master)
        self.saved = False
        self.vars: dict[str, tk.Variable] = {
            "symbol": tk.StringVar(value=cfg.get("symbol", "")),
            "timeframe": tk.StringVar(value=cfg.get("timeframe", "M15")),
            "strategy": tk.StringVar(value=cfg.get("strategy", "ruptura")),
            "max_spread": tk.StringVar(value=f"{float(cfg.get('max_spread', 0.0002)):g}"),
            "magic": tk.StringVar(value=str(cfg.get("magic", ""))),
            "enabled": tk.BooleanVar(value=bool(cfg.get("enabled", True))),
            "simulation": tk.BooleanVar(value=bool(cfg.get("simulation", True))),
            "asset_class": tk.StringVar(value=ASSET_NAMES.get(cfg.get("asset_class", "auto"), "Automático")),
            "session_hours": tk.StringVar(value=str(cfg.get("session_hours") or "")),
            "avoid_open_minutes": tk.StringVar(value=str(cfg.get("avoid_open_minutes", -1))),
            "flat_before_close_minutes": tk.StringVar(value=str(cfg.get("flat_before_close_minutes", -1))),
            "long_only": tk.BooleanVar(value=bool(cfg.get("long_only", False))),
            "commission_override": tk.StringVar(value="" if cfg.get("commission_override") is None
                                                else f"{cfg['commission_override']:g}"),
            "exit_override": tk.StringVar(value=EXIT_NAMES.get(str(cfg.get("exit_override") or ""), "La general")),
        }
        grid = ttk.Frame(self)
        grid.pack(fill="x")
        rows = [("Símbolo", "symbol"), ("Timeframe", "timeframe"), ("Estrategia", "strategy"),
                ("Gestión de la salida", "exit_override"),
                ("Spread máximo (precio)", "max_spread"), ("Magic number", "magic")]
        for r, (label, key) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=4)
            if key == "timeframe":
                w: tk.Widget = ttk.Combobox(grid, textvariable=self.vars[key], values=list(VALID_TIMEFRAMES),
                                            state="readonly", width=18)
            elif key == "strategy":
                w = ttk.Combobox(grid, textvariable=self.vars[key], values=list(PROFILE_STRATEGIES),
                                 state="readonly", width=18)
            elif key == "exit_override":
                w = ttk.Combobox(grid, textvariable=self.vars[key], values=list(EXIT_NAMES.values()),
                                 state="readonly", width=18)
                Tooltip(w, "La general = la de Configuración general. El Laboratorio puede comparar los modos "
                           "y crear el símbolo con el que mejor valide")
            else:
                w = ttk.Entry(grid, textvariable=self.vars[key], width=20)
            w.grid(row=r, column=1, sticky="ew", padx=(10, 0), pady=4)
            if key == "symbol":
                ttk.Button(grid, text="Buscar…", command=self._pick_symbol).grid(row=r, column=2, padx=(6, 0))
            if key == "max_spread":
                ttk.Button(grid, text="Ajustar con MT5", command=self._auto_spread).grid(
                    row=r, column=2, padx=(6, 0))
        ttk.Checkbutton(self, text="Activo (se inicia con 'Iniciar activos')",
                        variable=self.vars["enabled"]).pack(anchor="w", pady=(10, 2))
        ttk.Checkbutton(self, text="Simulación (calcula todo pero NO envía órdenes)",
                        variable=self.vars["simulation"]).pack(anchor="w")

        stock = ttk.LabelFrame(self, text=" Tipo de activo y horario (acciones) ", padding=(10, 6))
        stock.pack(fill="x", pady=(10, 0))
        stock.columnconfigure(1, weight=1)
        srows = [
            ("Tipo de activo", "asset_class", "Automático = lo detecta según el bróker (Acción, Índice…)"),
            ("Horario del símbolo (servidor)", "session_hours", "Vacío = automático (para acciones se deduce "
                                                                "del historial, p. ej. 16-23)"),
            ("No entrar los primeros (min)", "avoid_open_minutes", "-1 = automático (15 en acciones, 0 en el resto)"),
            ("Cerrar antes del cierre (min)", "flat_before_close_minutes",
             "-1 = automático (15 en acciones). 0 = mantener posiciones de un día a otro"),
            ("Comisión de este símbolo (precio)", "commission_override",
             "Vacío = la general (para acciones, el % de la configuración general). "
             "Ej. acciones EE. UU. con 0,02 por acción y lado: 0.04"),
        ]
        for r, (label, key, help_text) in enumerate(srows):
            lbl = ttk.Label(stock, text=label)
            lbl.grid(row=r, column=0, sticky="w", pady=3)
            Tooltip(lbl, help_text)
            if key == "asset_class":
                w2: tk.Widget = ttk.Combobox(stock, textvariable=self.vars[key], state="readonly", width=16,
                                             values=[ASSET_NAMES[a] for a in VALID_ASSET_CLASSES])
            else:
                w2 = ttk.Entry(stock, textvariable=self.vars[key], width=18)
            w2.grid(row=r, column=1, sticky="ew", padx=(10, 0), pady=3)
            Tooltip(w2, help_text)
        ttk.Checkbutton(stock, text="Solo compras (se activa solo si el bróker no permite vender)",
                        variable=self.vars["long_only"]).grid(row=len(srows), column=0, columnspan=2,
                                                             sticky="w", pady=(4, 0))
        self.status = tk.Label(self, text="", bg=C_BG, fg=C_MUTED, font=F_SMALL, anchor="w",
                               justify="left", wraplength=420)
        self.status.pack(fill="x", pady=(6, 0))
        buttons = ttk.Frame(self)
        buttons.pack(anchor="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancelar", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Guardar", style="Accent.TButton", command=self._save).pack(
            side="right", padx=8)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + 120
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.grab_set()

    def _pick_symbol(self) -> None:
        self.app.with_symbol_list(self._open_single)

    def _open_single(self, symbols: list[dict[str, Any]]) -> None:
        dialog = SymbolBrowser(self.app, symbols, "single", set())
        self.wait_window(dialog)
        if dialog.result and self.winfo_exists():
            item = dialog.result["symbols"][0]
            self.vars["symbol"].set(item["name"])
            if item.get("asset_class") == "accion":
                self.vars["asset_class"].set(ASSET_NAMES["accion"])
            if item.get("long_only"):
                self.vars["long_only"].set(True)
            if item.get("spread"):
                self.vars["max_spread"].set(f"{round_sig(item['spread'] * 2.5):g}")
                self.status.configure(text=f"{item['name']}: spread actual {item['spread']:g} -> "
                                           "spread máximo ajustado a 2,5×.", fg=C_GREEN)

    def _auto_spread(self) -> None:
        symbol = str(self.vars["symbol"].get()).strip()
        self.status.configure(text=f"Consultando el spread de {symbol} en MT5…", fg=C_BLUE)
        gcfg = load_global_config(BASE_DIR)

        def task(mt5c: Any) -> dict[str, Any]:
            if not mt5c.ensure_symbol(symbol):
                return {"ok": False, "error": f"'{symbol}' no existe. Sugerencias: "
                                              f"{', '.join(mt5c.find_similar_symbols(symbol)[:5])}"}
            return {"spread": mt5c.get_spread(symbol)}

        def done(res: dict[str, Any]) -> None:
            if not self.winfo_exists():
                return
            sp = res.get("spread")
            if not res.get("ok"):
                self.status.configure(text=res.get("error", "Error"), fg=C_RED)
            elif sp is None or sp != sp:
                self.status.configure(text="Sin cotización ahora (¿mercado cerrado?).", fg=C_ORANGE)
            else:
                self.vars["max_spread"].set(f"{round_sig(sp * 2.5):g}")
                self.status.configure(text=f"Spread actual {sp:g} -> máximo {round_sig(sp * 2.5):g}.", fg=C_GREEN)

        self.app.run_mt5(READ_ONLY_DEMO, gcfg.get("terminal_path") or None, task, done)

    def _save(self) -> None:
        try:
            data = {
                "symbol": str(self.vars["symbol"].get()).strip(),
                "timeframe": self.vars["timeframe"].get(),
                "strategy": self.vars["strategy"].get(),
                "max_spread": float(self.vars["max_spread"].get()),
                "magic": int(self.vars["magic"].get()),
                "enabled": bool(self.vars["enabled"].get()),
                "simulation": bool(self.vars["simulation"].get()),
                "asset_class": {v: k for k, v in ASSET_NAMES.items()}.get(self.vars["asset_class"].get(), "auto"),
                "session_hours": str(self.vars["session_hours"].get()).strip(),
                "avoid_open_minutes": int(self.vars["avoid_open_minutes"].get()),
                "flat_before_close_minutes": int(self.vars["flat_before_close_minutes"].get()),
                "long_only": bool(self.vars["long_only"].get()),
                "commission_override": (float(str(self.vars["commission_override"].get()).replace(",", "."))
                                        if str(self.vars["commission_override"].get()).strip() else None),
                "exit_override": {v: k for k, v in EXIT_NAMES.items()}.get(self.vars["exit_override"].get(), ""),
            }
        except ValueError:
            self.status.configure(text="Spread, magic, minutos y comisión deben ser números.", fg=C_RED)
            return
        clash = [n for n in list_profiles() if n != self.name
                 and (read_json(config_path_for(n)) or {}).get("magic") == data["magic"]]
        if clash:
            self.status.configure(text=f"El magic {data['magic']} ya lo usa '{clash[0]}'.", fg=C_RED)
            return
        try:
            save_profile(data, self.path)
        except (ValueError, OSError) as exc:
            self.status.configure(text=str(exc), fg=C_RED)
            return
        self.saved = True
        self.destroy()


# ---------------------------------------------------------------------------
# Procesos hijos (bots y laboratorio)
# ---------------------------------------------------------------------------
@dataclass
class BotProcess:
    """Un proceso lanzado desde la ventana (un bot o el laboratorio)."""

    profile: str
    config_path: Path
    dry_run: bool = False
    cmd: list[str] | None = None
    stop_flag_path: Path | None = None
    proc: subprocess.Popen[str] | None = None
    lines: queue.Queue[str] = field(default_factory=queue.Queue)
    buffer: list[str] = field(default_factory=list)
    stop_requested_at: float | None = None
    reported: bool = False
    restart: bool = False
    force_evolve: bool = False  # --force-evolve: no reutilizar los parámetros guardados
    last_error: str = ""  # último mensaje de error recibido (se muestra si el proceso falla)
    last_line: str = ""   # última línea de texto libre (p. ej. el final de un traceback)

    def start(self) -> None:
        """Lanza el proceso sin ventana de consola y empieza a leer su salida."""
        cmd = self.cmd or [python_for_children(), "-u", str(BASE_DIR / "trading_bot.py"),
                           "--config", str(self.config_path)]
        if self.dry_run and self.cmd is None:
            cmd = cmd + ["--dry-run"]
        if self.force_evolve and self.cmd is None:
            cmd = cmd + ["--force-evolve"]
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # type: ignore[attr-defined]
        self.proc = subprocess.Popen(
            cmd, cwd=str(BASE_DIR), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=flags,
        )
        self.stop_requested_at = None
        self.reported = False
        self.last_error = self.last_line = ""
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\r\n"))

    @property
    def running(self) -> bool:
        """True mientras el proceso siga vivo."""
        return self.proc is not None and self.proc.poll() is None

    @property
    def exit_code(self) -> int | None:
        """Código de salida (None si sigue en ejecución)."""
        return None if self.proc is None else self.proc.poll()

    def request_stop(self) -> None:
        """Pide al proceso que se detenga creando su archivo de parada."""
        flag = self.stop_flag_path or profile_paths(self.config_path).stop_flag
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(datetime.now().isoformat(), encoding="utf-8")
        self.stop_requested_at = time.monotonic()

    def kill(self) -> None:
        """Termina el proceso a la fuerza (si no respondió a la parada ordenada)."""
        if self.running and self.proc is not None:
            self.proc.terminate()


class SymbolChooser(tk.Toplevel):
    """Elegir a mano el símbolo de un bot en la cuenta conectada (o marcarlo como no disponible)."""

    UNAVAILABLE = "(no disponible en esta cuenta)"

    def __init__(self, master: tk.Toplevel, profile: str, current: str, candidates: list[str],
                 names: list[str], on_choice: Callable[[str], None]) -> None:
        super().__init__(master)
        self.title(f"Símbolo de '{profile}' en esta cuenta")
        self.configure(bg=C_BG)
        self.geometry("460x480")
        self.transient(master)
        self.grab_set()
        self.names = sorted(names, key=str.lower)
        self.candidates = candidates
        self.on_choice = on_choice
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"Antes operaba {current}. Elija su equivalente en esta cuenta:",
                  wraplength=430).pack(anchor="w")
        self.query = tk.StringVar()
        ent = ttk.Entry(frm, textvariable=self.query)
        ent.pack(fill="x", pady=(8, 4))
        ent.focus_set()
        self.query.trace_add("write", lambda *_: self._fill())
        self.listbox = tk.Listbox(frm, bg=C_CARD, fg=C_TEXT, selectbackground=C_BLUE, relief="flat",
                                  highlightthickness=1, highlightbackground=C_BORDER, font=F_BASE)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<Double-Button-1>", lambda _e: self._ok())
        ttk.Label(frm, text="Arriba los candidatos sugeridos; escriba para buscar entre todos los símbolos.",
                  style="Muted.TLabel", wraplength=430).pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Usar este", style="Accent.TButton", command=self._ok).pack(side="left")
        ttk.Button(row, text="Cancelar", command=self.destroy).pack(side="right")
        self._fill()

    def _fill(self) -> None:
        q = self.query.get().strip().lower()
        self.listbox.delete(0, "end")
        shown = [c for c in self.candidates if q in c.lower()]
        shown += [n for n in self.names if n not in shown and q and q in n.lower()][:200]
        for name in shown:
            self.listbox.insert("end", name)
        self.listbox.insert("end", self.UNAVAILABLE)
        if shown:
            self.listbox.selection_set(0)

    def _ok(self) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        value = self.listbox.get(sel[0])
        self.on_choice("" if value == self.UNAVAILABLE else value)
        self.destroy()


class AccountsDialog(tk.Toplevel):
    """
    Cuentas y símbolos: adapta el conjunto de bots a la cuenta conectada en MT5
    (mapeo de símbolos entre brókers) y administra las cuentas registradas.
    """

    STATE_TEXT = {"actual": ("Sin cambios", "ok"), "exacto": ("Mismo símbolo", "ok"),
                  "equivalente": ("Equivalente", "info"), "ambiguo": ("Elegir (doble clic)", "warn"),
                  "no_existe": ("No existe: se desactivará", "bad"), "manual": ("Elegido a mano", "info"),
                  "no_disponible": ("No disponible: se desactivará", "bad")}

    def __init__(self, app: "ControlCenter") -> None:
        super().__init__(app)
        self.app = app
        self.title("Cuentas y símbolos")
        self.configure(bg=C_BG)
        self.geometry("1080x720")
        self.transient(app)
        self.identity: dict[str, Any] | None = None
        self.names: list[str] = []
        self.rows: dict[str, dict[str, Any]] = {}
        self.choices: dict[str, str] = {}

        top = ttk.Frame(self, padding=(14, 12, 14, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Un mismo conjunto de bots sirve para varias cuentas: cada bot recuerda qué símbolo "
                            "usa en cada cuenta (en otro bróker puede llamarse distinto: US500 = SPX500, "
                            "XAUUSD = GOLD, EURUSD.a…). Detenga los bots antes de cambiar de cuenta en MT5.",
                  style="Muted.TLabel", wraplength=1040, justify="left").pack(anchor="w")
        head = ttk.Frame(top)
        head.pack(fill="x", pady=(10, 0))
        ttk.Label(head, text="Cuenta conectada en MT5:", font=F_BOLD).pack(side="left")
        self.lbl_account = ttk.Label(head, text="comprobando…")
        self.lbl_account.pack(side="left", padx=8)
        name_row = ttk.Frame(top)
        name_row.pack(fill="x", pady=(6, 0))
        ttk.Label(name_row, text="Nombre para esta cuenta:").pack(side="left")
        self.account_name = tk.StringVar()
        ttk.Entry(name_row, textvariable=self.account_name, width=34).pack(side="left", padx=8)

        mid = ttk.Frame(self, padding=(14, 8, 14, 4))
        mid.pack(fill="both", expand=True)
        ttk.Label(mid, text="Símbolos de sus bots en esta cuenta", font=F_SUB).pack(anchor="w")
        self.tree = make_tree(mid, [
            ("bot", "Bot", 110, "w"), ("before", "Símbolo actual", 110, "w"), ("after", "En esta cuenta", 120, "w"),
            ("state", "Estado", 170, "w"), ("how", "Cómo se encontró", 320, "w"),
            ("spread", "Spread actual", 95, "e"), ("max", "Spread máx.", 90, "e")], height=10)
        self.tree.frame.pack(fill="both", expand=True, pady=(4, 0))
        self.tree.bind("<Double-Button-1>", self._choose)
        opts = ttk.Frame(mid)
        opts.pack(fill="x", pady=(6, 0))
        self.recalc = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="En cuentas nuevas para el bot, calcular el spread máximo con el spread actual "
                                   "(×2,5)", variable=self.recalc, command=self._render).pack(side="left")
        btns = ttk.Frame(mid)
        btns.pack(fill="x", pady=(8, 0))
        self.btn_apply = ttk.Button(btns, text="Aplicar a los bots", style="Accent.TButton", command=self.apply,
                                    state="disabled")
        self.btn_apply.pack(side="left")
        ttk.Button(btns, text="Volver a comprobar", command=self.load).pack(side="left", padx=8)
        self.status = ttk.Label(btns, text="", style="Muted.TLabel")
        self.status.pack(side="left", padx=6)

        low = ttk.Frame(self, padding=(14, 8, 14, 12))
        low.pack(fill="x")
        ttk.Label(low, text="Cuentas registradas", font=F_SUB).pack(anchor="w")
        self.acc_tree = make_tree(low, [
            ("name", "Nombre", 200, "w"), ("login", "Cuenta", 90, "e"), ("server", "Servidor", 170, "w"),
            ("company", "Bróker", 170, "w"), ("kind", "Tipo", 60, "center"), ("bots", "Bots adaptados", 100, "e"),
            ("seen", "Último uso", 130, "w")], height=4)
        self.acc_tree.frame.pack(fill="x", pady=(4, 0))
        arow = ttk.Frame(low)
        arow.pack(fill="x", pady=(6, 0))
        ttk.Button(arow, text="Renombrar…", command=self.rename).pack(side="left")
        ttk.Button(arow, text="Quitar de la lista", command=self.remove).pack(side="left", padx=8)
        ttk.Label(arow, text="Agregar otra cuenta: inicie sesión en ella en MetaTrader 5 (Archivo > Conectarse a "
                             "una cuenta), pulse 'Volver a comprobar' y luego 'Aplicar a los bots'.",
                  style="Muted.TLabel", wraplength=640, justify="left").pack(side="left", padx=12)
        ttk.Button(arow, text="Cerrar", command=self.destroy).pack(side="right")
        self._render_accounts()
        self.load()

    # ----------------------------------------------------------------- datos
    def load(self) -> None:
        """Lee la cuenta conectada y calcula el símbolo de cada bot en ella (en un hilo)."""
        import accounts

        self.status.configure(text="Conectando con MT5…")
        self.btn_apply.configure(state="disabled")
        profiles = {n: c for n in list_profiles() if (c := profile_config(n))}

        def task(mt5c: Any) -> dict[str, Any]:
            ident = mt5c.account_identity()
            if not ident:
                return {"ok": False, "error": "MT5 no devolvió los datos de la cuenta."}
            names = mt5c.tradable_symbol_names()
            rows: dict[str, dict[str, Any]] = {}
            spreads: dict[str, float | None] = {}
            for name, cfg in profiles.items():
                plan = accounts.plan_profile(cfg, ident, names)
                for sym in [plan["target"]] + plan["candidates"][:4]:
                    if sym and sym not in spreads:
                        sp = mt5c.get_spread(sym) if mt5c.ensure_symbol(sym) else float("nan")
                        spreads[sym] = None if sp != sp else sp
                rows[name] = {"cfg": cfg, "plan": plan}
            return {"identity": ident, "names": names, "rows": rows, "spreads": spreads}

        def done(res: dict[str, Any]) -> None:
            if not self.winfo_exists():
                return
            if not res.get("ok"):
                self.lbl_account.configure(text=res.get("error", "Error"), foreground=C_RED)
                self.status.configure(text="")
                return
            self.identity, self.names = res["identity"], res["names"]
            self.rows, self.spreads, self.choices = res["rows"], res["spreads"], {}
            ident = self.identity
            known = accounts.load_accounts(BASE_DIR).get(ident["key"])
            self.account_name.set((known or {}).get("name") or accounts.default_name(ident))
            kind = "DEMO" if ident["demo"] else "REAL"
            self.lbl_account.configure(
                text=f"{ident['login']} · {ident['server']} · {ident['company']} · {kind} · {ident['currency']}"
                     + ("" if known else "   (cuenta nueva)"),
                foreground=C_RED if not ident["demo"] else C_TEXT)
            self.status.configure(text=f"{len(self.names)} símbolos operables en esta cuenta.")
            self.btn_apply.configure(state="normal")
            self._render()
            self._render_accounts()

        self.app.run_mt5(READ_ONLY_DEMO, self.app._gcfg().get("terminal_path") or None, task, done)

    def _proposal(self, name: str) -> tuple[str | None, str, str, float | None, float]:
        """(símbolo propuesto, clave de estado, explicación, spread actual, spread máx.) de un bot."""
        plan = self.rows[name]["plan"]
        if name in self.choices:
            target = self.choices[name] or None
            state, how = ("manual", "elegido en esta ventana") if target else ("no_disponible", "marcado a mano")
        else:
            target = plan["target"]
            state = "actual" if plan["source"] == "actual" else plan["status"]
            how = plan["how"]
        spread = self.spreads.get(target) if target else None
        new_account = plan["source"] in ("auto",) or name in self.choices
        max_spread = float(plan["max_spread"])
        if target and spread and self.recalc.get() and new_account:
            max_spread = round_sig(spread * 2.5)
        return target, state, how, spread, max_spread

    def _render(self) -> None:
        tree = self.tree
        tree.delete(*tree.get_children())
        for name in sorted(self.rows):
            cfg = self.rows[name]["cfg"]
            target, state, how, spread, max_spread = self._proposal(name)
            text, tag = self.STATE_TEXT.get(state, (state, "info"))
            if state == "actual" and not target:
                text, tag = "No disponible (desactivado)", "idle"
            elif target and spread and spread > max_spread:
                text, tag = "Spread actual > máximo: revisar", "warn"
            tree.insert("", "end", iid=name, tags=(tag,), values=(
                name, cfg["symbol"], target or "—", text, how,
                f"{spread:g}" if spread else "—", f"{max_spread:g}"))

    def _render_accounts(self) -> None:
        import accounts

        current = (self.identity or {}).get("key")
        counts: dict[str, int] = {}
        for n in list_profiles():
            cfg = profile_config(n) or {}
            for key in set((cfg.get("symbol_map") or {})) | {cfg.get("account") or ""}:
                counts[key] = counts.get(key, 0) + 1
        self.acc_tree.delete(*self.acc_tree.get_children())
        for key, rec in sorted(accounts.load_accounts(BASE_DIR).items(),
                               key=lambda kv: str(kv[1].get("last_seen", "")), reverse=True):
            self.acc_tree.insert("", "end", iid=key, tags=("ok" if key == current else "",), values=(
                rec.get("name", key) + ("  (conectada)" if key == current else ""), rec.get("login", ""),
                rec.get("server", ""), rec.get("company", ""), "demo" if rec.get("demo") else "REAL",
                counts.get(key, 0), str(rec.get("last_seen", "")).replace("T", " ")[:16]))

    # ---------------------------------------------------------------- acciones
    def _choose(self, event: tk.Event) -> None:
        name = self.tree.identify_row(event.y)
        if not name or name not in self.rows:
            return
        row = self.rows[name]

        def chosen(symbol: str) -> None:
            self.choices[name] = symbol
            if symbol and symbol not in self.spreads:
                self.spreads[symbol] = None
            self._render()

        SymbolChooser(self, name, row["cfg"]["symbol"], row["plan"]["candidates"], self.names, chosen)

    def apply(self) -> None:
        import accounts

        if not self.identity:
            return
        running = [n for n, bp in self.app.procs.items() if bp.running]
        if running:
            messagebox.showwarning("Cuentas y símbolos", f"Detenga primero los bots en marcha ({', '.join(running)}): "
                                   "'Detener todos' en la pestaña Operación.", parent=self)
            return
        ident = self.identity
        accounts.register_account(ident, BASE_DIR, name=self.account_name.get())
        changed, disabled, pending, errors = [], [], [], []
        for name in sorted(self.rows):
            cfg = self.rows[name]["cfg"]
            target, state, _how, _spread, max_spread = self._proposal(name)
            if state == "actual":
                continue
            if state == "ambiguo":
                pending.append(f"{name} ({cfg['symbol']}): elija uno de {', '.join(self.rows[name]['plan']['candidates'][:4])}")
                continue
            enabled = self.rows[name]["plan"]["enabled"] if state != "manual" else True
            new = accounts.adapted_profile(cfg, ident, target, max_spread, enabled)
            try:
                accounts.update_profile_file(config_path_for(name), new)
            except (ValueError, OSError) as exc:
                errors.append(f"{name}: {exc}")
                continue
            if target:
                changed.append(f"{name}: {cfg['symbol']} → {target}" if target != cfg["symbol"] else f"{name}: {target}")
            else:
                disabled.append(f"{name} ({cfg['symbol']})")
        self.app._refresh_table()
        lines = []
        if changed:
            lines.append("Adaptados a esta cuenta:\n  " + "\n  ".join(changed))
        if disabled:
            lines.append("Desactivados (no existen en esta cuenta; se reactivan al volver a la anterior):\n  "
                         + "\n  ".join(disabled))
        if pending:
            lines.append("Sin cambiar, falta elegir el símbolo (doble clic en la fila):\n  " + "\n  ".join(pending))
        if errors:
            lines.append("Con error:\n  " + "\n  ".join(errors))
        if changed:
            lines.append("Si cambió de bróker, cada bot buscará parámetros nuevos con los datos de esta cuenta "
                         "al iniciarse.")
        messagebox.showinfo("Cuentas y símbolos", "\n\n".join(lines) or "Todo estaba ya adaptado a esta cuenta.",
                            parent=self)
        self.load()

    def _selected_account(self) -> str | None:
        sel = self.acc_tree.selection()
        if not sel:
            messagebox.showinfo("Cuentas", "Seleccione una cuenta de la lista.", parent=self)
            return None
        return sel[0]

    def rename(self) -> None:
        import accounts
        from tkinter import simpledialog

        key = self._selected_account()
        if not key:
            return
        name = simpledialog.askstring("Renombrar cuenta", "Nuevo nombre:", parent=self,
                                      initialvalue=accounts.account_name(key, BASE_DIR))
        if name and accounts.rename_account(key, name, BASE_DIR):
            if self.identity and key == self.identity["key"]:
                self.account_name.set(name.strip())
            self._render_accounts()

    def remove(self) -> None:
        import accounts

        key = self._selected_account()
        if not key:
            return
        if self.identity and key == self.identity["key"]:
            messagebox.showinfo("Cuentas", "Es la cuenta conectada ahora: se volvería a registrar al usarla.",
                                parent=self)
            return
        if messagebox.askyesno("Quitar cuenta", f"¿Quitar '{accounts.account_name(key, BASE_DIR)}' de la lista?\n\n"
                               "Los bots conservan lo que recordaban de ella: si vuelve a usarla, se recupera.",
                               parent=self):
            accounts.remove_account(key, BASE_DIR)
            self._render_accounts()


# ---------------------------------------------------------------------------
# Ventana principal
# ---------------------------------------------------------------------------
class ControlCenter(tk.Tk):
    """Centro de control: operación, laboratorio, estadísticas y configuración general."""

    def __init__(self, autostart: bool = False) -> None:
        super().__init__()
        try:
            set_palette(str(load_global_config(BASE_DIR).get("theme", "claro")))
        except ValueError:
            set_palette("claro")
        self.title("MT5 Bot — Centro de control")
        self.geometry("1280x800")
        self.minsize(1080, 700)
        self.configure(bg=C_BG)
        self._setup_style()

        self.migrated = False
        try:
            self.migrated = migrate_to_global(BASE_DIR)
        except OSError:
            logger.exception("No se pudo migrar la configuración")

        self.procs: dict[str, BotProcess] = {}
        self.lab_proc: BotProcess | None = None
        self.scout_proc: BotProcess | None = None
        self._scout_stamp: tuple[float, float, int] | None = None
        self.selected = tk.StringVar(value="")
        self.gvars: dict[str, tk.Variable] = {}
        self.gdirty = False
        self._loading = False
        self._closing = False
        self._symbol_list: list[dict[str, Any]] | None = None
        self._results_stamp: tuple[str, float, float] | None = None
        self._weekly_cache: dict[str, tuple[float, float]] = {}
        self.last_account: dict[str, Any] | None = None
        self.lab_results: list[dict[str, Any]] = []

        self._build_header()
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(8, 12))
        self._build_operation_tab()
        self._build_lab_tab()
        self._build_scout_tab()
        self._build_stats_tab()
        self._build_config_tab()

        self._load_global_form()
        self._auto_backup()
        self._refresh_table()
        names = list_profiles()
        if names:
            self.select_profile(names[0])
        self._load_lab_results()
        self._load_scout_form()
        if self._gcfg().get("scout_enabled"):
            self.after(4000, self.scout_start_loop)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(250, self._poll_processes)
        self.after(800, self._refresh_live)
        if self.migrated:
            self.after(600, lambda: Toast(self, "Configuración actualizada",
                                          "Ahora hay una configuración general común y cada símbolo solo "
                                          "guarda lo suyo. Copia de seguridad en logs/backup_config_*.",
                                          C_BLUE, 12))
        if autostart or bool(load_global_config(BASE_DIR).get("autostart_bots")):
            self.after(2500, lambda: self.start_active(confirm=False))

    # ------------------------------------------------------------- estilo
    def _setup_style(self) -> None:
        """
        Estilos ttk. Tema claro en Windows: 'vista' (aspecto nativo). Tema oscuro (y Linux):
        'clam', el único que permite cambiar todos los colores (botones, campos, tablas…).
        """
        style = ttk.Style(self)
        names = style.theme_names()
        if THEME == "claro" and "vista" in names:
            style.theme_use("vista")
        elif "clam" in names:
            style.theme_use("clam")
        current = style.theme_use()
        style.configure(".", font=F_BASE)
        style.configure("TNotebook", background=C_BG)
        style.configure("TNotebook.Tab", padding=(18, 7), font=F_BOLD)
        style.configure("TFrame", background=C_BG)
        style.configure("TLabelframe", background=C_BG)
        style.configure("TLabelframe.Label", font=F_BOLD, foreground=C_TEXT, background=C_BG)
        style.configure("TLabel", background=C_BG, foreground=C_TEXT)
        style.configure("Muted.TLabel", background=C_BG, foreground=C_MUTED, font=F_SMALL)
        style.configure("TCheckbutton", background=C_BG, foreground=C_TEXT)
        style.configure("Treeview", rowheight=26, font=F_BASE)
        style.configure("Treeview.Heading", font=F_BOLD)
        style.configure("Accent.TButton", font=F_BOLD, padding=(14, 6))
        style.configure("Danger.TButton", foreground=C_RED, padding=(10, 6))
        style.configure("TButton", padding=(10, 5))
        if current == "clam":
            # Bordes planos: en clam "lightcolor"/"darkcolor" dibujan un relieve 3D que en
            # oscuro se ve como líneas claras; se igualan al borde.
            flat = {"bordercolor": C_BORDER, "lightcolor": C_BORDER, "darkcolor": C_BORDER}
            style.configure(".", background=C_BG, foreground=C_TEXT, fieldbackground=C_FIELD,
                            troughcolor=C_BG, selectbackground=C_SELECT, selectforeground=C_TEXT,
                            insertcolor=C_TEXT, arrowcolor=C_TEXT, focuscolor=C_BORDER2, **flat)
            style.configure("TButton", background=C_CARD, foreground=C_TEXT, **flat)
            style.map("TButton",
                      background=[("disabled", C_BG), ("pressed", C_SELECT), ("active", C_HOVER)],
                      foreground=[("disabled", C_MUTED)],
                      bordercolor=[("focus", C_BORDER2)], lightcolor=[("active", C_HOVER)],
                      darkcolor=[("active", C_HOVER)])
            style.configure("Accent.TButton", background=C_SELECT, foreground=C_TEXT,
                            bordercolor=C_BLUE, lightcolor=C_SELECT, darkcolor=C_SELECT)
            style.map("Accent.TButton", background=[("disabled", C_BG), ("pressed", C_BLUE), ("active", C_BLUE)],
                      foreground=[("disabled", C_MUTED), ("active", C_CARD if THEME == "oscuro" else "#ffffff")],
                      lightcolor=[("active", C_BLUE)], darkcolor=[("active", C_BLUE)])
            style.configure("Danger.TButton", background=C_CARD, foreground=C_RED, **flat)
            style.configure("TEntry", fieldbackground=C_FIELD, foreground=C_TEXT, insertcolor=C_TEXT, **flat)
            style.map("TEntry", fieldbackground=[("disabled", C_BG)], bordercolor=[("focus", C_BLUE)],
                      lightcolor=[("focus", C_BLUE)], darkcolor=[("focus", C_BLUE)])
            style.configure("TCombobox", fieldbackground=C_FIELD, background=C_CARD, foreground=C_TEXT,
                            arrowcolor=C_TEXT, **flat)
            style.map("TCombobox", fieldbackground=[("readonly", C_FIELD), ("disabled", C_BG)],
                      foreground=[("readonly", C_TEXT), ("disabled", C_MUTED)],
                      background=[("active", C_HOVER)],
                      selectbackground=[("readonly", C_FIELD)], selectforeground=[("readonly", C_TEXT)],
                      bordercolor=[("focus", C_BLUE)])
            style.configure("Treeview", background=C_CARD, fieldbackground=C_CARD, foreground=C_TEXT, **flat)
            style.map("Treeview", background=[("selected", C_SELECT)], foreground=[("selected", C_TEXT)])
            style.configure("Treeview.Heading", background=C_TAB, foreground=C_TEXT, relief="flat", **flat)
            style.map("Treeview.Heading", background=[("active", C_HOVER)])
            # Pestañas: la activa con el mismo fondo que su contenido, texto claro y un marco de
            # color de acento; las inactivas más apagadas, que se iluminan al pasar el ratón.
            style.configure("TNotebook", background=C_BG, tabmargins=(2, 6, 2, 0), **flat)
            style.configure("TNotebook.Tab", background=C_TAB_OFF, foreground=C_MUTED, padding=(18, 7),
                            bordercolor=C_BORDER, lightcolor=C_TAB_OFF, darkcolor=C_TAB_OFF)
            style.map("TNotebook.Tab",
                      background=[("selected", C_BG), ("active", C_HOVER)],
                      foreground=[("selected", C_TEXT), ("active", C_TEXT)],
                      lightcolor=[("selected", C_BG), ("active", C_HOVER)],
                      darkcolor=[("selected", C_BG), ("active", C_HOVER)],
                      bordercolor=[("selected", C_BLUE)],
                      expand=[("selected", (1, 2, 1, 0))])
            style.configure("TCheckbutton", indicatorbackground=C_FIELD, indicatorforeground=C_TEXT,
                            upperbordercolor=C_BORDER2, lowerbordercolor=C_BORDER2)
            style.map("TCheckbutton", background=[("active", C_BG)], foreground=[("disabled", C_MUTED)],
                      indicatorbackground=[("selected", C_FIELD), ("active", C_HOVER)])
            style.configure("TScrollbar", background=C_TAB, troughcolor=C_BG, arrowcolor=C_MUTED,
                            gripcount=0, **flat)
            style.map("TScrollbar", background=[("active", C_HOVER)], arrowcolor=[("active", C_TEXT)])
            style.configure("TProgressbar", background=C_BLUE, troughcolor=C_CARD, **flat)
            style.configure("TLabelframe", background=C_BG, **flat)
            style.configure("TPanedwindow", background=C_BG)
            style.configure("Sash", background=C_BORDER, sashthickness=5)
        # Lista desplegable de los combobox (solo afecta a las que se abran después)
        self.option_add("*TCombobox*Listbox.background", C_FIELD)
        self.option_add("*TCombobox*Listbox.foreground", C_TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", C_SELECT)
        self.option_add("*TCombobox*Listbox.selectForeground", C_TEXT)

    def apply_theme(self, name: str) -> None:
        """Cambia el tema en caliente: paleta, estilos y colores de lo ya dibujado."""
        if name == THEME:
            return
        mapping = set_palette(name)
        self._setup_style()
        stack: list[tk.Misc] = [self]
        options = ("bg", "fg", "highlightbackground", "highlightcolor", "activebackground",
                   "activeforeground", "selectbackground", "selectforeground", "insertbackground",
                   "disabledforeground")
        while stack:
            widget = stack.pop()
            stack.extend(widget.winfo_children())
            if isinstance(widget, ttk.Widget) or widget is getattr(self, "log_text", None):
                continue  # ttk: por estilos; el log ya es oscuro en ambos temas
            if isinstance(widget, tk.Listbox):
                widget.configure(bg=C_FIELD, fg=C_TEXT, selectbackground=C_SELECT, selectforeground=C_TEXT,
                                 highlightbackground=C_BORDER, highlightcolor=C_BORDER2)
                continue
            for opt in options:
                try:
                    value = str(widget.cget(opt)).lower()
                except tk.TclError:
                    continue
                if value in mapping:
                    try:
                        widget.configure(**{opt: mapping[value]})
                    except tk.TclError:
                        pass
        for tree in list(_TREES):
            try:
                color_tree_tags(tree)
            except tk.TclError:
                _TREES.remove(tree)  # tabla de una ventana ya cerrada
        if hasattr(self, "chart"):
            self.chart.redraw()
        self._results_stamp = None
        try:
            self._refresh_table()
            self._render_detail()
            self._render_cards()
        except Exception:  # noqa: BLE001 - el redibujado completo llega en el siguiente ciclo
            logger.debug("Redibujado tras el cambio de tema", exc_info=True)

    def _build_header(self) -> None:
        bar = tk.Frame(self, bg=C_HEADER, padx=16, pady=10)
        bar.pack(fill="x")
        tk.Label(bar, text="MT5 Bot", bg=C_HEADER, fg="white", font=F_TITLE).pack(side="left")
        tk.Label(bar, text="  Centro de control", bg=C_HEADER, fg="#b8c4d2", font=(FONT, 12)).pack(
            side="left", pady=(3, 0))
        self.header_status = tk.Label(bar, text="", bg=C_HEADER, fg="#a5d6a7", font=F_BOLD)
        self.header_status.pack(side="left", padx=24)
        tk.Label(bar, text="Framework no garantiza rentabilidad",
                 bg=C_HEADER, fg="#ffcc80", font=F_SMALL).pack(side="right")

    # ======================================================= pestaña Operación
    def _build_operation_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.tab_operation = tab
        self.notebook.add(tab, text="  Operación  ")

        cards = ttk.Frame(tab)
        cards.pack(fill="x")
        for i in range(4):
            cards.columnconfigure(i, weight=1, uniform="card")
        self.card_account = Card(cards, "Cuenta")
        self.card_day = Card(cards, "Resultado de hoy")
        self.card_positions = Card(cards, "Posiciones abiertas")
        self.card_bots = Card(cards, "Bots", lines=3)
        for i, card in enumerate((self.card_account, self.card_day, self.card_positions, self.card_bots)):
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))

        actions = ttk.Frame(tab, padding=(0, 10, 0, 6))
        actions.pack(fill="x")
        ttk.Button(actions, text="+ Añadir símbolos…", style="Accent.TButton",
                   command=self.add_symbols).pack(side="left")
        ttk.Button(actions, text="Iniciar activos", command=self.start_active).pack(side="left", padx=(8, 2))
        ttk.Button(actions, text="Detener todos", command=self.stop_all).pack(side="left", padx=2)
        ttk.Button(actions, text="Cerrar posiciones de los bots…", style="Danger.TButton",
                   command=self.emergency_close).pack(side="right")
        diag = ttk.Button(actions, text="Diagnóstico…", command=self.open_diagnostics)
        diag.pack(side="right", padx=8)
        acc_btn = ttk.Button(actions, text="Cuentas…", command=self.open_accounts)
        acc_btn.pack(side="right", padx=(0, 8))
        Tooltip(acc_btn, "Cuentas y símbolos: adapta los bots a la cuenta conectada en MT5 (en otro bróker el "
                         "símbolo puede llamarse distinto) y administra las cuentas registradas")
        chart_btn = ttk.Button(actions, text="Gráfico…", command=self.open_chart)
        chart_btn.pack(side="right")
        Tooltip(chart_btn, "Velas del símbolo seleccionado con las líneas de su estrategia, las operaciones "
                           "del backtest y las operaciones reales del bot")
        Tooltip(diag, "Comprueba el calendario de noticias, la correlación entre sus símbolos y el estado "
                      "interno de cada bot. Puede copiar el informe")

        paned = ttk.PanedWindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.Frame(paned)
        paned.add(left, weight=3)
        self.table = make_tree(left, [
            ("on", "Activo", 50, "center"), ("symbol", "Símbolo", 80, "w"), ("type", "Tipo", 60, "w"),
            ("tf", "TF", 40, "center"), ("strategy", "Estrategia", 90, "w"), ("mode", "Modo", 85, "center"),
            ("state", "Estado", 145, "w"), ("position", "Posición", 90, "w"),
            ("pnl", "Result.", 70, "e"), ("validation", "Validación", 90, "e")], height=16)
        self.table.configure(selectmode="browse")
        self.table.frame.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self._on_table_select)
        self.table.bind("<Button-1>", self._on_table_click, add="+")
        self.table.bind("<Double-1>", lambda _e: self.edit_profile())
        ttk.Label(left, text="Clic en 'Activo' o en 'Modo' para cambiarlos · doble clic para editar · "
                             "Modo REAL = envía órdenes a la cuenta.", style="Muted.TLabel").pack(
            fill="x", pady=(4, 2))
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(2, 0))
        self.btn_start = ttk.Button(row, text="Iniciar", command=self.start_selected)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(row, text="Detener", command=self.stop_selected)
        self.btn_stop.pack(side="left", padx=4)
        ttk.Button(row, text="Editar…", command=self.edit_profile).pack(side="left", padx=4)
        ttk.Button(row, text="Reiniciar (re-evoluciona)", command=self.restart_selected).pack(side="left", padx=4)
        ttk.Button(row, text="Operación de prueba…", command=self.test_trade).pack(side="left", padx=4)
        ttk.Button(row, text="Eliminar", command=self.delete_profile).pack(side="right")

        right = ttk.Frame(paned, padding=(10, 0, 0, 0))
        paned.add(right, weight=2)
        self.detail_title = ttk.Label(right, text="Seleccione un símbolo", font=F_SUB)
        self.detail_title.pack(fill="x")
        box = tk.Frame(right, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=10, pady=8)
        box.pack(fill="x", pady=(6, 6))
        self.d_state = tk.Label(box, text="", bg=C_CARD, fg=C_TEXT, font=F_BOLD, anchor="w", justify="left",
                                wraplength=440)
        self.d_state.pack(fill="x")
        self.d_situation = tk.Label(box, text="", bg=C_CARD, fg=C_TEXT, font=F_SMALL, anchor="w",
                                    justify="left", wraplength=440)
        self.d_situation.pack(fill="x", pady=(2, 0))
        self.d_position = tk.Label(box, text="", bg=C_CARD, fg=C_BLUE, font=F_BOLD, anchor="w",
                                   justify="left", wraplength=440)
        self.d_position.pack(fill="x")
        self.d_bar = tk.Label(box, text="", bg=C_CARD, fg=C_MUTED, font=F_SMALL, anchor="w",
                              justify="left", wraplength=440)
        self.d_bar.pack(fill="x")
        self.d_strategy = tk.Label(box, text="", bg=C_CARD, fg=C_MUTED, font=F_SMALL, anchor="w",
                                   justify="left", wraplength=440)
        self.d_strategy.pack(fill="x")
        box.bind("<Configure>", lambda e: [lbl.configure(wraplength=max(200, e.width - 24)) for lbl in (
            self.d_state, self.d_situation, self.d_position, self.d_bar, self.d_strategy)])

        sub = ttk.Notebook(right)
        sub.pack(fill="both", expand=True)
        log_tab = ttk.Frame(sub, padding=4)
        sub.add(log_tab, text="Log")
        self.log_text = scrolledtext.ScrolledText(log_tab, height=12, font=F_MONO, wrap="word",
                                                  bg="#0f1720", fg="#d7dde5", insertbackground="white",
                                                  relief="flat")
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")
        for tag, color in (("error", "#ff6b6b"), ("warning", "#ffb74d"), ("order", "#69f0ae"),
                           ("dry", "#82b1ff"), ("wait", "#8796a8"), ("gui", "#ffd54f"),
                           ("accepted", "#69f0ae")):
            self.log_text.tag_configure(tag, foreground=color)
        self.log_text.tag_configure("order", font=(F_MONO[0], F_MONO[1], "bold"))
        self.log_text.tag_configure("loss", foreground="#ff6b6b", font=(F_MONO[0], F_MONO[1], "bold"))
        self.log_text.tag_configure("neg", foreground="#ff6b6b")  # configurado el último: tiene prioridad

        evo_tab = ttk.Frame(sub, padding=4)
        sub.add(evo_tab, text="Evolución")
        self.verdict = tk.Label(evo_tab, text="Sin resultados todavía.", bg=C_NEUTRAL, fg=C_TEXT, font=F_BOLD,
                                anchor="w", justify="left", padx=8, pady=6, wraplength=440)
        self.verdict.pack(fill="x")
        evo_tab.bind("<Configure>", lambda e: self.verdict.configure(wraplength=max(200, e.width - 24)))
        self.params_tree = make_tree(evo_tab, [("param", "Parámetro", 200, "w"), ("value", "Valor", 80, "e")],
                                     height=5)
        self.params_tree.frame.pack(fill="x", pady=(6, 0))
        self.metrics_tree = make_tree(evo_tab, [("metric", "Métrica", 200, "w"),
                                                ("is", "Entrenamiento", 90, "e"),
                                                ("oos", "Validación", 90, "e")], height=5)
        self.metrics_tree.frame.pack(fill="x", pady=(6, 0))
        self.windows_label = ttk.Label(evo_tab, text="", style="Muted.TLabel", wraplength=440)
        self.windows_label.pack(fill="x", pady=(4, 0))
        self.history_tree = make_tree(evo_tab, [
            ("date", "Fecha", 120, "w"), ("strategy", "Estrategia", 90, "w"),
            ("result", "Resultado", 80, "w"), ("pf", "PF E/V", 90, "e")], height=4)
        self.history_tree.frame.pack(fill="both", expand=True, pady=(6, 0))

    # ===================================================== pestaña Laboratorio
    def _build_lab_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.tab_lab = tab
        self.notebook.add(tab, text="  Laboratorio  ")
        ttk.Label(tab, text="Pruebe muchas combinaciones a la vez con la misma evolución y validación que "
                            "usa el bot, y active solo las que demuestren algo. Usa la Configuración general.",
                  style="Muted.TLabel").pack(fill="x", pady=(0, 8))
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)

        left = ttk.LabelFrame(body, text=" Qué analizar ", padding=10)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Símbolos:", font=F_BOLD).pack(anchor="w")
        self.lab_symbols = tk.Listbox(left, height=9, selectmode="extended", font=F_BASE, width=24,
                                      activestyle="none")
        self.lab_symbols.pack(fill="x", pady=(2, 4))
        srow = ttk.Frame(left)
        srow.pack(fill="x")
        ttk.Button(srow, text="Añadir…", command=self.lab_add_symbols).pack(side="left")
        ttk.Button(srow, text="Quitar", command=self.lab_remove_symbols).pack(side="left", padx=4)
        ttk.Button(srow, text="Mis símbolos", command=self.lab_use_profiles).pack(side="left")
        ttk.Label(left, text="Timeframes:", font=F_BOLD).pack(anchor="w", pady=(10, 0))
        tfrow = ttk.Frame(left)
        tfrow.pack(fill="x")
        self.lab_tfs = {tf: tk.BooleanVar(value=tf in ("M15", "H1")) for tf in ("M5", "M15", "H1", "H4")}
        for tf, var in self.lab_tfs.items():
            ttk.Checkbutton(tfrow, text=tf, variable=var).pack(side="left", padx=(0, 6))
        ttk.Label(left, text="Estrategias:", font=F_BOLD).pack(anchor="w", pady=(10, 0))
        self.lab_strats = {s: tk.BooleanVar(value=True) for s in VALID_STRATEGIES}
        for s, var in self.lab_strats.items():
            ttk.Checkbutton(left, text=STRATEGY_NAMES[s], variable=var).pack(anchor="w")
        brow = ttk.Frame(left)
        brow.pack(fill="x", pady=(10, 0))
        self.lab_compare_exits = tk.BooleanVar(value=False)
        cmp_cb = ttk.Checkbutton(left, text="Comparar gestión de la salida", variable=self.lab_compare_exits)
        cmp_cb.pack(anchor="w", pady=(8, 0), before=brow)
        Tooltip(cmp_cb, "Evalúa cada combinación con: solo SL/TP, trailing y dejar correr (x3 de tiempo). "
                        "Al activar, el símbolo se crea con la salida de esa fila")
        ttk.Label(brow, text="Velas de historial:").pack(side="left")
        self.lab_bars = tk.StringVar(value=str(load_global_config(BASE_DIR).get("history_bars", 8000)))
        ttk.Entry(brow, textvariable=self.lab_bars, width=8).pack(side="left", padx=6)
        self.btn_lab_run = ttk.Button(left, text="Analizar", style="Accent.TButton", command=self.lab_run)
        self.btn_lab_run.pack(fill="x", pady=(14, 4))
        self.btn_lab_stop = ttk.Button(left, text="Detener", command=self.lab_stop, state="disabled")
        self.btn_lab_stop.pack(fill="x")
        self.lab_progress = ttk.Progressbar(left, mode="determinate", length=200)
        self.lab_progress.pack(fill="x", pady=(14, 2))
        self.lab_status = ttk.Label(left, text="", style="Muted.TLabel", wraplength=230)
        self.lab_status.pack(fill="x")

        right = ttk.Frame(body, padding=(10, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        self.lab_tree = make_tree(right, [
            ("ok", "Válida", 50, "center"), ("symbol", "Símbolo", 90, "w"), ("tf", "TF", 45, "center"),
            ("strategy", "Estrategia", 100, "w"), ("pf_oos", "PF valid.", 70, "e"),
            ("trades_oos", "Op. valid.", 70, "e"), ("windows", "Ventanas +", 75, "center"),
            ("pf_is", "PF entreno", 75, "e"), ("win", "% acierto", 70, "e"),
            ("freq", "Op./sem.", 65, "e"), ("exit", "Salida", 95, "w"), ("reason", "Motivo", 230, "w")],
            height=18)
        self.lab_tree.configure(selectmode="extended")
        self.lab_tree.frame.pack(fill="both", expand=True)
        rrow = ttk.Frame(right)
        rrow.pack(fill="x", pady=(6, 0))
        ttk.Button(rrow, text="Activar seleccionados (en simulación)", style="Accent.TButton",
                   command=self.lab_activate).pack(side="left")
        ttk.Label(rrow, text="Ordenar por:").pack(side="left", padx=(16, 4))
        self.lab_sort = tk.StringVar(value="Calidad")
        sort_box = ttk.Combobox(rrow, textvariable=self.lab_sort, values=("Calidad", "Frecuencia"),
                                state="readonly", width=11)
        sort_box.pack(side="left")
        sort_box.bind("<<ComboboxSelected>>", lambda _e: self._render_lab_results())
        Tooltip(sort_box, "Frecuencia: primero las válidas que más operan por semana")
        self.lab_summary = ttk.Label(rrow, text="", style="Muted.TLabel")
        self.lab_summary.pack(side="left", padx=12)
        ttk.Label(right, text="Válida = superó la validación walk-forward. Ventanas + = ventanas de validación "
                              "con PF ≥ 1. PF = Profit Factor (ganancias / pérdidas). Ninguna combinación "
                              "garantiza resultados futuros.", style="Muted.TLabel", wraplength=780).pack(
            fill="x", pady=(4, 0))

    # ===================================================== pestaña Explorador
    def _build_scout_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.tab_scout = tab
        self.notebook.add(tab, text="  Explorador  ")
        ttk.Label(tab, text="Revisa periódicamente los símbolos de las categorías elegidas y PROPONE los que "
                            "superan una validación más exigente en varias exploraciones seguidas. Usted decide "
                            "cuáles activar (se crean en simulación).", style="Muted.TLabel",
                  wraplength=1200).pack(fill="x", pady=(0, 6))
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        self.btn_scout_now = ttk.Button(bar, text="Explorar ahora", style="Accent.TButton", command=self.scout_now)
        self.btn_scout_now.pack(side="left")
        self.btn_scout_stop = ttk.Button(bar, text="Detener explorador", command=self.scout_stop)
        self.btn_scout_stop.pack(side="left", padx=6)
        ttk.Button(bar, text="Guardar configuración", command=self.scout_save).pack(side="left")
        self.scout_progress = ttk.Progressbar(bar, mode="determinate", length=220)
        self.scout_progress.pack(side="left", padx=(16, 8))
        self.scout_status = ttk.Label(bar, text="", style="Muted.TLabel", wraplength=600)
        self.scout_status.pack(side="left", fill="x", expand=True)
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)

        left = ttk.LabelFrame(body, text=" Qué explorar ", padding=10)
        left.pack(side="left", fill="y")
        crow = ttk.Frame(left)
        crow.pack(fill="x")
        ttk.Label(crow, text="Categorías del bróker:", font=F_BOLD).pack(side="left")
        ttk.Button(crow, text="Cargar", command=self.scout_load_categories).pack(side="right")
        cat_frame = ttk.Frame(left)
        cat_frame.pack(fill="x", pady=(4, 2))
        self.scout_cats = tk.Listbox(cat_frame, height=9, selectmode="multiple", font=F_BASE, width=30,
                                     activestyle="none", exportselection=False)
        cat_scroll = ttk.Scrollbar(cat_frame, orient="vertical", command=self.scout_cats.yview)
        self.scout_cats.configure(yscrollcommand=cat_scroll.set)
        self.scout_cats.pack(side="left", fill="x", expand=True)
        cat_scroll.pack(side="right", fill="y")
        ttk.Label(left, text="Clic para marcar/desmarcar. Puede elegir una categoría entera (p. ej. "
                             "Forex) o una subcategoría (p. ej. Shares / US).",
                  style="Muted.TLabel", wraplength=260).pack(fill="x")
        ttk.Label(left, text="Timeframes:", font=F_BOLD).pack(anchor="w", pady=(8, 0))
        tfrow = ttk.Frame(left)
        tfrow.pack(fill="x")
        self.scout_tfs = {tf: tk.BooleanVar() for tf in ("M5", "M15", "H1", "H4")}
        for tf, var in self.scout_tfs.items():
            ttk.Checkbutton(tfrow, text=tf, variable=var).pack(side="left", padx=(0, 6))
        ttk.Label(left, text="Estrategias:", font=F_BOLD).pack(anchor="w", pady=(8, 0))
        self.scout_strats = {st: tk.BooleanVar() for st in VALID_STRATEGIES}
        strow = ttk.Frame(left)
        strow.pack(fill="x")
        for idx, (st, var) in enumerate(self.scout_strats.items()):
            cb = ttk.Checkbutton(strow, text=STRATEGY_SHORT[st], variable=var)
            cb.grid(row=idx // 3, column=idx % 3, sticky="w", padx=(0, 6))
            Tooltip(cb, STRATEGY_NAMES[st])
        grid = ttk.Frame(left)
        grid.pack(fill="x", pady=(8, 0))
        self.scout_vars: dict[str, tk.StringVar] = {}
        rows = [("scout_interval_minutes", "Cada (min)", "Intervalo entre exploraciones automáticas"),
                ("scout_max_symbols", "Máx. símb.", "Se exploran los de menor spread relativo al ATR"),
                ("scout_max_spread_atr", "Spread/ATR", "0.15 = descarta símbolos cuyo spread supera el 15% "
                                                      "del movimiento medio de una vela H1"),
                ("scout_min_pf_oos", "PF mín.", "PF de validación mínimo: más exigente que el bot (1.2)"),
                ("scout_min_trades_oos", "Op. mín.", "Operaciones mínimas en la validación"),
                ("scout_confirmations", "Confirm.", "Exploraciones SEGUIDAS aceptada antes de proponer"),
                ("scout_min_trades_week", "Op./sem.", "Solo propone combinaciones que operaron al menos "
                                                      "estas veces por semana en la validación (0 = sin mínimo)")]
        for idx, (key, label, help_text) in enumerate(rows):
            r, c = divmod(idx, 2)
            lbl = ttk.Label(grid, text=label)
            lbl.grid(row=r, column=c * 2, sticky="w", pady=2, padx=(0 if c == 0 else 10, 0))
            Tooltip(lbl, help_text)
            var = tk.StringVar()
            ent = ttk.Entry(grid, textvariable=var, width=6)
            ent.grid(row=r, column=c * 2 + 1, sticky="w", padx=(6, 0), pady=2)
            Tooltip(ent, help_text)
            self.scout_vars[key] = var
        self.scout_enabled = tk.BooleanVar()
        ttk.Checkbutton(left, text="Explorar automáticamente (al guardar)", variable=self.scout_enabled).pack(
            anchor="w", pady=(8, 0))

        right = ttk.Frame(body, padding=(10, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        # Resumen de la última exploración arriba, para que se vea aunque la ventana sea baja.
        self.scout_summary = ttk.Label(right, text="", wraplength=860, justify="left")
        self.scout_summary.pack(fill="x", pady=(0, 8))
        ttk.Label(right, text="Propuestas (confirmadas)", font=F_SUB).pack(anchor="w")
        self.scout_tree = make_tree(right, [
            ("symbol", "Símbolo", 90, "w"), ("tf", "TF", 45, "center"), ("strategy", "Estrategia", 100, "w"),
            ("pf_oos", "PF valid.", 70, "e"), ("trades", "Op. valid.", 70, "e"),
            ("windows", "Ventanas +", 75, "center"), ("pf_is", "PF entreno", 75, "e"),
            ("freq", "Op./sem.", 65, "e"), ("streak", "Confirmada", 80, "center"),
            ("since", "Desde", 120, "w")], height=8)
        self.scout_tree.configure(selectmode="extended")
        self.scout_tree.frame.pack(fill="both", expand=True, pady=(4, 0))
        prow = ttk.Frame(right)
        prow.pack(fill="x", pady=(6, 10))
        ttk.Button(prow, text="Activar seleccionadas (en simulación)", style="Accent.TButton",
                   command=self.scout_activate).pack(side="left")
        ttk.Button(prow, text="Descartar", command=self.scout_dismiss).pack(side="left", padx=6)
        ttk.Button(prow, text="Restablecer descartes", command=self.scout_reset_dismissed).pack(side="left")
        ttk.Label(right, text="En observación (aceptadas, esperando confirmación)", font=F_BOLD).pack(anchor="w")
        self.scout_watch = make_tree(right, [
            ("symbol", "Símbolo", 90, "w"), ("tf", "TF", 45, "center"), ("strategy", "Estrategia", 100, "w"),
            ("pf_oos", "PF valid.", 70, "e"), ("trades", "Op. valid.", 70, "e"),
            ("streak", "Confirmaciones", 100, "center"), ("seen", "Última vez", 120, "w")], height=5)
        self.scout_watch.frame.pack(fill="both", expand=True, pady=(4, 0))

    # =================================================== pestaña Estadísticas
    def _build_stats_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.tab_stats = tab
        self.notebook.add(tab, text="  Estadísticas  ")
        top = ttk.Frame(tab)
        top.pack(fill="x")
        ttk.Label(top, text="Periodo:").pack(side="left")
        self.stats_days = tk.StringVar(value="30 días")
        ttk.Combobox(top, textvariable=self.stats_days, values=["7 días", "30 días", "90 días", "365 días"],
                     state="readonly", width=10).pack(side="left", padx=6)
        ttk.Button(top, text="Actualizar desde MT5", command=self.refresh_stats).pack(side="left", padx=6)
        self.stats_status = ttk.Label(top, text="Pulse 'Actualizar' para leer las operaciones cerradas de los bots.",
                                      style="Muted.TLabel")
        self.stats_status.pack(side="left", padx=10)
        self.chart = EquityChart(tab, height=230)
        self.chart.pack(fill="x", pady=(10, 10))
        self.stats_tree = make_tree(tab, [
            ("profile", "Perfil", 110, "w"), ("symbol", "Símbolo", 90, "w"),
            ("trades", "Operaciones", 85, "e"), ("win", "% acierto", 75, "e"),
            ("pf", "PF real", 70, "e"), ("pf_val", "PF validación", 95, "e"),
            ("net", "Resultado", 90, "e"), ("dd", "Drawdown máx.", 95, "e"),
            ("verdict", "Valoración", 260, "w")], height=8)
        self.stats_tree.frame.pack(fill="both", expand=True)
        ttk.Label(tab, text="PF real por debajo de ~70% del PF de validación con 10+ operaciones sugiere que "
                            "la estrategia funciona peor en vivo que en el backtest (el bot la pausa solo si "
                            "'Pausar si PF real <' está activo).", style="Muted.TLabel", wraplength=1100).pack(
            fill="x", pady=(6, 0))

    # ======================================== pestaña Configuración general
    def _build_config_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.tab_config = tab
        self.notebook.add(tab, text="  Configuración general  ")
        canvas = tk.Canvas(tab, bg=C_BG, highlightthickness=0)
        scroll = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=12)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")
                        if self.notebook.select() == str(self.tab_config) else None)

        ttk.Label(inner, text="Esta configuración es común a todos los símbolos. Lo propio de cada símbolo "
                              "(timeframe, estrategia, spread, simulación) se cambia en Operación > Editar. "
                              "Los bots en marcha aplican los cambios al guardar.",
                  style="Muted.TLabel", wraplength=1150).pack(fill="x", pady=(0, 8))
        float_vcmd = (self.register(lambda v: bool(_FLOAT_RE.match(v))), "%P")
        int_vcmd = (self.register(lambda v: bool(_INT_RE.match(v))), "%P")

        basic = ttk.Frame(inner)
        basic.pack(fill="x")
        for i in range(3):
            basic.columnconfigure(i, weight=1, uniform="cfg")
        for idx, (name, fields) in enumerate(BASIC_GROUPS):
            row, col = divmod(idx, 3)
            box = ttk.LabelFrame(basic, text=f" {name} ", padding=(10, 6))
            box.grid(row=row, column=col, sticky="nsew", padx=(0 if col == 0 else 10, 0),
                     pady=(0 if row == 0 else 10, 0))
            box.columnconfigure(1, weight=1)
            for r, fld in enumerate(fields):
                self._build_field(box, r, fld, float_vcmd, int_vcmd)
            if name.startswith("Cuenta"):
                srow = ttk.Frame(box)
                srow.grid(row=len(fields), column=0, columnspan=2, sticky="w", pady=(6, 0))
                ttk.Button(srow, text="Iniciar con Windows", command=self.install_startup).pack(side="left")
                ttk.Button(srow, text="Quitar", command=self.remove_startup).pack(side="left", padx=4)
                ttk.Button(srow, text="Probar Telegram", command=self.test_telegram).pack(side="left", padx=4)
            if name.startswith("Riesgo adaptativo"):
                brow = ttk.Frame(box)
                brow.grid(row=len(fields), column=0, columnspan=2, sticky="w", pady=(6, 0))
                ttk.Button(brow, text="Crear copia ahora", command=self.backup_now).pack(side="left")
                ttk.Button(brow, text="Restaurar…", command=self.restore_from_backup).pack(side="left", padx=4)
                ttk.Button(brow, text="Abrir carpeta", command=self.open_backup_folder).pack(side="left", padx=4)

        self.adv_button = ttk.Button(inner, text="+ Mostrar opciones avanzadas", command=self._toggle_advanced)
        self.adv_button.pack(anchor="w", pady=(12, 6))
        self.adv_frame = ttk.Frame(inner)
        for i in range(4):
            self.adv_frame.columnconfigure(i, weight=1, uniform="adv")
        for col, (name, fields) in enumerate(ADVANCED_GROUPS):
            box = ttk.LabelFrame(self.adv_frame, text=f" {name} ", padding=(10, 6))
            box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 10, 0))
            box.columnconfigure(1, weight=1)
            for r, fld in enumerate(fields):
                self._build_field(box, r, fld, float_vcmd, int_vcmd)
        self.adv_visible = False

        bottom = ttk.Frame(inner, padding=(0, 12, 0, 0))
        bottom.pack(fill="x", side="bottom")
        ttk.Button(bottom, text="Guardar configuración", style="Accent.TButton",
                   command=self.save_global).pack(side="left")
        ttk.Button(bottom, text="Probar conexión MT5", command=self.test_connection).pack(side="left", padx=8)
        ttk.Button(bottom, text="Valores por defecto", command=self.reset_defaults).pack(side="left")
        self.cfg_status = tk.Label(bottom, text="", bg=C_BG, fg=C_MUTED, font=F_BASE, anchor="w",
                                   justify="left", wraplength=640)
        self.cfg_status.pack(side="left", padx=14, fill="x", expand=True)
        self.cfg_bottom = bottom

    def _toggle_advanced(self) -> None:
        self.adv_visible = not self.adv_visible
        if self.adv_visible:
            self.adv_frame.pack(fill="x", before=self.cfg_bottom)
            self.adv_button.configure(text="− Ocultar opciones avanzadas")
        else:
            self.adv_frame.pack_forget()
            self.adv_button.configure(text="+ Mostrar opciones avanzadas")

    def _build_field(self, box: ttk.LabelFrame, row: int, fld: Field,
                     float_vcmd: tuple[str, str], int_vcmd: tuple[str, str]) -> None:
        if fld.kind == "bool":
            var: tk.Variable = tk.BooleanVar()
            widget: tk.Widget = ttk.Checkbutton(box, text=fld.label, variable=var)
            widget.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)
            Tooltip(widget, fld.help)
        else:
            var = tk.StringVar()
            label = ttk.Label(box, text=fld.label)
            label.grid(row=row, column=0, sticky="w", pady=3)
            Tooltip(label, fld.help)
            if fld.kind == "choice":
                widget = ttk.Combobox(box, textvariable=var, values=list(fld.choices), state="readonly", width=14)
            elif fld.kind == "combo":
                widget = ttk.Combobox(box, textvariable=var, values=list(fld.choices), width=14)
            elif fld.kind == "float":
                widget = ttk.Entry(box, textvariable=var, width=14, validate="key", validatecommand=float_vcmd)
            elif fld.kind in ("int", "optint"):
                widget = ttk.Entry(box, textvariable=var, width=14, validate="key", validatecommand=int_vcmd)
            elif fld.kind == "secret":
                widget = ttk.Entry(box, textvariable=var, width=16, show="•")
            else:
                widget = ttk.Entry(box, textvariable=var, width=16)
            widget.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=3)
            Tooltip(widget, fld.help)
        var.trace_add("write", self._mark_gdirty)
        self.gvars[fld.key] = var

    # ================================================================ MT5
    def run_mt5(self, require_demo: bool, terminal_path: str | None,
                task: Callable[[Any], dict[str, Any]], done: Callable[[dict[str, Any]], None]) -> None:
        """Ejecuta una tarea con MT5 en segundo plano y llama a ``done`` en la ventana."""
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        self.configure(cursor="watch")
        threading.Thread(target=lambda: q.put(with_mt5(require_demo, terminal_path, task)), daemon=True).start()

        def check() -> None:
            try:
                res = q.get_nowait()
            except queue.Empty:
                self.after(200, check)
                return
            self.configure(cursor="")
            done(res)

        self.after(200, check)

    def _gcfg(self) -> dict[str, Any]:
        try:
            return load_global_config(BASE_DIR)
        except ValueError:
            return dict(DEFAULT_CONFIG)

    def with_symbol_list(self, callback: Callable[[list[dict[str, Any]]], None], force: bool = False) -> None:
        """
        Llama a ``callback`` con la lista de símbolos del bróker (la carga la primera vez).
        ``force`` la vuelve a leer (p. ej. tras cambiar de cuenta o de bróker en MT5).
        """
        if self._symbol_list is not None and not force:
            callback(self._symbol_list)
            return
        g = self._gcfg()
        self.header_status.configure(text="Cargando símbolos del bróker…", fg="#90caf9")

        def done(res: dict[str, Any]) -> None:
            self.header_status.configure(text="")
            if not res.get("ok") or not res.get("symbols"):
                messagebox.showerror("Buscador no disponible", res.get("error", "El bróker no devolvió símbolos."),
                                     parent=self)
                return
            self._symbol_list = res["symbols"]
            callback(self._symbol_list)

        self.run_mt5(READ_ONLY_DEMO, g.get("terminal_path") or None,
                     lambda m: {"symbols": m.list_symbols()}, done)

    # ====================================================== tabla de símbolos
    def _refresh_table(self) -> None:
        names = list_profiles()
        tree = self.table
        for iid in tree.get_children():
            if iid not in names:
                tree.delete(iid)
        for name in names:
            cfg = profile_config(name) or {**DEFAULT_CONFIG, **(read_json(config_path_for(name)) or {})}
            st = read_json(profile_paths(config_path_for(name)).status) or {}
            label, color, live = self._state_of(name, st)
            positions = (st.get("positions") or []) if live else []
            pos_txt = " | ".join(f"{p['side']} {fmt(p.get('volume'), '{:g}')}" for p in positions) or "—"
            pnl = sum((p.get("profit") or 0) for p in positions)
            evo = st.get("evolution") or {}
            if not evo:
                ev = read_json(profile_paths(config_path_for(name)).evolved) or {}
                if ev:
                    evo = {"accepted": ev.get("accepted"),
                           "pf_oos": (ev.get("out_of_sample") or {}).get("profit_factor")}
            val = "—" if not evo else f"{'Acept.' if evo.get('accepted') else 'Desc.'} {fmt(evo.get('pf_oos'))}"
            asset = st.get("asset_class") if live else None
            asset = asset or (cfg.get("asset_class") if cfg.get("asset_class") != "auto" else None)
            values = ("Sí" if cfg.get("enabled", True) else "No", cfg.get("symbol", "?"),
                      ASSET_NAMES.get(asset, "—") if asset else "—", cfg.get("timeframe", "?"),
                      self._strategy_text(name, cfg),
                      "Simulación" if cfg.get("simulation", True) else "REAL", label, pos_txt,
                      fmt(pnl, "{:+.2f}") if positions else "—", val)
            tag = {C_GREEN: "ok", C_RED: "bad", C_ORANGE: "warn", C_BLUE: "info"}.get(color, "idle")
            if positions and pnl < 0:
                tag = "bad"  # resultado abierto negativo: fila en rojo
            if tree.exists(name):
                tree.item(name, values=values, tags=(tag,))
            else:
                tree.insert("", "end", iid=name, values=values, tags=(tag,))
        if not names:
            self.detail_title.configure(text="Pulse '+ Añadir símbolos…' para empezar")

    def _strategy_text(self, name: str, cfg: dict[str, Any]) -> str:
        """Estrategia del perfil; con 'auto', la elegida en la última evolución aceptada."""
        strategy = cfg.get("strategy", "")
        if strategy != "auto":
            return STRATEGY_SHORT.get(strategy, "?")
        ev = read_json(profile_paths(config_path_for(name)).evolved) or {}
        chosen = ev.get("strategy") if ev.get("accepted") else None
        return f"Auto: {STRATEGY_SHORT.get(chosen, chosen)}" if chosen else "Auto"

    def _state_of(self, name: str, st: dict[str, Any]) -> tuple[str, str, bool]:
        """(texto, color, en ejecución) de un perfil."""
        bp = self.procs.get(name)
        phase = st.get("phase", "")
        if bp and bp.running:
            if bp.stop_requested_at:
                return ("Reiniciando…" if bp.restart else "Deteniendo…"), C_ORANGE, True
            label, color = PHASES.get(phase, ("Iniciando…", C_BLUE))
            return label, themed(color), True
        if status_is_fresh(st) and phase in ("operando", "sin_parametros", "detenido_perdida",
                                             "evolucionando", "pausado_rendimiento"):
            return "En marcha (fuera de la ventana)", C_GREEN, True
        if phase in ("descartado", "error"):
            label, color = PHASES[phase]
            return label, themed(color), False
        return "Detenido", C_GREY, False

    def _on_table_select(self, _event: Any = None) -> None:
        sel = self.table.selection()
        if sel and sel[0] != self.selected.get():
            self.select_profile(sel[0])

    def _on_table_click(self, event: Any) -> str | None:
        if self.table.identify("region", event.x, event.y) != "cell":
            return None
        row = self.table.identify_row(event.y)
        col = self.table.identify_column(event.x)
        if not row:
            return None
        if col == "#1":
            self.toggle_profile_key(row, "enabled")
            return "break"
        if col == "#6":
            self.toggle_profile_key(row, "simulation")
            return "break"
        return None

    def toggle_profile_key(self, name: str, key: str) -> None:
        """Cambia 'enabled' o 'simulation' de un perfil (sin confirmación; avisa con un mensaje)."""
        cfg = profile_config(name)
        if cfg is None:
            messagebox.showerror("Perfil inválido", f"Revise la configuración de '{name}' (Editar…).", parent=self)
            return
        new = not bool(cfg.get(key, True))
        own = {k: cfg[k] for k in PROFILE_KEYS}
        own[key] = new
        try:
            save_profile(own, config_path_for(name))
        except (ValueError, OSError) as exc:
            messagebox.showerror("No se pudo guardar", str(exc), parent=self)
            return
        if key == "simulation":
            running = name in self.procs and self.procs[name].running
            Toast(self, f"{cfg['symbol']} {cfg['timeframe']}: "
                        + ("SIMULACIÓN" if new else "modo REAL"),
                  ("no envía órdenes" if new else "envía órdenes a la cuenta")
                  + (" (el bot en marcha lo aplica al instante)" if running else ""),
                  C_BLUE if new else C_RED, 6)
        self._refresh_table()

    def select_profile(self, name: str) -> None:
        """Muestra el detalle del perfil en el panel derecho."""
        self.selected.set(name)
        if self.table.exists(name) and self.table.selection() != (name,):
            self.table.selection_set(name)
        self._results_stamp = None
        self._render_log_buffer()
        self._render_detail()

    # ------------------------------------------------------------ detalle
    def _render_detail(self) -> None:
        name = self.selected.get()
        if not name:
            return
        cfg = profile_config(name) or {}
        paths = profile_paths(config_path_for(name))
        st = read_json(paths.status) or {}
        label, color, live = self._state_of(name, st)
        mode = "Simulación" if cfg.get("simulation", True) else "REAL (envía órdenes)"
        self.detail_title.configure(text=f"{cfg.get('symbol', name)} · {cfg.get('timeframe', '')} · "
                                         f"{STRATEGY_NAMES.get(cfg.get('strategy', ''), '')}")
        code = st.get("exit_code")
        extra = f" · último cierre: {EXIT_MEANING.get(code, '')}" if (code is not None and not live) else ""
        self.d_state.configure(text=f"{label} · {mode} · perfil '{name}'{extra}", fg=color)
        if live and st.get("asset_class") == "accion":
            sess = st.get("session_hours") or "24 h"
            extra_stock = (f"Acción · sesión {sess} (hora servidor) · "
                           f"{'solo compras' if st.get('long_only') else 'compras y ventas'}")
            self.detail_title.configure(text=self.detail_title.cget("text") + f"  ·  {extra_stock}")
        if live:
            message = " | ".join(p for p in str(st.get("message") or "").split(" | ")
                                 if not p.startswith("posición abierta"))
            if st.get("phase") == "evolucionando":
                message = "Buscando y validando parámetros (walk-forward)…"
            if st.get("paused_reason"):
                message = f"PAUSADO: {st['paused_reason']}. {message}"
            self.d_situation.configure(text=message or "Esperando datos del bot…")
        elif st.get("phase") == "descartado":
            self.d_situation.configure(text="La validación descartó los parámetros: este símbolo no opera "
                                            "(protección contra el sobreajuste). Vea la pestaña Evolución.")
        elif st.get("phase") == "error":
            self.d_situation.configure(text=f"Se detuvo: {st.get('message', '')}")
        else:
            self.d_situation.configure(text="Detenido. Pulse 'Iniciar' para arrancarlo.")
        positions = (st.get("positions") or []) if live else []
        open_profit = sum((p.get("profit") or 0) for p in positions)
        self.d_position.configure(text=("Posición: " + " | ".join(
            f"{p['side']} {fmt(p.get('volume'), '{:g}')} @ {fmt_price(p.get('price_open'))} · SL "
            f"{fmt_price(p.get('sl'))} · TP {fmt_price(p.get('tp'))} · {fmt(p.get('profit'), '{:+.2f}')}"
            for p in positions)) if positions else "", fg=sign_color(open_profit, C_BLUE))
        bar = (st.get("last_bar") or {}) if live else {}
        if bar:
            sig = {1: "COMPRA", -1: "VENTA"}.get(bar.get("signal"), "ninguna")
            self.d_bar.configure(text=f"Última vela {bar.get('time', '')} (servidor): cierre "
                                      f"{fmt_price(bar.get('close'))} · {bar.get('indicators') or ''} · "
                                      f"ATR {fmt_price(bar.get('atr'))} · señal: {sig}")
        else:
            self.d_bar.configure(text="")
        evo = read_json(paths.evolved) or {}
        lines = []
        if evo:
            lines.append("Parámetros: " + describe_params(evo.get("params")))
            tpw = evo.get("trades_per_week")
            if tpw is not None and evo.get("accepted"):
                every = (f"~1 cada {7 / tpw:.1f} días" if 0 < tpw < 1 else f"~{tpw:.1f} por semana") if tpw else "casi ninguna"
                lines.append(f"Frecuencia esperada (según la validación): {every}")
        if evo.get("auto") and evo.get("candidates"):
            lines.append("Estrategia automática: " + " · ".join(
                f"{STRATEGY_SHORT.get(c.get('strategy'), c.get('strategy'))} "
                f"{'OK' if c.get('accepted') else 'no'} (PF {fmt(c.get('pf_oos'))}/{c.get('trades_oos') or 0} op)"
                for c in evo["candidates"]))
        health = (st.get("health") or {}) if live else {}
        if health:
            lines.append(f"Con las velas nuevas (desde {str(health.get('since', ''))[:16]}): PF "
                         f"{fmt(health.get('pf'))} en {health.get('trades', 0)} operaciones simuladas")
        for p in positions:
            sim = p.get("similar") or {}
            if not sim:
                continue
            head = (f"Operaciones parecidas en el backtest ({p.get('side')} #{p.get('ticket')}, vela "
                    f"{sim.get('bars_open')}, {fmt(sim.get('r_now'), '{:+.2f}')}R): ")
            if sim.get("enough"):
                lines.append(head + f"{sim.get('cases')} casos · {fmt(sim.get('win_share'), '{:.0%}')} acabaron "
                                    f"ganando · resultado medio si se mantiene {fmt(sim.get('mean_final_r'), '{:+.2f}')}R "
                                    f"(cerrar ahora {fmt(sim.get('r_now'), '{:+.2f}')}R). Solo informativo")
            else:
                lines.append(head + f"solo {sim.get('cases', 0)} casos: sin base para sacar conclusiones")
        adaptive = (st.get("adaptive_risk") or {}) if live else {}
        if adaptive.get("enabled") and (adaptive.get("multiplier") or 1) < 1:
            lines.append(f"Riesgo adaptativo: {adaptive.get('streak')} pérdidas seguidas -> riesgo "
                         f"{fmt(adaptive.get('risk_percent'), '{:.2f}')}% "
                         f"({fmt(adaptive.get('multiplier'), '{:.0%}')} del normal)")
        news = (st.get("news") or {}) if live else {}
        if news:
            ev_n = news.get("event") or {}
            curs = ", ".join(news.get("currencies") or [])
            if ev_n:
                when = str(ev_n.get("time", "")).replace("T", " ")
                txt = (f"{when} {ev_n.get('currency')} {ev_n.get('title')} ({ev_n.get('impact')})")
                lines.append(("PAUSA POR NOTICIA: " if ev_n.get("blocking") else f"Próxima noticia ({curs}): ")
                             + txt)
            elif news.get("error"):
                lines.append(f"Noticias ({curs}): {news['error']} - no se bloquea nada")
            else:
                lines.append(f"Noticias ({curs}): ninguna relevante esta semana")
        if live and st.get("next_evolution"):
            lines.append("Próxima búsqueda de parámetros: " + str(st["next_evolution"]).replace("T", " "))
        stats = (st.get("signal_stats") or {}) if live else {}
        if stats:
            blocked = ", ".join(f"{k} {v}" for k, v in (stats.get("blocked") or {}).items())
            txt = (f"Desde que arrancó: {stats.get('signals', 0)} señal(es), {stats.get('opened', 0)} "
                   f"{'simulada(s)' if st.get('dry_run') else 'operada(s)'}")
            if blocked:
                txt += f"; bloqueadas: {blocked}"
            if stats.get("last"):
                txt += f". Última: {stats['last']}"
            lines.append(txt)
        self.d_strategy.configure(text="\n".join(lines))
        self._render_evolution(paths)

    def _render_evolution(self, paths: Any) -> None:
        stamp = (paths.name, _mtime(paths.evolved), _mtime(paths.history))
        if stamp == self._results_stamp:
            return
        self._results_stamp = stamp
        for tree in (self.params_tree, self.metrics_tree, self.history_tree):
            tree.delete(*tree.get_children())
        evo = read_json(paths.evolved)
        if evo:
            ok = evo.get("accepted")
            self.verdict.configure(
                text=(f"{'ACEPTADO' if ok else 'DESCARTADO'} · "
                      f"{str(evo.get('timestamp', '')).replace('T', ' ')} · "
                      f"{evo.get('validation', '1 corte')} · motor {evo.get('backend', '?')}\n{evo.get('reason', '')}"),
                bg=C_OK_BG if ok else C_WARN_BG, fg=C_GREEN if ok else C_ORANGE)
            for key, value in (evo.get("params") or {}).items():
                self.params_tree.insert("", "end", values=(PARAM_LABELS.get(key, key), fmt(value, "{:g}")))
            is_m, oos_m = evo.get("in_sample") or {}, evo.get("out_of_sample") or {}
            for title, key, spec in (("Profit Factor", "profit_factor", "{:.3f}"), ("Operaciones", "trades", "{}"),
                                     ("% de acierto", "win_rate", "{:.1%}"),
                                     ("Beneficio neto (precio)", "net_profit", "{:.5f}"),
                                     ("Drawdown máx. (precio)", "max_drawdown", "{:.5f}"),
                                     ("Drawdown (pérdidas medias)", "dd_losses", "{:.1f}")):
                tag = ()
                if key == "profit_factor" and oos_m.get(key) is not None:
                    tag = ("ok",) if oos_m[key] >= 1 else ("bad",)
                if key == "net_profit" and any((m.get(key) or 0) < 0 for m in (is_m, oos_m)):
                    tag = ("bad",)
                self.metrics_tree.insert("", "end", tags=tag, values=(title, fmt(is_m.get(key), spec),
                                                                      fmt(oos_m.get(key), spec)))
            stab = evo.get("stability") or {}
            if stab.get("samples"):
                self.metrics_tree.insert("", "end", tags=("ok",) if (stab.get("median_pf") or 0) >= 1 else ("bad",),
                                         values=("Estabilidad (PF vecinos ±10%)", fmt(stab.get("median_pf")), "—"))
            mc = evo.get("monte_carlo") or {}
            if mc:
                self.metrics_tree.insert("", "end", tags=("ok",) if (mc.get("p_loss") or 0) <= 0.2 else ("bad",),
                                         values=("Monte Carlo: prob. pérdidas", "—", fmt(mc.get("p_loss"), "{:.0%}")))
                self.metrics_tree.insert("", "end", values=(
                    "Monte Carlo: drawdown peor 5%", "—", f"{fmt(mc.get('dd95_losses'), '{:g}')} × riesgo"))
            wins = evo.get("windows") or []
            self.windows_label.configure(text=("Ventanas de validación (PF / operaciones): " + " · ".join(
                f"{fmt(w.get('pf_oos'))} / {w.get('trades_oos')}" for w in wins)) if wins else "")
        else:
            self.verdict.configure(text="Sin resultados todavía: se generan al iniciar el bot.",
                                   bg=C_NEUTRAL, fg=C_TEXT)
            self.windows_label.configure(text="")
        try:
            lines = paths.history.read_text(encoding="utf-8").splitlines()[-100:]
        except OSError:
            lines = []
        for line in reversed(lines):
            rec = read_json_line(line)
            if rec:
                ok = rec.get("accepted")
                self.history_tree.insert("", "end", tags=("ok",) if ok else ("warn",), values=(
                    str(rec.get("timestamp", "")).replace("T", " ")[:16],
                    STRATEGY_SHORT.get(rec.get("strategy") or "", "Cruce medias"),
                    "Aceptado" if ok else "Descartado", f"{fmt(rec.get('pf_is'))} / {fmt(rec.get('pf_oos'))}"))

    # ------------------------------------------------------------- tarjetas
    def _render_cards(self) -> None:
        statuses = []
        for name in list_profiles():
            st = read_json(profile_paths(config_path_for(name)).status) or {}
            _label, _color, live = self._state_of(name, st)
            statuses.append((name, st, live))
        live_st = [st for _n, st, live in statuses if live]
        fresh = sorted((st for st in live_st if st.get("account")), key=lambda s: s.get("updated", ""))
        acc = (fresh[-1]["account"] if fresh else None) or self.last_account
        g = self._gcfg()
        if acc:
            name = str(acc.get("name") or "")
            if acc.get("demo") is False:
                second = (f"{name} · cuenta REAL".strip(" ·"), C_RED)
            elif name:
                second = f"{name} · demo" if acc.get("demo") else name
            else:
                second = "Solo cuenta DEMO" if g.get("require_demo") else ("Permite cuenta REAL", C_RED)
            self.card_account.set(f"{acc.get('equity', 0):,.2f}", C_TEXT,
                                  f"Equity · balance {acc.get('balance', 0):,.2f}", second)
        else:
            self.card_account.set("—", C_MUTED, "Se muestra con un bot en marcha",
                                  "o con 'Probar conexión MT5'")
        if fresh:
            st = fresh[-1]
            pnl = st.get("day_pnl_percent") or 0.0
            scope = "solo bots" if st.get("daily_loss_scope") == "bots" else "cuenta"
            bots = st.get("bots_pnl") or {}
            halted = any(s.get("phase") == "detenido_perdida" for s in live_st)
            self.card_day.set(f"{pnl:+.2f}%", C_RED if halted or pnl < 0 else (C_GREEN if pnl > 0 else C_TEXT),
                              f"{scope} · límite −{fmt(st.get('max_daily_loss_percent'), '{:g}')}%",
                              ("DETENIDO por pérdida diaria", C_RED) if halted else
                              (f"cerrado {fmt(bots.get('realized'), '{:+.2f}')} · abierto "
                               f"{fmt(bots.get('floating'), '{:+.2f}')}",
                               sign_color((bots.get("realized") or 0) + (bots.get("floating") or 0), C_MUTED))
                              if bots else "")
        else:
            self.card_day.set("—", C_MUTED, f"límite −{g.get('max_daily_loss_percent')}% "
                                            f"({g.get('daily_loss_scope')})")
        positions = [p for st in live_st for p in (st.get("positions") or [])]
        open_pnl = sum((p.get("profit") or 0) for p in positions)
        limit = int(g.get("max_open_positions_total") or 0)
        self.card_positions.set(f"{len(positions)}" + (f" / {limit}" if limit else ""), C_TEXT,
                                (f"resultado abierto {open_pnl:+.2f}",
                                 C_GREEN if open_pnl > 0 else (C_RED if open_pnl < 0 else C_MUTED)),
                                "límite entre todos los símbolos" if limit else "sin límite global")
        running = sum(1 for p in self.procs.values() if p.running)
        cfgs = [profile_config(n) or {} for n in list_profiles()]
        enabled = sum(1 for c in cfgs if c.get("enabled", True))
        real = sum(1 for c in cfgs if not c.get("simulation", True))
        weekly = self._expected_weekly_trades()
        self.card_bots.set(f"{running} en marcha", C_GREEN if running else C_MUTED,
                           f"{len(statuses)} símbolos · {enabled} activos",
                           (f"{real} en modo REAL", C_RED) if real else "todos en simulación",
                           f"~{weekly:.0f} operaciones/semana esperadas" if weekly >= 1 else
                           (f"~1 operación cada {7 / weekly:.0f} días esperada" if weekly > 0 else
                            "frecuencia esperada: sin validar todavía"))
        lab = "laboratorio analizando…" if self.lab_proc and self.lab_proc.running else ""
        scout = "explorador activo" if self.scout_proc and self.scout_proc.running else ""
        text = f"{running} bot(s) en marcha" if running else ""
        self.header_status.configure(text=" · ".join(t for t in (text, lab, scout) if t), fg="#a5d6a7")

    # ================================================================ acciones
    def add_symbols(self) -> None:
        """Buscador -> crea un perfil por símbolo elegido."""
        existing = {str((read_json(config_path_for(n)) or {}).get("symbol", "")) for n in list_profiles()}

        def open_browser(symbols: list[dict[str, Any]]) -> None:
            dialog = SymbolBrowser(self, symbols, "create", existing)
            self.wait_window(dialog)
            if dialog.result:
                created = self.create_profiles([
                    {"symbol": d["name"], "timeframe": dialog.result["timeframe"],
                     "strategy": dialog.result["strategy"], "spread": d.get("spread"),
                     "simulation": dialog.result["simulation"], "asset_class": d.get("asset_class"),
                     "long_only": d.get("long_only")} for d in dialog.result["symbols"]])
                self._report_created(created)

        self.with_symbol_list(open_browser)

    def create_profiles(self, items: list[dict[str, Any]]) -> list[str]:
        """Crea perfiles (símbolo, timeframe, estrategia, spread) y devuelve líneas de resumen."""
        existing = set(list_profiles())
        combos = {(c.get("symbol"), c.get("timeframe"), c.get("strategy"))
                  for c in (profile_config(n) or {} for n in existing)}
        magic = next_magic()
        out = []
        for it in items:
            key = (it["symbol"], it["timeframe"], it["strategy"])
            if key in combos:
                out.append(f"• {it['symbol']} {it['timeframe']} {STRATEGY_SHORT.get(it['strategy'], '')}: ya existe")
                continue
            name = profile_name_for_symbol(it["symbol"], it["timeframe"], existing, it["strategy"])
            if name is None:
                out.append(f"• {it['symbol']}: no se encontró un nombre de perfil libre")
                continue
            spread = it.get("spread")
            data = {"symbol": it["symbol"], "timeframe": it["timeframe"], "strategy": it["strategy"],
                    "max_spread": round_sig(spread * 2.5) if spread else DEFAULT_CONFIG["max_spread"],
                    "magic": magic, "enabled": True, "simulation": bool(it.get("simulation", True)),
                    "asset_class": it.get("asset_class") or "auto", "long_only": bool(it.get("long_only")),
                    "exit_override": str(it.get("exit_override") or "")}
            try:
                save_profile(data, config_path_for(name))
            except (ValueError, OSError) as exc:
                out.append(f"• {it['symbol']}: {exc}")
                continue
            existing.add(name)
            combos.add(key)
            note = (f"spread máx {data['max_spread']:g}" if spread
                    else "sin cotización: revise el spread máximo con Editar")
            out.append(f"+ {it['symbol']}{' (acción)' if it.get('asset_class') == 'accion' else ''} "
                       f"{it['timeframe']} · {STRATEGY_SHORT[it['strategy']]} · "
                       + (f"salida {EXIT_NAMES.get(data['exit_override'], data['exit_override'])} · "
                          if data["exit_override"] else "") +
                       f"{'simulación' if data['simulation'] else 'REAL'} · {note}")
            magic += 1
        self._refresh_table()
        return out

    def _report_created(self, lines: list[str]) -> None:
        if not lines:
            return
        total = len(list_profiles())
        g = self._gcfg()
        messagebox.showinfo(
            "Símbolos", "\n".join(lines) + f"\n\nAhora hay {total} símbolos. Cada uno arriesga "
            f"{g['risk_percent']:g}% por operación y como máximo habrá {g['max_open_positions_total']} "
            "posiciones a la vez.\nPulse 'Iniciar activos' para arrancarlos.", parent=self)

    def edit_profile(self) -> None:
        name = self.selected.get()
        if not name:
            return
        dialog = ProfileDialog(self, name)
        self.wait_window(dialog)
        if dialog.saved:
            self._results_stamp = None
            self._refresh_table()
            self._render_detail()

    def delete_profile(self) -> None:
        name = self.selected.get()
        if not name:
            return
        if name in self.procs and self.procs[name].running:
            messagebox.showwarning("Bot en marcha", "Detenga primero el bot de este símbolo.", parent=self)
            return
        cfg = profile_config(name) or {}
        if not messagebox.askyesno("Eliminar símbolo",
                                   f"¿Eliminar '{name}' ({cfg.get('symbol', '')} {cfg.get('timeframe', '')})?\n"
                                   "Se borra su configuración; logs e historial se conservan.", parent=self):
            return
        paths = profile_paths(config_path_for(name))
        for path in (paths.config, paths.evolved):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                messagebox.showerror("Error", str(exc), parent=self)
                return
        self.procs.pop(name, None)
        if self.table.exists(name):
            self.table.delete(name)
        names = list_profiles()
        self.selected.set("")
        if names:
            self.select_profile(names[0])

    # ------------------------------------------------------------ arrancar
    def _launch(self, name: str, force_evolve: bool = False) -> bool:
        cfg = profile_config(name)
        if cfg is None:
            messagebox.showerror("Configuración inválida", f"Revise '{name}' con Editar…", parent=self)
            return False
        bp = BotProcess(name, config_path_for(name), force_evolve=force_evolve)
        mode = "SIMULACIÓN" if cfg.get("simulation", True) else "ÓRDENES REALES"
        bp.buffer.append(f"### {datetime.now():%H:%M:%S} Iniciando · {cfg['symbol']} {cfg['timeframe']} · "
                         f"{STRATEGY_NAMES.get(cfg['strategy'], '')} · {mode}"
                         + (" · búsqueda nueva de parámetros" if force_evolve else ""))
        try:
            bp.start()
        except OSError as exc:
            messagebox.showerror("No se pudo iniciar", f"{name}: {exc}", parent=self)
            return False
        self.procs[name] = bp
        return True

    def _confirm_real(self, names: list[str]) -> bool:
        real = [n for n in names if not (profile_config(n) or {}).get("simulation", True)]
        if not real:
            return True
        return messagebox.askyesno(
            "Envío de órdenes", "Estos símbolos enviarán órdenes REALES a la cuenta:\n"
            + "\n".join(f"• {n}" for n in real) + "\n\n¿Continuar?", parent=self, icon="warning")

    def start_selected(self) -> None:
        name = self.selected.get()
        if not name or (name in self.procs and self.procs[name].running):
            return
        if self._confirm_real([name]) and self._launch(name):
            self._render_log_buffer()

    def start_active(self, confirm: bool = True) -> None:
        """Inicia todos los perfiles marcados como Activo que no estén en marcha."""
        names = [n for n in list_profiles()
                 if (profile_config(n) or {}).get("enabled", True)
                 and not (n in self.procs and self.procs[n].running)]
        if not names:
            if confirm:
                messagebox.showinfo("Iniciar activos", "No hay símbolos activos detenidos.", parent=self)
            return
        if confirm and not self._confirm_real(names):
            return
        started = sum(self._launch(n) for n in names)
        self._render_log_buffer()
        Toast(self, "Bots iniciados", f"{started} símbolo(s) arrancando: evolucionan y validan sus "
                                      "parámetros antes de operar.", C_GREEN)

    def stop_selected(self) -> None:
        bp = self.procs.get(self.selected.get())
        if bp and bp.running:
            bp.request_stop()
            self._append(bp, f"### {datetime.now():%H:%M:%S} Deteniendo… (las posiciones abiertas se "
                             "mantienen con su SL/TP)")

    def restart_selected(self) -> None:
        name = self.selected.get()
        bp = self.procs.get(name)
        if bp and bp.running:
            bp.restart = True
            bp.request_stop()
            self._append(bp, f"### {datetime.now():%H:%M:%S} Reiniciando para re-evolucionar…")
        elif name and self._confirm_real([name]) and self._launch(name, force_evolve=True):
            self._render_log_buffer()

    def stop_all(self) -> None:
        for bp in self.procs.values():
            if bp.running and not bp.stop_requested_at:
                bp.request_stop()
                self._append(bp, f"### {datetime.now():%H:%M:%S} Deteniendo…")

    def open_chart(self) -> None:
        """Abre el gráfico de velas del símbolo seleccionado."""
        name = self.selected.get()
        if not name:
            messagebox.showinfo("Gráfico", "Seleccione un símbolo en la tabla.", parent=self)
            return
        ChartWindow(self, name)

    def open_accounts(self) -> None:
        """Abre (o trae al frente) la ventana 'Cuentas y símbolos'."""
        dlg = getattr(self, "_accounts", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.lift()
            dlg.load()
            return
        self._accounts = AccountsDialog(self)

    def open_diagnostics(self) -> None:
        """Abre (o reutiliza) la ventana de diagnóstico y lanza la comprobación."""
        dlg = getattr(self, "_diag", None)
        if dlg is None or not dlg.winfo_exists():
            dlg = DiagnosticsDialog(self, self.open_diagnostics)
            self._diag = dlg
        else:
            dlg.lift()
            dlg.show_message("Comprobando…")
        g = self._gcfg()
        profiles = []
        for name in list_profiles():
            cfg = profile_config(name)
            if not cfg or not cfg.get("enabled", True):
                continue
            paths = profile_paths(config_path_for(name))
            st = read_json(paths.status) or {}
            _label, _color, live = self._state_of(name, st)
            profiles.append({"name": name, "cfg": cfg, "status": st if live else {},
                             "evolved": read_json(paths.evolved) or {}, "live": live})

        def task(mt5c: Any) -> dict[str, Any]:
            import diagnostics

            report = diagnostics.build_report(mt5c, g, profiles, LOG_DIR / "news_calendar.json")
            return {"report": report, "text": diagnostics.report_text(report)}

        def done(res: dict[str, Any]) -> None:
            if not dlg.winfo_exists():
                return
            if not res.get("ok"):
                dlg.show_message(f"No se pudo hacer el diagnóstico: {res.get('error')}", "bad")
                return
            dlg.show_report(res["report"], res["text"])

        self.run_mt5(READ_ONLY_DEMO, g.get("terminal_path") or None, task, done)

    def test_trade(self) -> None:
        """Abre una operación de PRUEBA (lote mínimo, solo DEMO) en el símbolo seleccionado."""
        name = self.selected.get()
        cfg = profile_config(name) if name else None
        if not cfg:
            messagebox.showinfo("Operación de prueba", "Seleccione un símbolo en la tabla.", parent=self)
            return
        dialog = TestTradeDialog(self, cfg)
        self.wait_window(dialog)
        if not dialog.result:
            return
        opts = dialog.result
        g = self._gcfg()
        bp = self.procs.get(name)

        def note(text: str) -> None:
            if bp:
                self._append(bp, f"### {datetime.now():%H:%M:%S} {text}")

        def task(mt5c: Any) -> dict[str, Any]:
            return mt5c.place_test_order(cfg["symbol"], opts["side"], cfg["timeframe"], opts["sl_mult"],
                                         opts["tp_mult"], int(g.get("atr_period", 14)), int(g.get("deviation", 20)))

        def done(res: dict[str, Any]) -> None:
            if not res.get("ok"):
                messagebox.showerror("Operación de prueba", res.get("error", "Error"), parent=self)
                return
            risk = f" · riesgo ≈ {res['risk']:.2f}" if res.get("risk") is not None else ""
            msg = (f"{res['side']} {res['lot']:g} {cfg['symbol']} @ {fmt_price(res['price'])} · SL "
                   f"{fmt_price(res['sl'])} · TP {fmt_price(res['tp'])}{risk}")
            note(f"Operación de PRUEBA abierta #{res['ticket']}: {msg}")
            Toast(self, "Operación de prueba abierta", msg + (f". Se cerrará en {opts['minutes']} min."
                                                              if opts["minutes"] else "."), C_GREEN, 12)
            if opts["minutes"]:
                self.after(int(opts["minutes"] * 60_000), lambda: self._close_test(res["ticket"], cfg, note))

        self.run_mt5(True, g.get("terminal_path") or None, task, done)

    def _close_test(self, ticket: int, cfg: dict[str, Any], note: Callable[[str], None]) -> None:
        g = self._gcfg()

        def done(res: dict[str, Any]) -> None:
            if not res.get("ok"):
                Toast(self, "Operación de prueba", f"No se pudo cerrar #{ticket}: {res.get('error')}", C_RED, 12)
                return
            if res["closed"]:
                result = res.get("result")
                txt = f"resultado {result:+.2f}" if result is not None else "cerrada"
                note(f"Operación de PRUEBA #{ticket} cerrada: {txt}")
                Toast(self, "Operación de prueba cerrada", f"{cfg['symbol']} #{ticket}: {txt}",
                      C_GREEN if (result or 0) >= 0 else C_RED, 12)
            else:
                note(f"Operación de PRUEBA #{ticket}: ya estaba cerrada (SL/TP o manual)")

        def task(mt5c: Any) -> dict[str, Any]:
            closed, result = mt5c.close_test_position(ticket, int(g.get("deviation", 20)))
            return {"closed": closed, "result": result}

        self.run_mt5(True, g.get("terminal_path") or None, task, done)

    def emergency_close(self) -> None:
        """Detiene todos los bots y cierra TODAS las posiciones abiertas con magic de los bots."""
        magics = {c["magic"] for c in (profile_config(n) for n in list_profiles()) if c}
        magics.add(20259999)  # operaciones de prueba (mt5_connector.TEST_MAGIC)
        if not magics:
            return
        if not messagebox.askyesno(
                "Cerrar posiciones de los bots",
                "Se detendrán TODOS los bots y se cerrarán a mercado todas sus posiciones abiertas "
                f"(magics {', '.join(map(str, sorted(magics)))}).\nSus operaciones manuales no se tocan."
                "\n\n¿Continuar?", parent=self, icon="warning"):
            return
        self.stop_all()
        g = self._gcfg()

        def done(res: dict[str, Any]) -> None:
            if res.get("ok"):
                Toast(self, "Cierre de emergencia",
                      f"{res['closed']} posición(es) cerrada(s)"
                      + (f", {res['failed']} con error (revise MT5)" if res.get("failed") else ""),
                      C_ORANGE if res.get("failed") else C_GREEN, 12)
            else:
                messagebox.showerror("Cierre de emergencia", res.get("error", "Error"), parent=self)

        def task(mt5c: Any) -> dict[str, Any]:
            closed, failed = mt5c.close_positions_by_magics(magics, int(g.get("deviation", 20)))
            return {"closed": closed, "failed": failed}

        self.run_mt5(False, g.get("terminal_path") or None, task, done)

    # ------------------------------------------------------------------ log
    @staticmethod
    def _line_tag(line: str) -> str | None:
        if line.startswith("###"):
            return "gui"
        if "ORDEN EJECUTADA" in line or "Posición cerrada" in line:
            return "order"
        if "[ERROR]" in line or "Traceback" in line:
            return "error"
        if "[DRY-RUN]" in line:
            return "dry"
        if "[ACEPTADO]" in line or "Parámetros ACEPTADOS" in line:
            return "accepted"
        if "[WARNING]" in line or "[DESCARTADO]" in line:
            return "warning"
        if "En espera |" in line:
            return "wait"
        return None

    def _append(self, bp: BotProcess, line: str) -> None:
        bp.buffer.append(line)
        if len(bp.buffer) > MAX_LOG_LINES:
            del bp.buffer[: len(bp.buffer) - MAX_LOG_LINES]
        if bp.profile == self.selected.get():
            self._insert_log([line])

    def _insert_log(self, lines: list[str], clear: bool = False) -> None:
        text = self.log_text
        at_end = text.yview()[1] > 0.98
        text.configure(state="normal")
        if clear:
            text.delete("1.0", "end")
        for line in lines:
            base = self._line_tag(line)
            if base == "order" and NEG_NUMBER_RE.search(line):
                base = "loss"  # operación cerrada con pérdida: línea en rojo
            tags: tuple[str, ...] = (base,) if base else ()
            pos = 0
            for match in NEG_NUMBER_RE.finditer(line):  # cada número negativo, en rojo
                text.insert("end", line[pos:match.start()], tags)
                text.insert("end", match.group(), tags + ("neg",))
                pos = match.end()
            text.insert("end", line[pos:] + "\n", tags)
        excess = int(text.index("end-1c").split(".")[0]) - MAX_LOG_LINES
        if excess > 0:
            text.delete("1.0", f"{excess + 1}.0")
        text.configure(state="disabled")
        if at_end or clear:
            text.see("end")

    def _render_log_buffer(self) -> None:
        name = self.selected.get()
        bp = self.procs.get(name)
        if bp and bp.buffer:
            self._insert_log(bp.buffer, clear=True)
            return
        if not name:
            self._insert_log([], clear=True)
            return
        log_path = LOG_DIR / profile_paths(config_path_for(name)).log_file
        lines = ["### Este símbolo no se ha iniciado desde esta ventana."]
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-150:]
            if tail:
                lines += [f"### Últimas líneas de {log_path.name}:"] + tail
        except OSError:
            pass
        self._insert_log(lines, clear=True)

    def _toast_for(self, bp: BotProcess, line: str) -> None:
        """Avisos emergentes para los eventos importantes del log de un bot."""
        cfg = profile_config(bp.profile) or {}
        who = f"{cfg.get('symbol', bp.profile)} {cfg.get('timeframe', '')}"
        msg = line.split(": ", 2)[-1] if ": " in line else line
        if "ORDEN EJECUTADA" in line:
            Toast(self, f"Orden ejecutada · {who}", msg, C_GREEN, 12)
        elif "Posición cerrada" in line:
            positive = "resultado +" in line
            Toast(self, f"Posición cerrada · {who}", msg, C_GREEN if positive else C_RED, 12)
        elif "[DRY-RUN]" in line and ("BUY" in line or "SELL" in line):
            Toast(self, f"Señal (simulación) · {who}", msg, C_BLUE)
        elif "TRADING DETENIDO" in line:
            Toast(self, "Detenido por pérdida diaria", msg, C_RED, 15)
        elif "PAUSADO por rendimiento" in line:
            Toast(self, f"Pausado · {who}", msg, C_ORANGE, 15)

    # ------------------------------------------------------------- bucles
    def _poll_processes(self) -> None:
        """Lee la salida de bots y laboratorio y detecta cuándo terminan (cada 250 ms)."""
        changed = False
        for bp in list(self.procs.values()):
            batch: list[str] = []
            try:
                while len(batch) < 500:
                    batch.append(bp.lines.get_nowait())
            except queue.Empty:
                pass
            for line in batch:
                self._append(bp, line)
                if len(batch) < 50:
                    self._toast_for(bp, line)
            if bp.running and bp.stop_requested_at and \
                    time.monotonic() - bp.stop_requested_at > STOP_TIMEOUT_SECONDS:
                bp.kill()
                self._append(bp, "### No respondió a tiempo: proceso terminado a la fuerza.")
            if not bp.running and not bp.reported and bp.lines.empty():
                bp.reported = True
                code = bp.exit_code
                self._append(bp, f"### {datetime.now():%H:%M:%S} Terminó · código {code}: "
                                 f"{EXIT_MEANING.get(code if code is not None else -1, 'terminado')}")
                if code not in (0, None) and not self._closing:
                    cfg = profile_config(bp.profile) or {}
                    Toast(self, f"{cfg.get('symbol', bp.profile)} se detuvo",
                          EXIT_MEANING.get(code, "terminado"), C_ORANGE if code == 4 else C_RED, 10)
                if bp.restart and not self._closing:
                    bp.restart = False
                    self._launch(bp.profile, force_evolve=True)
                    if bp.profile == self.selected.get():
                        self._render_log_buffer()
                changed = True
        if self.lab_proc is not None:
            self._poll_lab()
        if self.scout_proc is not None:
            self._poll_scout()
        for aux in (self.lab_proc, self.scout_proc):  # no respondió a la parada: terminar
            if aux and aux.running and aux.stop_requested_at and time.monotonic() - aux.stop_requested_at > 30:
                aux.kill()
        if changed:
            self._refresh_table()
        if self._closing and not any(p.running for p in self.procs.values()) and \
                not (self.lab_proc and self.lab_proc.running) and \
                not (self.scout_proc and self.scout_proc.running):
            self.destroy()
            return
        self.after(250, self._poll_processes)

    def _refresh_live(self) -> None:
        try:
            self._refresh_table()
            self._render_cards()
            self._render_detail()
            self._render_scout()
            name = self.selected.get()
            bp = self.procs.get(name)
            running = bool(bp and bp.running)
            self.btn_start.configure(state="disabled" if running or not name else "normal")
            self.btn_stop.configure(state="normal" if running and bp and not bp.stop_requested_at else "disabled")
        except Exception:  # noqa: BLE001 - nunca romper el bucle de la ventana
            logger.exception("Error actualizando la ventana")
        self.after(1500, self._refresh_live)

    # ============================================================ laboratorio
    def lab_add_symbols(self) -> None:
        current = set(self.lab_symbols.get(0, "end"))

        def open_browser(symbols: list[dict[str, Any]]) -> None:
            dialog = SymbolBrowser(self, symbols, "pick", current)
            self.wait_window(dialog)
            if dialog.result:
                for d in dialog.result["symbols"]:
                    if d["name"] not in current:
                        self.lab_symbols.insert("end", d["name"])
                        current.add(d["name"])

        self.with_symbol_list(open_browser)

    def lab_remove_symbols(self) -> None:
        for idx in reversed(self.lab_symbols.curselection()):
            self.lab_symbols.delete(idx)

    def lab_use_profiles(self) -> None:
        current = set(self.lab_symbols.get(0, "end"))
        for n in list_profiles():
            sym = (profile_config(n) or {}).get("symbol")
            if sym and sym not in current:
                self.lab_symbols.insert("end", sym)
                current.add(sym)

    def lab_run(self) -> None:
        symbols = list(self.lab_symbols.get(0, "end"))
        tfs = [tf for tf, v in self.lab_tfs.items() if v.get()]
        strats = [s for s, v in self.lab_strats.items() if v.get()]
        if not symbols or not tfs or not strats:
            messagebox.showinfo("Laboratorio", "Elija al menos un símbolo, un timeframe y una estrategia.",
                                parent=self)
            return
        try:
            bars = int(self.lab_bars.get())
        except ValueError:
            bars = 0
        total = len(symbols) * len(tfs) * len(strats) * (3 if self.lab_compare_exits.get() else 1)
        if total > 60 and not messagebox.askyesno(
                "Laboratorio", f"Son {total} combinaciones; puede tardar varios minutos. ¿Continuar?",
                parent=self):
            return
        cmd = [python_for_children(), "-u", str(BASE_DIR / "lab.py"), "--symbols", ",".join(symbols),
               "--timeframes", ",".join(tfs), "--strategies", ",".join(strats)]
        if self.lab_compare_exits.get():
            cmd += ["--exits", "ninguna,trailing,dejar_correr"]
        if bars > 0:
            cmd += ["--bars", str(bars)]
        self.lab_results = []
        self.lab_tree.delete(*self.lab_tree.get_children())
        self.lab_progress.configure(value=0, maximum=max(1, total))
        self.lab_status.configure(text="Iniciando…")
        bp = BotProcess("laboratorio", BASE_DIR / "lab.py", cmd=cmd, stop_flag_path=LAB_STOP_FLAG)
        try:
            bp.start()
        except OSError as exc:
            messagebox.showerror("Laboratorio", str(exc), parent=self)
            return
        self.lab_proc = bp
        self.btn_lab_run.configure(state="disabled")
        self.btn_lab_stop.configure(state="normal")

    def lab_stop(self) -> None:
        if self.lab_proc and self.lab_proc.running:
            self.lab_proc.request_stop()
            self.lab_status.configure(text="Deteniendo después de las combinaciones en curso…")

    def _poll_lab(self) -> None:
        bp = self.lab_proc
        if bp is None:
            return
        try:
            while True:
                line = bp.lines.get_nowait()
                if line.startswith("LAB_PROGRESS "):
                    info = read_json_line(line[len("LAB_PROGRESS "):]) or {}
                    if info.get("total"):
                        self.lab_progress.configure(maximum=info["total"], value=info.get("done", 0))
                    self.lab_status.configure(text=info.get("message", ""))
                    if info.get("stage") == "error":
                        bp.last_error = info.get("message", "")
                elif line.startswith("LAB_RESULT "):
                    res = read_json_line(line[len("LAB_RESULT "):])
                    if res:
                        self.lab_results.append(res)
                        self._render_lab_results()
                elif "[ERROR]" in line or "Traceback" in line:
                    self.lab_status.configure(text=line[-200:])
                elif line.strip() and "[INFO]" not in line:
                    bp.last_line = line.strip()[-200:]
        except queue.Empty:
            pass
        if not bp.running and bp.lines.empty() and not bp.reported:
            bp.reported = True
            self.btn_lab_run.configure(state="normal")
            self.btn_lab_stop.configure(state="disabled")
            if bp.exit_code not in (0, None):
                detail = (bp.last_error or bp.last_line
                          or f"código {bp.exit_code}. Vea logs/lab.log.")
                self.lab_status.configure(text=f"El laboratorio terminó con error: {detail}")
            else:
                accepted = sum(1 for r in self.lab_results if r.get("accepted"))
                Toast(self, "Laboratorio terminado",
                      f"{accepted} de {len(self.lab_results)} combinaciones superaron la validación.",
                      C_GREEN if accepted else C_ORANGE, 12)

    def _expected_weekly_trades(self) -> float:
        """
        Suma de la frecuencia de validación (op./semana) de los símbolos ACTIVOS cuya
        última evolución fue aceptada. Es una estimación: sale del backtest de validación.
        """
        total = 0.0
        for name in list_profiles():
            cfg = profile_config(name) or {}
            if not cfg.get("enabled", True):
                continue
            path = profile_paths(config_path_for(name)).evolved
            stamp = _mtime(path)
            cached = self._weekly_cache.get(name)
            if cached is None or cached[0] != stamp:
                evo = read_json(path) or {}
                value = float(evo.get("trades_per_week") or 0.0) if evo.get("accepted") else 0.0
                cached = (stamp, value)
                self._weekly_cache[name] = cached
            total += cached[1]
        return total

    def _render_lab_results(self) -> None:
        from lab import score

        if getattr(self, "lab_sort", None) is not None and self.lab_sort.get() == "Frecuencia":
            self.lab_results.sort(key=lambda r: (1 if r.get("accepted") else 0,
                                                 float(r.get("trades_per_week") or 0.0)), reverse=True)
        else:
            self.lab_results.sort(key=score, reverse=True)
        tree = self.lab_tree
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        for r in self.lab_results:
            iid = lab_key(r)
            if tree.exists(iid):
                continue
            ok = r.get("accepted")
            tree.insert("", "end", iid=iid, tags=("ok",) if ok else ("idle",), values=(
                "Sí" if ok else "No",
                r["symbol"] + (" (acción)" if r.get("asset_class") == "accion" else ""),
                r["timeframe"], STRATEGY_SHORT.get(r["strategy"], r["strategy"]),
                fmt(r.get("pf_oos")), fmt(r.get("trades_oos"), "{}"), r.get("windows") or "—",
                fmt(r.get("pf_is")), fmt(r.get("win_rate_oos"), "{:.0%}"), fmt(r.get("trades_per_week"), "{:.1f}"),
                EXIT_NAMES.get(str(r.get("exit") or ""), r.get("exit") or "—") if r.get("exit_compared") else "general",
                "" if ok else str(r.get("reason", ""))[:120]))
        keep = [i for i in selected if tree.exists(i)]
        if keep:
            tree.selection_set(keep)
        ok_rows = [r for r in self.lab_results if r.get("accepted")]
        freq = sum(float(r.get("trades_per_week") or 0.0) for r in ok_rows)
        self.lab_summary.configure(text=f"{len(self.lab_results)} combinaciones · {len(ok_rows)} aceptadas"
                                        + (f" (~{freq:.0f} op./semana entre todas)" if freq >= 1 else ""))

    def _load_lab_results(self) -> None:
        data = read_json(LAB_RESULTS_PATH) or {}
        self.lab_results = list(data.get("results") or [])
        if self.lab_results:
            self._render_lab_results()
            self.lab_status.configure(text=f"Últimos resultados: {str(data.get('started', '')).replace('T', ' ')}")
        for s in data.get("symbols") or []:
            self.lab_symbols.insert("end", s)

    def lab_activate(self) -> None:
        selected = set(self.lab_tree.selection())
        chosen = [r for r in self.lab_results if lab_key(r) in selected]
        if not chosen:
            messagebox.showinfo("Laboratorio", "Seleccione una o varias filas (mejor las válidas).",
                                parent=self)
            return
        rejected = [r for r in chosen if not r.get("accepted")]
        if rejected and not messagebox.askyesno(
                "Combinaciones descartadas", f"{len(rejected)} de las elegidas NO superaron la validación. "
                "¿Activarlas igualmente (en simulación)?", parent=self):
            return
        lines = self.create_profiles([{"symbol": r["symbol"], "timeframe": r["timeframe"],
                                       "strategy": r["strategy"], "spread": r.get("spread"),
                                       "simulation": True, "asset_class": r.get("asset_class"),
                                       "long_only": r.get("long_only"),
                                       "exit_override": r.get("exit") if r.get("exit_compared") else ""}
                                      for r in chosen])
        self.notebook.select(self.tab_operation)
        self._report_created(lines)

    # ============================================================= explorador
    def _load_scout_form(self) -> None:
        g = self._gcfg()
        self.scout_cats.delete(0, "end")
        for cat in g.get("scout_categories") or []:
            self.scout_cats.insert("end", cat)
            self.scout_cats.selection_set("end")
        for tf, var in self.scout_tfs.items():
            var.set(tf in (g.get("scout_timeframes") or []))
        for st, var in self.scout_strats.items():
            var.set(st in (g.get("scout_strategies") or []))
        for key, var in self.scout_vars.items():
            value = g.get(key, DEFAULT_CONFIG[key])
            var.set(f"{value:g}" if isinstance(value, float) else str(value))
        self.scout_enabled.set(bool(g.get("scout_enabled")))
        self._render_scout(force=True)

    def scout_load_categories(self) -> None:
        """Rellena la lista de categorías con las del bróker (y cuántos símbolos tiene cada una)."""
        chosen = {self.scout_cats.get(i).strip().split("  (")[0] for i in self.scout_cats.curselection()}

        def fill(symbols: list[dict[str, Any]]) -> None:
            counts: dict[str, int] = {}
            subs: dict[str, dict[str, int]] = {}
            for d in symbols:
                if d.get("tradable", True):
                    cat = d["category"]
                    sub = d.get("subcategory") or cat
                    counts[cat] = counts.get(cat, 0) + 1
                    if sub != cat:
                        subs.setdefault(cat, {})[sub] = subs.get(cat, {}).get(sub, 0) + 1
            self.scout_cats.delete(0, "end")
            for cat in sorted(counts, key=str.lower):
                self.scout_cats.insert("end", f"{cat}  ({counts[cat]})")
                if cat in chosen:
                    self.scout_cats.selection_set("end")
                if len(subs.get(cat, {})) > 1:
                    for sub in sorted(subs[cat], key=str.lower):
                        self.scout_cats.insert("end", f"      {sub}  ({subs[cat][sub]})")
                        if sub in chosen:
                            self.scout_cats.selection_set("end")

        self.with_symbol_list(fill, force=True)

    def _scout_values(self) -> dict[str, Any]:
        """Lee el formulario del explorador; ValueError si algo es inválido."""
        values: dict[str, Any] = {
            "scout_categories": [self.scout_cats.get(i).strip().split("  (")[0]
                                 for i in self.scout_cats.curselection()],
            "scout_timeframes": [tf for tf, v in self.scout_tfs.items() if v.get()],
            "scout_strategies": [st for st, v in self.scout_strats.items() if v.get()],
            "scout_enabled": bool(self.scout_enabled.get()),
        }
        for key, var in self.scout_vars.items():
            raw = var.get().strip().replace(",", ".")
            try:
                values[key] = float(raw) if isinstance(DEFAULT_CONFIG[key], float) else int(raw)
            except ValueError as exc:
                raise ValueError(f"Valor inválido en {key}: {raw!r}") from exc
        errors = validate_config({**self._gcfg(), **values})
        if errors:
            raise ValueError("\n".join(f"• {e}" for e in errors))
        if not values["scout_categories"]:
            raise ValueError("Marque al menos una categoría (pulse 'Cargar' para ver las del bróker).")
        return values

    def scout_save(self, quiet: bool = False) -> bool:
        """Guarda la configuración del explorador y arranca/detiene el modo automático."""
        try:
            values = self._scout_values()
            save_global_config({**self._gcfg(), **values}, BASE_DIR)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Explorador", str(exc), parent=self)
            return False
        running = bool(self.scout_proc and self.scout_proc.running)
        if values["scout_enabled"] and not running:
            self.scout_start_loop()
        elif not values["scout_enabled"] and running:
            self.scout_stop()
        elif not quiet:
            Toast(self, "Explorador", "Configuración guardada.", C_GREEN)
        return True

    def _start_scout(self, args: list[str]) -> bool:
        if self.scout_proc and self.scout_proc.running:
            return True
        SCOUT_STOP_FLAG.unlink(missing_ok=True)  # una parada antigua cortaría la nueva exploración
        cmd = [python_for_children(), "-u", str(BASE_DIR / "scout.py")] + args
        bp = BotProcess("explorador", BASE_DIR / "scout.py", cmd=cmd, stop_flag_path=SCOUT_STOP_FLAG)
        try:
            bp.start()
        except OSError as exc:
            messagebox.showerror("Explorador", str(exc), parent=self)
            return False
        self.scout_proc = bp
        return True

    def scout_start_loop(self) -> None:
        """Arranca el explorador automático (explora ya y luego cada N minutos)."""
        if self._start_scout(["--loop"]):
            self.scout_status.configure(text="Explorador automático en marcha…")

    def scout_now(self) -> None:
        """Explora ahora (si el automático está en marcha, le pide una exploración inmediata)."""
        if not self.scout_save(quiet=True):
            return
        if self.scout_proc and self.scout_proc.running:
            SCOUT_NOW_FLAG.parent.mkdir(parents=True, exist_ok=True)
            SCOUT_NOW_FLAG.write_text(datetime.now().isoformat(), encoding="utf-8")
            self.scout_status.configure(text="Exploración solicitada…")
        elif self._start_scout(["--once"]):
            self.scout_status.configure(text="Explorando…")

    def scout_stop(self) -> None:
        if self.scout_proc and self.scout_proc.running:
            self.scout_proc.request_stop()
            self.scout_status.configure(text="Deteniendo el explorador…")

    def _poll_scout(self) -> None:
        bp = self.scout_proc
        if bp is None:
            return
        proposals: list[dict[str, Any]] = []
        try:
            while True:
                line = bp.lines.get_nowait()
                if line.startswith("SCOUT_PROGRESS "):
                    info = read_json_line(line[len("SCOUT_PROGRESS "):]) or {}
                    if info.get("total"):
                        self.scout_progress.configure(maximum=info["total"], value=info.get("done", 0))
                    self.scout_status.configure(text=info.get("message", ""))
                    if info.get("stage") == "error":
                        bp.last_error = info.get("message", "")
                    if info.get("stage") == "fin":
                        self._render_scout(force=True)
                elif line.startswith("SCOUT_PROPOSAL "):
                    proposals.append(read_json_line(line[len("SCOUT_PROPOSAL "):]) or {})
                elif "[ERROR]" in line or "Traceback" in line:
                    self.scout_status.configure(text=line[-200:])
                elif line.strip() and "[INFO]" not in line:
                    bp.last_line = line.strip()[-200:]
        except queue.Empty:
            pass
        if len(proposals) == 1:
            p = proposals[0]
            Toast(self, "Nueva propuesta del explorador",
                  f"{p.get('symbol')} {p.get('timeframe')} · {STRATEGY_SHORT.get(p.get('strategy', ''), '')} "
                  f"· PF validación {fmt(p.get('pf_oos'))} ({p.get('trades_oos')} op.). "
                  "Revísela en la pestaña Explorador.", C_GREEN, 15)
        elif proposals:
            names = ", ".join(f"{p.get('symbol')} {p.get('timeframe')}" for p in proposals[:6])
            Toast(self, f"{len(proposals)} propuestas nuevas del explorador",
                  f"{names}{'…' if len(proposals) > 6 else ''}. Revíselas en la pestaña Explorador.", C_GREEN, 15)
        if not bp.running and bp.lines.empty() and not bp.reported:
            bp.reported = True
            self._render_scout(force=True)
            if bp.exit_code not in (0, None):
                detail = (bp.last_error or bp.last_line
                          or f"código {bp.exit_code}. Vea logs/scout.log.")
                self.scout_status.configure(text=f"El explorador terminó con error: {detail}")
            elif not self._closing:
                self.scout_status.configure(text="Explorador detenido." if bp.stop_requested_at
                                            else self.scout_status.cget("text"))
        running = bool(bp.running)
        self.btn_scout_stop.configure(state="normal" if running else "disabled")

    def _scout_decisions(self) -> dict[str, Any]:
        data = read_json(SCOUT_DECISIONS_PATH) or {}
        data.setdefault("dismissed", [])
        return data

    def _render_scout(self, force: bool = False) -> None:
        dismissed = set(self._scout_decisions()["dismissed"])
        existing = {f"{c['symbol']}|{c['timeframe']}|{c['strategy']}"
                    for c in (profile_config(n) for n in list_profiles()) if c}
        stamp = (_mtime(SCOUT_STATE_PATH), _mtime(SCOUT_DECISIONS_PATH), len(existing))
        if stamp == self._scout_stamp and not force:
            return
        self._scout_stamp = stamp
        state = read_json(SCOUT_STATE_PATH) or {}
        need = int(self._gcfg().get("scout_confirmations", 2))
        for tree in (self.scout_tree, self.scout_watch):
            tree.delete(*tree.get_children())
        for key, c in sorted((state.get("candidates") or {}).items(),
                             key=lambda kv: -float((kv[1].get("last") or {}).get("pf_oos") or 0)):
            if key in dismissed or key in existing:
                continue
            last = c.get("last") or {}
            if c.get("proposed"):
                self.scout_tree.insert("", "end", iid=key, tags=("ok",), values=(
                    c["symbol"] + (" (acción)" if last.get("asset_class") == "accion" else ""), c["timeframe"], STRATEGY_SHORT.get(c["strategy"], c["strategy"]),
                    fmt(last.get("pf_oos")), fmt(last.get("trades_oos"), "{}"), last.get("windows") or "—",
                    fmt(last.get("pf_is")), fmt(last.get("trades_per_week"), "{:.1f}"), f"{c.get('streak')}x",
                    str(c.get("proposed_at", "")).replace("T", " ")[:16]))
            else:
                self.scout_watch.insert("", "end", iid=key, tags=("info",), values=(
                    c["symbol"], c["timeframe"], STRATEGY_SHORT.get(c["strategy"], c["strategy"]),
                    fmt(last.get("pf_oos")), fmt(last.get("trades_oos"), "{}"),
                    f"{c.get('streak')} de {need}", str(c.get("last_seen", "")).replace("T", " ")[:16]))
        summ = state.get("last_summary") or {}
        parts = []
        if summ:
            title = "Exploración DETENIDA" if summ.get("stopped") else "Última exploración"
            parts.append(f"{title} {str(summ.get('time', '')).replace('T', ' ')[:16]}: "
                         f"{summ.get('symbols')} símbolos, {summ.get('combinations')} combinaciones, "
                         f"{summ.get('accepted')} aceptadas, {summ.get('new_proposals')} propuestas nuevas "
                         f"({summ.get('seconds')} s).")
            counts = summ.get("skipped_counts") or {}
            if counts:
                parts.append("Omitidos: " + ", ".join(f"{n} por {k}" for k, n in
                                                      sorted(counts.items(), key=lambda kv: -kv[1])) + ".")
        if state.get("running") and state.get("next_scan"):
            parts.append(f"Próxima: {str(state['next_scan']).replace('T', ' ')[:16]}.")
        if dismissed:
            parts.append(f"{len(dismissed)} descartadas.")
        self.scout_summary.configure(text=" ".join(parts) or "Todavía no se ha explorado. Elija categorías y "
                                                            "pulse 'Explorar ahora'.")

    def scout_activate(self) -> None:
        state = read_json(SCOUT_STATE_PATH) or {}
        watching = list(self.scout_watch.selection())
        keys = list(self.scout_tree.selection()) + watching
        if not keys:
            messagebox.showinfo("Explorador", "Seleccione una o varias filas en 'Propuestas' o en "
                                              "'En observación' y vuelva a pulsar 'Activar seleccionadas'.",
                                parent=self)
            return
        if watching:
            names = ", ".join(k.replace("|", " ") for k in watching[:6]) + ("…" if len(watching) > 6 else "")
            if not messagebox.askyesno(
                    "Explorador",
                    f"{len(watching)} de las seleccionadas aún NO están confirmadas ({names}).\n\n"
                    "Solo pasaron una exploración: puede ser suerte. Lo prudente es esperar a que se confirmen "
                    "con datos nuevos.\n\n¿Activarlas igualmente (en simulación)?", parent=self):
                return
        items = []
        for key in keys:
            c = (state.get("candidates") or {}).get(key)
            if c:
                last = c.get("last") or {}
                items.append({"symbol": c["symbol"], "timeframe": c["timeframe"], "strategy": c["strategy"],
                              "spread": last.get("spread"), "simulation": True,
                              "asset_class": last.get("asset_class"), "long_only": last.get("long_only")})
        lines = self.create_profiles(items)
        self._render_scout(force=True)
        self.notebook.select(self.tab_operation)
        self._report_created(lines)

    def scout_dismiss(self) -> None:
        keys = list(self.scout_tree.selection()) + list(self.scout_watch.selection())
        if not keys:
            messagebox.showinfo("Explorador", "Seleccione las propuestas a descartar.", parent=self)
            return
        data = self._scout_decisions()
        data["dismissed"] = sorted(set(data["dismissed"]) | set(keys))
        write_json_atomic(SCOUT_DECISIONS_PATH, data)
        self._render_scout(force=True)

    def scout_reset_dismissed(self) -> None:
        if self._scout_decisions()["dismissed"] and messagebox.askyesno(
                "Explorador", "¿Volver a considerar todas las combinaciones descartadas?", parent=self):
            write_json_atomic(SCOUT_DECISIONS_PATH, {"dismissed": []})
            self._render_scout(force=True)

    # ========================================================== estadísticas
    def refresh_stats(self) -> None:
        by_magic: dict[int, tuple[str, dict[str, Any]]] = {}
        for n in list_profiles():
            cfg = profile_config(n)
            if cfg:
                by_magic[cfg["magic"]] = (n, cfg)
        if not by_magic:
            self.stats_status.configure(text="No hay símbolos configurados.")
            return
        days = int(self.stats_days.get().split()[0])
        self.stats_status.configure(text="Leyendo operaciones de MT5…")
        g = self._gcfg()

        def done(res: dict[str, Any]) -> None:
            if not res.get("ok"):
                self.stats_status.configure(text=res.get("error", "Error"))
                return
            self._render_stats(res["deals"], by_magic, days)

        self.run_mt5(READ_ONLY_DEMO, g.get("terminal_path") or None,
                     lambda m: {"deals": m.get_bot_deals(set(by_magic), days=days, limit=None)}, done)

    def _render_stats(self, deals: list[dict[str, Any]], by_magic: dict[int, tuple[str, dict[str, Any]]],
                      days: int) -> None:
        deals = sorted(deals, key=lambda d: d.get("close_ts", 0))
        self.chart.set_data([d["close_time"][:10] for d in deals], [d["profit"] for d in deals])
        tree = self.stats_tree
        tree.delete(*tree.get_children())
        groups: dict[int, list[dict[str, Any]]] = {}
        for d in deals:
            groups.setdefault(d.get("magic", 0), []).append(d)

        def stats(rows: list[dict[str, Any]]) -> tuple[int, float, float, float, float]:
            profits = [r["profit"] for r in rows]
            gains = sum(p for p in profits if p > 0)
            losses = -sum(p for p in profits if p <= 0)
            pf = gains / losses if losses > 0 else (float("inf") if gains > 0 else 0.0)
            acc, peak, dd = 0.0, 0.0, 0.0
            for p in profits:
                acc += p
                peak = max(peak, acc)
                dd = max(dd, peak - acc)
            wins = sum(1 for p in profits if p > 0)
            return len(profits), (wins / len(profits) if profits else 0.0), pf, sum(profits), dd

        for magic, (name, cfg) in by_magic.items():
            rows = groups.get(magic, [])
            n, win, pf, net, dd = stats(rows)
            evo = read_json(profile_paths(config_path_for(name)).evolved) or {}
            pf_val = (evo.get("out_of_sample") or {}).get("profit_factor")
            if n == 0:
                verdict, tag = "sin operaciones en el periodo", "idle"
            elif n < 10:
                verdict, tag = "muestra pequeña: aún no es concluyente", "info"
            elif pf_val and pf < 0.7 * min(pf_val, 2.5):
                verdict, tag = "rinde por debajo de lo esperado en la validación", "bad"
            elif pf >= 1:
                verdict, tag = "en línea o mejor de lo esperado", "ok"
            else:
                verdict, tag = "en pérdidas", "bad"
            if n and net < 0:
                tag = "bad"  # resultado negativo: fila en rojo
            tree.insert("", "end", tags=(tag,), values=(
                name, cfg["symbol"], n, fmt(win if n else None, "{:.0%}"),
                "∞" if pf == float("inf") else fmt(pf if n else None), fmt(pf_val),
                fmt(net if n else None, "{:+.2f}"), fmt(dd if n else None, "{:.2f}"), verdict))
        n, win, pf, net, dd = stats(deals)
        pf_txt = "∞" if pf == float("inf") else f"{pf:.2f}"
        self.stats_status.configure(text=f"Últimos {days} días: {n} operaciones · {win:.0%} acierto · "
                                         f"PF {pf_txt} · resultado {net:+.2f} · drawdown {dd:.2f}",
                                    foreground=sign_color(net if n else None, C_MUTED))

    # =================================================== configuración general
    def _load_global_form(self) -> None:
        try:
            cfg = load_global_config(BASE_DIR)
        except ValueError as exc:
            cfg = dict(DEFAULT_CONFIG)
            self._set_cfg_status(f"global_config.json inválido, se muestran valores por defecto: {exc}", C_RED)
        self._fill_global(cfg)

    def _fill_global(self, cfg: dict[str, Any]) -> None:
        self._loading = True
        for fld in ALL_FIELDS:
            value = cfg.get(fld.key, DEFAULT_CONFIG.get(fld.key))
            var = self.gvars[fld.key]
            if value is None and fld.kind in ("float", "int"):
                var.set("")
            elif fld.kind == "bool":
                var.set(bool(value))
            elif fld.kind == "optint":
                var.set("" if value is None else str(value))
            elif fld.kind == "float":
                var.set(f"{float(value):.6f}".rstrip("0").rstrip("."))
            elif fld.key == "trading_hours":
                var.set(value or "24 h")
            else:
                var.set(str(value))
        self._loading = False
        self.gdirty = False

    def _mark_gdirty(self, *_args: Any) -> None:
        if not self._loading:
            self.gdirty = True
            self._set_cfg_status("Hay cambios sin guardar.", C_ORANGE)

    def _set_cfg_status(self, text: str, color: str = "") -> None:
        self.cfg_status.configure(text=text, fg=themed(color) or C_MUTED)

    def collect_global(self) -> dict[str, Any]:
        """Lee el formulario de la configuración general; ValueError si algo es inválido."""
        data = dict(self._gcfg())
        for fld in ALL_FIELDS:
            raw = self.gvars[fld.key].get()
            if fld.kind == "bool":
                data[fld.key] = bool(raw)
                continue
            raw = str(raw).strip()
            if fld.kind == "optint":
                data[fld.key] = int(raw) if raw else None
            elif fld.key == "trading_hours":
                data[fld.key] = "" if raw.lower().replace(" ", "") in ("", "24h", "24") else raw
            elif fld.kind in ("str", "secret", "choice", "combo"):
                data[fld.key] = raw
            else:
                if not raw:
                    raise ValueError(f"El campo '{fld.label}' está vacío")
                try:
                    data[fld.key] = float(raw) if fld.kind == "float" else int(raw)
                except ValueError as exc:
                    raise ValueError(f"Valor inválido en '{fld.label}': {raw!r}") from exc
        errors = validate_config(data)
        if errors:
            raise ValueError("\n".join(f"• {e}" for e in errors))
        return data

    def save_global(self, quiet: bool = False) -> bool:
        try:
            data = self.collect_global()
            save_global_config(data, BASE_DIR)
        except (ValueError, OSError) as exc:
            self._set_cfg_status("No se guardó: revise los campos.", C_RED)
            messagebox.showerror("Configuración inválida", str(exc), parent=self)
            return False
        self.gdirty = False
        if data.get("theme", "claro") != THEME:
            self.apply_theme(str(data.get("theme", "claro")))
        running = sum(1 for p in self.procs.values() if p.running)
        extra = f" Los {running} bots en marcha aplican los cambios." if running else ""
        self._set_cfg_status(f"Configuración general guardada.{extra}", C_GREEN)
        if not quiet:
            Toast(self, "Configuración guardada", f"Se aplica a todos los símbolos.{extra}", C_GREEN)
        return True

    def reset_defaults(self) -> None:
        if messagebox.askyesno("Valores por defecto", "¿Reemplazar el formulario por los valores por defecto?\n"
                               "(No se guarda hasta pulsar 'Guardar configuración'.)", parent=self):
            self._fill_global(DEFAULT_CONFIG)
            self.gdirty = True
            self._set_cfg_status("Valores por defecto cargados (sin guardar).", C_ORANGE)

    # ------------------------------------------------------- copias de seguridad
    def _auto_backup(self) -> None:
        g = self._gcfg()
        if not g.get("auto_backup", True):
            return
        try:
            import backup

            backup.auto_backup(BASE_DIR, int(g.get("backups_keep", 10)))
        except Exception:  # noqa: BLE001 - nunca impide abrir la ventana
            logger.exception("No se pudo hacer la copia automática")

    def backup_now(self) -> None:
        import backup

        if self.gdirty and not self.save_global(quiet=True):
            return
        try:
            path = backup.create_backup(BASE_DIR, "manual")
        except OSError as exc:
            messagebox.showerror("Copia de seguridad", str(exc), parent=self)
            return
        self._set_cfg_status(f"Copia creada: backups/{path.name}", C_GREEN)
        Toast(self, "Copia de seguridad creada", f"backups/{path.name}", C_GREEN)

    def restore_from_backup(self) -> None:
        import backup
        from tkinter import filedialog

        running = [n for n, p in self.procs.items() if p.running]
        if running:
            messagebox.showinfo("Restaurar copia", "Detenga primero los bots en marcha ("
                                + ", ".join(running) + ") para restaurar una copia.", parent=self)
            return
        folder = backup.backup_dir(BASE_DIR)
        folder.mkdir(parents=True, exist_ok=True)
        path = filedialog.askopenfilename(parent=self, title="Elegir copia de seguridad",
                                          initialdir=str(folder), filetypes=[("Copias del bot", "*.zip")])
        if not path:
            return
        try:
            info = backup.read_manifest(Path(path))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Restaurar copia", f"No es una copia válida: {exc}", parent=self)
            return
        created = str(info.get("created", "")).replace("T", " ") or "fecha desconocida"
        if not messagebox.askyesno(
                "Restaurar copia",
                f"Copia del {created} ({len(info.get('files') or [])} archivos).\n\nSe sustituirá la "
                "configuración actual (general, símbolos y parámetros); los símbolos que no estaban en la "
                "copia se eliminarán. Antes se guarda una copia del estado actual.\n\n¿Restaurar?",
                parent=self, icon="warning"):
            return
        try:
            restored, previous = backup.restore_backup(Path(path), BASE_DIR)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Restaurar copia", str(exc), parent=self)
            return
        self._load_global_form()
        self._refresh_table()
        names = list_profiles()
        if names:
            self.select_profile(names[0])
        new_theme = str(self._gcfg().get("theme", "claro"))
        if new_theme != THEME:
            self.apply_theme(new_theme)
        self._set_cfg_status(f"Copia restaurada ({len(restored)} archivos). Estado anterior guardado en "
                             f"backups/{previous.name}", C_GREEN)
        Toast(self, "Copia restaurada", f"{len(restored)} archivos · estado anterior en backups/{previous.name}",
              C_GREEN, 10)

    def open_backup_folder(self) -> None:
        import backup

        folder = backup.backup_dir(BASE_DIR)
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(folder))  # type: ignore[attr-defined]  # noqa: S606
        else:
            messagebox.showinfo("Copias de seguridad", str(folder), parent=self)

    def test_connection(self) -> None:
        self._set_cfg_status("Conectando con MetaTrader 5…", C_BLUE)
        demo_only = bool(self.gvars["require_demo"].get())

        def task(mt5c: Any) -> dict[str, Any]:
            acc = mt5c.mt5.account_info()
            demo = acc.trade_mode == getattr(mt5c.mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
            return {"login": acc.login, "server": acc.server, "balance": acc.balance,
                    "equity": acc.equity, "currency": acc.currency, "demo": demo}

        def done(res: dict[str, Any]) -> None:
            if not res.get("ok"):
                self._set_cfg_status(res.get("error", "Error"), C_RED)
                return
            self.last_account = {"balance": res["balance"], "equity": res["equity"]}
            text = (f"Conexión OK · {res['login']} ({res['server']}) · cuenta {'DEMO' if res['demo'] else 'REAL'} "
                    f"· balance {res['balance']:.2f} {res['currency']} · equity {res['equity']:.2f}")
            if res["demo"]:
                self._set_cfg_status(text, C_GREEN)
            elif demo_only:
                self._set_cfg_status(text + " · Con 'Solo cuenta DEMO' marcado los bots NO arrancarán "
                                            "(Laboratorio y Explorador sí funcionan).", C_ORANGE)
            else:
                self._set_cfg_status(text + " · ¡Los bots en modo REAL operarán con dinero real!", C_ORANGE)

        self.run_mt5(READ_ONLY_DEMO, str(self.gvars["terminal_path"].get()).strip() or None, task, done)

    def test_telegram(self) -> None:
        if self.gdirty and not self.save_global(quiet=True):
            return
        from trading_bot import Notifier

        g = self._gcfg()
        if not g.get("telegram_token") or not g.get("telegram_chat_id"):
            messagebox.showinfo("Telegram", "Escriba el token y el chat id, y guarde.", parent=self)
            return
        Notifier(lambda: g, lambda: "[MT5Bot]").send("Prueba de avisos del Centro de control: OK")
        self._set_cfg_status("Mensaje de prueba enviado a Telegram (si no llega, revise token y chat id).", C_BLUE)

    def install_startup(self) -> None:
        path = startup_shortcut_path()
        if path is None:
            messagebox.showinfo("Iniciar con Windows", "Solo disponible en Windows.", parent=self)
            return
        content = (f'@echo off\r\ncd /d "{BASE_DIR}"\r\n'
                   f'start "" "{pythonw_executable()}" bot_gui.py --autostart\r\n')
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Iniciar con Windows", str(exc), parent=self)
            return
        messagebox.showinfo("Iniciar con Windows",
                            "Listo: al iniciar sesión en Windows se abrirá el Centro de control e iniciará "
                            "los símbolos activos.\nMetaTrader 5 también debe abrirse e iniciar sesión "
                            "(puede añadirlo a Inicio de Windows).", parent=self)

    def remove_startup(self) -> None:
        path = startup_shortcut_path()
        if path is None or not path.exists():
            messagebox.showinfo("Iniciar con Windows", "No hay acceso de inicio instalado.", parent=self)
            return
        path.unlink(missing_ok=True)
        messagebox.showinfo("Iniciar con Windows", "Acceso de inicio eliminado.", parent=self)

    # ================================================================ cierre
    def on_close(self) -> None:
        if self.gdirty:
            answer = messagebox.askyesnocancel("Cambios sin guardar",
                                               "¿Guardar la configuración general antes de salir?", parent=self)
            if answer is None:
                return
            if answer and not self.save_global(quiet=True):
                return
        active = [p for p in self.procs.values() if p.running]
        lab_running = bool(self.lab_proc and self.lab_proc.running)
        if self.scout_proc and self.scout_proc.running:
            self.scout_proc.request_stop()
        scout_running = bool(self.scout_proc and self.scout_proc.running)
        if not active and not lab_running:
            if scout_running:
                self._closing = True
                self.title("MT5 Bot — cerrando…")
                return
            self.destroy()
            return
        if not messagebox.askokcancel(
                "Bots en ejecución",
                f"Hay {len(active)} bot(s) en marcha{' y el laboratorio' if lab_running else ''}. Se detendrán "
                "antes de cerrar.\nLas posiciones abiertas se mantienen en MT5 con su SL/TP.\n\n¿Salir?",
                parent=self):
            return
        self._closing = True
        for p in active:
            p.restart = False
            p.request_stop()
        if lab_running and self.lab_proc:
            self.lab_proc.request_stop()
        self.title("MT5 Bot — cerrando…")


def _enable_dpi_awareness() -> None:
    """Texto nítido en pantallas con escalado en Windows."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def main(on_ready: Callable[[ControlCenter], None] | None = None) -> None:
    """Abre el Centro de control (bloqueante hasta cerrar la ventana)."""
    setup_logging("bot_gui.log")
    _enable_dpi_awareness()
    app = ControlCenter(autostart="--autostart" in sys.argv)
    if on_ready:
        on_ready(app)
    app.mainloop()


if __name__ == "__main__":
    main()
