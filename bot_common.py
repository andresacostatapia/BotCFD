"""
bot_common.py
=============
Utilidades compartidas por todos los módulos del bot:

* Rutas del proyecto (relativas a este archivo, sin hardcoding).
* Configuración por capas: valores por defecto <- ``global_config.json`` (común a
  todos los símbolos) <- ``risk_config*.json`` (solo lo propio de cada símbolo:
  símbolo, timeframe, estrategia, spread máximo, magic, activo y simulación).
* Logging estructurado con archivo rotativo en ``logs/``.

Este módulo NO tiene efectos secundarios al importarse: no crea carpetas,
no abre archivos y no configura logging hasta que se llama a sus funciones.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Rutas (constantes, sin efectos secundarios)
# ---------------------------------------------------------------------------
BASE_DIR: Path = Path(__file__).resolve().parent
CONFIG_PATH: Path = BASE_DIR / "risk_config.json"
LOG_DIR: Path = BASE_DIR / "logs"
EVOLVED_PARAMS_PATH: Path = BASE_DIR / "evolved_params.json"

GLOBAL_CONFIG_NAME: str = "global_config.json"
GLOBAL_CONFIG_PATH: Path = BASE_DIR / GLOBAL_CONFIG_NAME

LOG_FORMAT: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

VALID_TIMEFRAMES: tuple[str, ...] = ("M1", "M5", "M15", "H1", "H4")
VALID_STRATEGIES: tuple[str, ...] = ("cruce_medias", "reversion_media", "ruptura", "retroceso", "compresion")
#: Valor de ``strategy`` que hace que el bot pruebe todas y opere la mejor validada.
AUTO_STRATEGY: str = "auto"
#: Estrategias que admite un perfil (las concretas + automática).
PROFILE_STRATEGIES: tuple[str, ...] = VALID_STRATEGIES + (AUTO_STRATEGY,)
VALID_EXIT_MODES: tuple[str, ...] = ("ninguna", "breakeven", "trailing", "dejar_correr")
VALID_ASSET_CLASSES: tuple[str, ...] = ("auto", "forex", "indice", "materia", "cripto", "accion", "otro")

#: Claves propias de cada símbolo/perfil. Todo lo demás es configuración general.
PROFILE_KEYS: tuple[str, ...] = (
    "symbol", "timeframe", "strategy", "max_spread", "magic", "enabled", "simulation",
    "asset_class", "session_hours", "avoid_open_minutes", "flat_before_close_minutes",
    "long_only", "commission_override", "exit_override", "account", "symbol_map",
)

#: Valores que el modo acciones usa cuando el perfil los deja en automático (-1).
STOCK_DEFAULT_AVOID_OPEN_MINUTES: int = 15
STOCK_DEFAULT_FLAT_BEFORE_CLOSE_MINUTES: int = 15

# ---------------------------------------------------------------------------
# Perfiles (varias instancias del bot, cada una con su risk_config_<nombre>.json)
# ---------------------------------------------------------------------------
MAIN_PROFILE: str = "principal"
PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")


@dataclass(frozen=True)
class ProfilePaths:
    """Archivos asociados a un perfil (todos relativos a la carpeta de su configuración)."""

    name: str
    config: Path
    evolved: Path      # resultado de la última evolución
    history: Path      # historial de evoluciones (una línea JSON por ejecución)
    status: Path       # estado en vivo que escribe el bot para el Centro de control
    stop_flag: Path    # si existe, el bot se detiene de forma ordenada
    log_file: str      # nombre del log rotativo dentro de logs/


def profile_name(config_path: Path) -> str:
    """'risk_config.json' -> 'principal'; 'risk_config_m5.json' -> 'm5'."""
    stem = Path(config_path).stem
    if stem == "risk_config":
        return MAIN_PROFILE
    if stem.startswith("risk_config_"):
        return stem[len("risk_config_"):]
    return stem


def config_path_for(name: str, base_dir: Path | None = None) -> Path:
    """Ruta del archivo de configuración de un perfil."""
    base = base_dir or BASE_DIR
    return base / ("risk_config.json" if name == MAIN_PROFILE else f"risk_config_{name}.json")


def profile_paths(config_path: Path) -> ProfilePaths:
    """Calcula los archivos de un perfil a partir de su archivo de configuración."""
    config_path = Path(config_path)
    name = profile_name(config_path)
    suffix = "" if name == MAIN_PROFILE else f"_{name}"
    logs = config_path.parent / "logs"
    return ProfilePaths(
        name=name,
        config=config_path,
        evolved=config_path.parent / f"evolved_params{suffix}.json",
        history=logs / f"evolution_history_{name}.jsonl",
        status=logs / f"status_{name}.json",
        stop_flag=logs / f"stop_{name}.flag",
        log_file=f"trading_bot{suffix}.log",
    )


def list_profiles(base_dir: Path | None = None) -> list[str]:
    """Perfiles existentes: 'principal' primero y luego risk_config_*.json ordenados."""
    base = base_dir or BASE_DIR
    names = [MAIN_PROFILE] if (base / "risk_config.json").exists() else []
    names += sorted(
        profile_name(p) for p in base.glob("risk_config_*.json")
        if PROFILE_NAME_RE.match(profile_name(p))
    )
    return names


def write_json_atomic(path: Path, data: Any) -> bool:
    """Escribe JSON de forma atómica. Devuelve False si falla (p. ej. archivo bloqueado)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def read_json(path: Path) -> Any | None:
    """Lee un JSON; None si no existe o no se puede leer."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def now_iso() -> str:
    """Fecha/hora local en formato ISO (segundos)."""
    return datetime.now().isoformat(timespec="seconds")

# ---------------------------------------------------------------------------
# Configuración por defecto
# ---------------------------------------------------------------------------
# Las claves de PROFILE_KEYS van en cada risk_config*.json; el resto, en
# global_config.json (Configuración general del Centro de control).
DEFAULT_CONFIG: dict[str, Any] = {
    # --- Editables desde la GUI ---
    "risk_percent": 1.0,              # % del equity arriesgado por operación
    "max_daily_loss_percent": 3.0,    # % de pérdida diaria que detiene el trading
    "max_lot": 1.0,
    "min_lot": 0.01,
    "max_spread": 0.00020,            # spread máximo en unidades de precio
    "magic": 20250101,
    "symbol": "EURUSD",
    "timeframe": "H1",
    "require_demo": True,
    "enabled": True,                  # el perfil participa en "Iniciar activos"
    "simulation": True,               # True = calcula todo pero NO envía órdenes
    # --- Por símbolo: tipo de activo y horario (modo acciones) ---
    "asset_class": "auto",            # auto | forex | indice | materia | cripto | accion | otro
    "session_hours": "",              # horario propio del símbolo (servidor); "" = automático para acciones
    "avoid_open_minutes": -1,         # no entrar en los primeros N min de la sesión (-1 = auto: 15 en acciones)
    "flat_before_close_minutes": -1,  # cerrar N min antes del cierre de la sesión (-1 = auto: 15 en acciones)
    "long_only": False,               # solo compras (se activa solo si el bróker no permite vender)
    "commission_override": None,      # comisión por operación de ESTE símbolo (precio); null = la general
    # --- Avanzadas: evolución / backtest ---
    "history_bars": 2000,             # velas históricas para evolucionar
    "population": 20,
    "generations": 10,
    "evolver_backend": "auto",        # "auto" | "strategy-genome" | "deap"
    "evolver_seed": None,             # int para reproducibilidad, o null
    "commission_per_trade": 0.00007,  # coste fijo estimado por trade (precio)
    "stock_commission_pct": 0.001,    # acciones: comisión estimada ida y vuelta (0.001 = 0,1 % del precio)
    "stock_max_lot": 1000.0,          # acciones: lote máximo (1 lote = 1 acción); sustituye a max_lot
    "min_trades": 20,                 # mínimo de trades in-sample sin penalizar
    "min_trades_oos": 5,              # mínimo de trades out-of-sample
    "fitness_folds": 3,               # tramos del entrenamiento; fitness = peor tramo (1 = desactivado)
    "train_ratio": 0.70,              # walk-forward: 70% train / 30% validación
    "oos_pf_ratio_min": 0.80,         # PF_oos debe ser >= 0.8 * PF_is
    "min_pf_in_sample": 1.0,          # PF in-sample mínimo aceptable
    "pf_cap": 10.0,                   # tope de PF (evita infinito sin pérdidas)
    "validation_windows": 3,          # ventanas walk-forward (1 = un solo corte 70/30)
    "min_pf_oos": 1.0,                # PF mínimo absoluto en validación
    "regime_filter": True,            # filtro ADX evolucionado (tendencia vs rango)
    "stability_check": True,          # rechaza parámetros "frágiles" (los vecinos ±10% pierden)
    "optimize_drawdown": True,        # la evolución penaliza drawdowns grandes (además del Profit Factor)
    "max_dd_losses": 10.0,            # drawdown tolerado sin penalizar, en pérdidas medias (~ veces el riesgo)
    "min_trades_per_week": 2.0,       # preferencia: la evolución favorece >= N operaciones/semana (0 = sin preferencia)
    "trading_hours": "",              # "" = 24 h; "10-19" = solo de 10 a 19 h del servidor
    "exit_management": "ninguna",     # ninguna | breakeven | trailing
    "be_atr_mult": 1.0,               # break-even al avanzar N x ATR (si no se evoluciona)
    "trail_atr_mult": 2.0,            # distancia del trailing en ATR (si no se evoluciona)
    "max_bars_in_trade": 0,           # cierre por tiempo tras N velas (0 = desactivado)
    "exit_on_opposite": False,        # cerrar si la estrategia da la señal contraria
    "exit_if_losing_bars": 0,         # cerrar si tras N velas va perdiendo (0 = desactivado)
    "run_trigger": 0.8,               # dejar correr: fracción del TP alcanzada para ampliarlo (si no se evoluciona)
    "run_extend_atr": 1.0,            # dejar correr: ampliación del TP en ATR (si no se evoluciona)
    "exit_override": "",              # (por símbolo) gestión de la salida propia; "" = la general
    "account": "",                    # (por símbolo) cuenta 'login@servidor' a la que está adaptado
    "symbol_map": {},                 # (por símbolo) {cuenta: {symbol, max_spread, enabled}} de cada cuenta
    # --- Avanzadas: ejecución ---
    "atr_period": 14,
    "sl_atr_mult": 1.5,
    "tp_atr_mult": 2.0,
    "evolve_sl_tp": True,             # evolucionar también los multiplicadores SL/TP
    "strategy": "cruce_medias",       # cruce_medias | reversion_media | ruptura | retroceso | compresion | auto
    "loop_seconds": 60,               # revisión completa (señales, filtros, gestión) cada N s
    "status_refresh_seconds": 5,      # precio, posiciones y resultado en el Centro de control cada N s (0 = con la revisión)
    "heartbeat_seconds": 60,          # mensaje "En espera" cada N segundos (0 = desactivado)
    "deviation": 20,                  # desviación máxima en puntos
    "close_positions_on_error": False,
    "max_open_positions_total": 3,    # máx. posiciones abiertas entre TODOS los perfiles (0 = sin límite)
    "daily_loss_scope": "bots",       # "bots" = solo operaciones de los bots | "cuenta" = equity de toda la cuenta
    "terminal_path": "",              # ruta a terminal64.exe (opcional)
    # --- Seguimiento y avisos ---
    "auto_disable_min_trades": 10,    # operaciones reales mínimas para evaluar rendimiento
    "auto_disable_pf": 0.7,           # pausa el símbolo si su PF real < este valor (0 = nunca)
    "reevolve_hours": 168,            # re-evolucionar cada N horas sin posición abierta (0 = nunca)
    "retry_evolve_hours": 6,          # si la validación descarta, reintentar cada N horas (0 = el bot se detiene)
    "reuse_evolution": True,          # al arrancar, reutilizar parámetros aceptados recientes (misma configuración)
    "health_check_hours": 24,         # revisar cada N horas los parámetros con las velas nuevas (0 = nunca)
    # --- Riesgo adaptativo ---
    "adaptive_risk": True,            # reducir el riesgo tras una racha de pérdidas del símbolo
    "adaptive_risk_after": 2,         # pérdidas SEGUIDAS a partir de las que se reduce
    "adaptive_risk_factor": 0.5,      # multiplicador por cada pérdida a partir de ahí (0.5 = la mitad)
    "adaptive_risk_min": 0.25,        # nunca por debajo de esta fracción del riesgo normal
    # --- Copias de seguridad ---
    "auto_backup": True,              # copia diaria automática al abrir el Centro de control
    "backups_keep": 10,               # copias automáticas que se conservan
    # --- Noticias y correlación ---
    "news_filter": True,              # no abrir operaciones alrededor de noticias de las divisas del símbolo
    "news_impact": "alto",            # "alto" = solo alto impacto | "medio" = alto y medio
    "news_minutes_before": 30,        # minutos antes de la noticia sin abrir operaciones
    "news_minutes_after": 30,         # minutos después de la noticia sin abrir operaciones
    "news_close_positions": False,    # cerrar las posiciones del bot antes de la noticia
    "news_protect": False,            # antes de la noticia: SL a break-even si va ganando
    "news_protect_losing": "mantener",  # …y si va perdiendo: "mantener" | "cerrar"
    "news_url": "https://nfs.faireconomy.media/ff_calendar_thisweek.json",  # calendario (JSON semanal)
    "news_refresh_hours": 6,          # cada cuánto se descarga el calendario (compartido por todos los bots)
    "correlation_filter": True,       # evita posiciones muy correlacionadas en la misma dirección
    "correlation_threshold": 0.8,     # |correlación| de rendimientos H1 a partir de la cual se consideran ligados
    "max_correlated_positions": 1,    # posiciones a la vez dentro de un grupo correlacionado (misma dirección)
    "telegram_token": "",             # opcional: avisos por Telegram
    "telegram_chat_id": "",
    "autostart_bots": False,
    "theme": "claro",                 # apariencia del Centro de control: claro | oscuro          # el Centro de control inicia los perfiles activos al abrirse
    "lab_workers": 0,                 # procesos del laboratorio (0 = automático)
    # --- Explorador (scout.py): propone símbolos nuevos ---
    "scout_enabled": False,           # explorar automáticamente mientras el Centro de control está abierto
    "scout_interval_minutes": 60,     # cada cuánto explora
    "scout_categories": [],           # categorías del bróker a revisar (p. ej. ["Forex", "Indices"])
    "scout_timeframes": ["M15", "H1"],
    "scout_strategies": ["cruce_medias", "reversion_media", "ruptura", "retroceso", "compresion"],
    "scout_max_symbols": 20,          # máx. símbolos por exploración (los de menor spread/ATR)
    "scout_max_spread_atr": 0.15,     # descarta símbolos cuyo spread supera esta fracción del ATR(H1)
    "scout_min_pf_oos": 1.2,          # PF de validación mínimo (más exigente que el bot)
    "scout_min_trades_oos": 15,       # operaciones de validación mínimas
    "scout_min_trades_week": 2.0,     # frecuencia mínima (op./semana en validación) para proponer (0 = sin mínimo)
    "scout_confirmations": 2,         # exploraciones seguidas aceptada antes de proponer
}


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
def parse_hours(spec: str) -> tuple[int, int] | None:
    """'10-19' -> (10, 19); '' -> None. Admite rangos que cruzan medianoche ('22-6')."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*", spec or "")
    if not m:
        return None
    start, end = int(m.group(1)), int(m.group(2))
    if not (0 <= start <= 23 and 0 <= end <= 24) or start == end:
        return None
    return start, end


def hour_allowed(hour: int, spec: str) -> bool:
    """True si la hora (0-23) está dentro del horario ``spec`` (vacío = siempre)."""
    rng = parse_hours(spec) if spec and spec.strip() else None
    if rng is None:
        return True
    start, end = rng
    return start <= hour < end if start < end else (hour >= start or hour < end)


def session_clock(hour: int, minute: int, spec: str) -> tuple[bool, int, int]:
    """
    Posición dentro de una sesión 'HH-HH' (hora del servidor).

    :returns: (dentro de la sesión, minutos desde la apertura, minutos hasta el cierre).
              Fuera de la sesión o con ``spec`` vacío devuelve minutos = -1 cuando no aplica.
    """
    rng = parse_hours(spec) if spec and spec.strip() else None
    if rng is None:
        return True, -1, -1
    start, end = rng
    now = hour * 60 + minute
    length = ((end - start) % 24 or 24) * 60
    since = (now - start * 60) % (24 * 60)
    if since >= length:
        return False, -1, -1
    return True, since, length - since


def global_config_path(profile_path: Path | None = None) -> Path:
    """global_config.json de la carpeta del perfil."""
    return (Path(profile_path).parent if profile_path else BASE_DIR) / GLOBAL_CONFIG_NAME


def _read_dict(path: Path) -> dict[str, Any]:
    """Lee un JSON que debe ser un objeto; ValueError si es inválido."""
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido en {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} debe contener un objeto JSON")
    return data


def load_global_config(base_dir: Path | None = None) -> dict[str, Any]:
    """Valores por defecto + global_config.json (sin las claves propias de cada símbolo)."""
    path = (base_dir or BASE_DIR) / GLOBAL_CONFIG_NAME
    data = {**DEFAULT_CONFIG, **(_read_dict(path) if path.exists() else {})}
    return data


def save_global_config(config: dict[str, Any], base_dir: Path | None = None) -> Path:
    """Valida y guarda la configuración general (se ignoran las claves de PROFILE_KEYS)."""
    path = (base_dir or BASE_DIR) / GLOBAL_CONFIG_NAME
    shared = {k: v for k, v in {**DEFAULT_CONFIG, **config}.items() if k not in PROFILE_KEYS}
    errors = validate_config({**DEFAULT_CONFIG, **shared})
    if errors:
        raise ValueError("Configuración inválida:\n  - " + "\n  - ".join(errors))
    if not write_json_atomic(path, shared):
        raise OSError(f"No se pudo escribir {path}")
    return path


def save_profile(data: dict[str, Any], path: Path) -> Path:
    """Guarda SOLO las claves propias del símbolo (PROFILE_KEYS) en su risk_config*.json."""
    path = Path(path)
    own = {k: data[k] for k in PROFILE_KEYS if k in data}
    # Se conservan las claves del perfil que ``data`` no trae (p. ej. las equivalencias por cuenta
    # al guardar desde 'Editar…').
    try:
        existing = _read_dict(path) if path.exists() else {}
    except ValueError:  # archivo dañado: se reescribe con lo que se guarda ahora
        existing = {}
    kept = {k: existing[k] for k in PROFILE_KEYS if k in existing and k not in own}
    merged = {**load_global_config(path.parent), **kept, **own}
    errors = validate_config(merged)
    if errors:
        raise ValueError("Configuración inválida:\n  - " + "\n  - ".join(errors))
    if not write_json_atomic(path, {k: merged[k] for k in PROFILE_KEYS}):
        raise OSError(f"No se pudo escribir {path}")
    return path


def migrate_to_global(base_dir: Path | None = None) -> bool:
    """
    Pasa de perfiles "completos" al esquema general + por símbolo (una sola vez).

    Si no existe global_config.json y hay perfiles: la configuración general se toma
    del perfil principal (o del primero) y cada perfil se reescribe solo con sus
    claves propias. Antes se copia todo a logs/backup_config_<fecha>/.
    :returns: True si se migró algo.
    """
    base = base_dir or BASE_DIR
    gpath = base / GLOBAL_CONFIG_NAME
    if gpath.exists():
        return False
    names = list_profiles(base)
    if not names:
        return False
    backup = base / "logs" / f"backup_config_{datetime.now():%Y%m%d_%H%M%S}"
    backup.mkdir(parents=True, exist_ok=True)
    raw: dict[str, dict[str, Any]] = {}
    for name in names:
        path = config_path_for(name, base)
        try:
            raw[name] = _read_dict(path)
        except (OSError, ValueError):
            raw[name] = {}
        (backup / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    template = raw.get(MAIN_PROFILE) or raw[names[0]]
    shared = {k: v for k, v in {**DEFAULT_CONFIG, **template}.items() if k not in PROFILE_KEYS}
    if validate_config({**DEFAULT_CONFIG, **shared}):
        shared = {k: v for k, v in DEFAULT_CONFIG.items() if k not in PROFILE_KEYS}
    write_json_atomic(gpath, shared)
    for name, data in raw.items():
        own = {k: data[k] for k in PROFILE_KEYS if k in data}
        merged = {**DEFAULT_CONFIG, **shared, **own}
        if validate_config(merged):
            merged = {**DEFAULT_CONFIG, **shared, **{k: v for k, v in own.items() if k in ("symbol", "magic")}}
        write_json_atomic(config_path_for(name, base), {k: merged[k] for k in PROFILE_KEYS})
    return True


def validate_config(config: dict[str, Any]) -> list[str]:
    """Valida la configuración y devuelve una lista de errores (vacía si es válida)."""
    errors: list[str] = []

    def _num(key: str) -> float | None:
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"'{key}' debe ser numérico (valor actual: {value!r})")
            return None
        return float(value)

    risk = _num("risk_percent")
    if risk is not None and not 0 < risk <= 10:
        errors.append("'risk_percent' debe estar entre 0 y 10 (%)")

    daily = _num("max_daily_loss_percent")
    if daily is not None and not 0 < daily <= 50:
        errors.append("'max_daily_loss_percent' debe estar entre 0 y 50 (%)")

    min_lot = _num("min_lot")
    max_lot = _num("max_lot")
    if min_lot is not None and min_lot <= 0:
        errors.append("'min_lot' debe ser > 0")
    if max_lot is not None and max_lot <= 0:
        errors.append("'max_lot' debe ser > 0")
    if min_lot is not None and max_lot is not None and min_lot > max_lot:
        errors.append("'min_lot' no puede ser mayor que 'max_lot'")

    spread = _num("max_spread")
    if spread is not None and spread <= 0:
        errors.append("'max_spread' debe ser > 0")

    magic = config.get("magic")
    if isinstance(magic, bool) or not isinstance(magic, int) or magic <= 0:
        errors.append("'magic' debe ser un entero positivo")

    symbol = config.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        errors.append("'symbol' no puede estar vacío")

    if config.get("timeframe") not in VALID_TIMEFRAMES:
        errors.append(f"'timeframe' debe ser uno de {VALID_TIMEFRAMES}")

    if config.get("strategy") not in PROFILE_STRATEGIES:
        errors.append(f"'strategy' debe ser una de {PROFILE_STRATEGIES}")

    if not isinstance(config.get("evolve_sl_tp"), bool):
        errors.append("'evolve_sl_tp' debe ser true/false")

    if not isinstance(config.get("require_demo"), bool):
        errors.append("'require_demo' debe ser true/false")

    ratio = _num("train_ratio")
    if ratio is not None and not 0.5 <= ratio <= 0.9:
        errors.append("'train_ratio' debe estar entre 0.5 y 0.9")

    for key in ("history_bars", "population", "generations", "min_trades",
                "atr_period", "loop_seconds", "deviation"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            errors.append(f"'{key}' debe ser un entero positivo")

    folds = config.get("fitness_folds")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 1 <= folds <= 10:
        errors.append("'fitness_folds' debe ser un entero entre 1 y 10")

    if config.get("daily_loss_scope") not in ("cuenta", "bots"):
        errors.append("'daily_loss_scope' debe ser 'cuenta' o 'bots'")

    mot = config.get("max_open_positions_total")
    if isinstance(mot, bool) or not isinstance(mot, int) or mot < 0:
        errors.append("'max_open_positions_total' debe ser un entero >= 0 (0 = sin límite)")

    for key in ("enabled", "simulation", "regime_filter", "stability_check", "autostart_bots",
                "reuse_evolution", "news_filter", "news_close_positions", "correlation_filter",
                "optimize_drawdown", "adaptive_risk", "auto_backup"):
        if not isinstance(config.get(key), bool):
            errors.append(f"'{key}' debe ser true/false")

    vw = config.get("validation_windows")
    if isinstance(vw, bool) or not isinstance(vw, int) or not 1 <= vw <= 8:
        errors.append("'validation_windows' debe ser un entero entre 1 y 8")

    if config.get("exit_management") not in VALID_EXIT_MODES:
        errors.append(f"'exit_management' debe ser uno de {VALID_EXIT_MODES}")
    if config.get("exit_override", "") not in ("",) + VALID_EXIT_MODES:
        errors.append(f"'exit_override' debe estar vacío o ser uno de {VALID_EXIT_MODES}")
    if not isinstance(config.get("account", ""), str):
        errors.append("'account' debe ser texto ('login@servidor' o vacío)")
    smap = config.get("symbol_map", {})
    if not isinstance(smap, dict) or not all(
            isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("symbol", ""), str)
            for k, v in smap.items()):
        errors.append("'symbol_map' debe ser {cuenta: {symbol, max_spread, enabled}}")
    if not isinstance(config.get("exit_on_opposite", False), bool):
        errors.append("'exit_on_opposite' debe ser true/false")
    elb = config.get("exit_if_losing_bars", 0)
    if isinstance(elb, bool) or not isinstance(elb, int) or not 0 <= elb <= 1000:
        errors.append("'exit_if_losing_bars' debe ser un entero entre 0 y 1000")
    rt = config.get("run_trigger", 0.8)
    if isinstance(rt, bool) or not isinstance(rt, (int, float)) or not 0.3 <= float(rt) <= 1.0:
        errors.append("'run_trigger' debe estar entre 0.3 y 1.0")
    rx = config.get("run_extend_atr", 1.0)
    if isinstance(rx, bool) or not isinstance(rx, (int, float)) or not 0.1 <= float(rx) <= 10:
        errors.append("'run_extend_atr' debe estar entre 0.1 y 10")
    if not isinstance(config.get("news_protect", False), bool):
        errors.append("'news_protect' debe ser true/false")
    if config.get("news_protect_losing", "mantener") not in ("mantener", "cerrar"):
        errors.append("'news_protect_losing' debe ser 'mantener' o 'cerrar'")

    hours = config.get("trading_hours")
    if not isinstance(hours, str) or (hours.strip() and parse_hours(hours) is None):
        errors.append("'trading_hours' debe estar vacío (24 h) o tener la forma 'HH-HH', p. ej. '10-19'")

    for key in ("max_bars_in_trade", "auto_disable_min_trades", "reevolve_hours", "lab_workers",
                "retry_evolve_hours", "health_check_hours"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            errors.append(f"'{key}' debe ser un entero >= 0")

    for key in ("min_pf_oos", "auto_disable_pf"):
        value = _num(key)
        if value is not None and value < 0:
            errors.append(f"'{key}' debe ser >= 0")

    for key in ("be_atr_mult", "trail_atr_mult"):
        value = _num(key)
        if value is not None and value <= 0:
            errors.append(f"'{key}' debe ser > 0")

    if config.get("asset_class") not in VALID_ASSET_CLASSES:
        errors.append(f"'asset_class' debe ser uno de {VALID_ASSET_CLASSES}")
    sh = config.get("session_hours")
    if not isinstance(sh, str) or (sh.strip() and parse_hours(sh) is None):
        errors.append("'session_hours' debe estar vacío o tener la forma 'HH-HH'")
    for key in ("avoid_open_minutes", "flat_before_close_minutes"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < -1:
            errors.append(f"'{key}' debe ser un entero >= -1 (-1 = automático)")
    if not isinstance(config.get("long_only"), bool):
        errors.append("'long_only' debe ser true/false")
    co = config.get("commission_override")
    if co is not None and (isinstance(co, bool) or not isinstance(co, (int, float)) or co < 0):
        errors.append("'commission_override' debe ser null o un número >= 0")
    sml = _num("stock_max_lot")
    if sml is not None and sml <= 0:
        errors.append("'stock_max_lot' debe ser > 0")
    scp = _num("stock_commission_pct")
    if scp is not None and not 0 <= scp < 0.05:
        errors.append("'stock_commission_pct' debe estar entre 0 y 0.05")

    if not isinstance(config.get("scout_enabled"), bool):
        errors.append("'scout_enabled' debe ser true/false")
    cats = config.get("scout_categories")
    if not isinstance(cats, list) or not all(isinstance(c, str) for c in cats):
        errors.append("'scout_categories' debe ser una lista de textos")
    tfs = config.get("scout_timeframes")
    if not isinstance(tfs, list) or not tfs or any(t not in VALID_TIMEFRAMES for t in tfs):
        errors.append(f"'scout_timeframes' debe ser una lista no vacía de {VALID_TIMEFRAMES}")
    strats = config.get("scout_strategies")
    if not isinstance(strats, list) or not strats or any(s not in VALID_STRATEGIES for s in strats):
        errors.append(f"'scout_strategies' debe ser una lista no vacía de {VALID_STRATEGIES}")
    for key in ("scout_interval_minutes", "scout_max_symbols", "scout_min_trades_oos", "scout_confirmations"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            errors.append(f"'{key}' debe ser un entero >= 1")
    for key in ("scout_min_pf_oos", "scout_max_spread_atr"):
        value = _num(key)
        if value is not None and value <= 0:
            errors.append(f"'{key}' debe ser > 0")
    mdd = config.get("max_dd_losses")
    if isinstance(mdd, bool) or not isinstance(mdd, (int, float)) or not 0 <= float(mdd) <= 100:
        errors.append("'max_dd_losses' debe estar entre 0 y 100")
    after = config.get("adaptive_risk_after")
    if isinstance(after, bool) or not isinstance(after, int) or not 1 <= after <= 20:
        errors.append("'adaptive_risk_after' debe ser un entero entre 1 y 20")
    for key in ("adaptive_risk_factor", "adaptive_risk_min"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.05 <= float(value) <= 1.0:
            errors.append(f"'{key}' debe estar entre 0.05 y 1.0")
    keep = config.get("backups_keep")
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 100:
        errors.append("'backups_keep' debe ser un entero entre 1 y 100")
    srs = config.get("status_refresh_seconds")
    if isinstance(srs, bool) or not isinstance(srs, int) or not 0 <= srs <= 300:
        errors.append("'status_refresh_seconds' debe ser un entero entre 0 y 300")
    if config.get("theme") not in ("claro", "oscuro"):
        errors.append("'theme' debe ser 'claro' u 'oscuro'")
    if config.get("news_impact") not in ("alto", "medio"):
        errors.append("'news_impact' debe ser 'alto' o 'medio'")
    for key in ("news_minutes_before", "news_minutes_after", "news_refresh_hours"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1440:
            errors.append(f"'{key}' debe ser un entero entre 0 y 1440")
    if not isinstance(config.get("news_url"), str) or not str(config.get("news_url")).startswith("http"):
        errors.append("'news_url' debe ser una URL http(s)")
    corr = config.get("correlation_threshold")
    if isinstance(corr, bool) or not isinstance(corr, (int, float)) or not 0.3 <= float(corr) <= 1.0:
        errors.append("'correlation_threshold' debe estar entre 0.3 y 1.0")
    mcp = config.get("max_correlated_positions")
    if isinstance(mcp, bool) or not isinstance(mcp, int) or mcp < 1:
        errors.append("'max_correlated_positions' debe ser un entero >= 1")
    for key in ("scout_min_trades_week", "min_trades_per_week"):
        value = _num(key)
        if value is not None and value < 0:
            errors.append(f"'{key}' debe ser >= 0")

    for key in ("telegram_token", "telegram_chat_id"):
        if not isinstance(config.get(key), str):
            errors.append(f"'{key}' debe ser texto")

    hb = config.get("heartbeat_seconds")
    if isinstance(hb, bool) or not isinstance(hb, int) or hb < 0:
        errors.append("'heartbeat_seconds' debe ser un entero >= 0 (0 = desactivado)")

    for key in ("sl_atr_mult", "tp_atr_mult", "oos_pf_ratio_min", "pf_cap"):
        value = _num(key)
        if value is not None and value <= 0:
            errors.append(f"'{key}' debe ser > 0")

    return errors


def load_config(path: Path | None = None, *, must_exist: bool = True) -> dict[str, Any]:
    """
    Carga la configuración de un perfil por capas:
    valores por defecto <- global_config.json <- risk_config*.json del perfil.

    :param path: ruta del archivo del perfil (por defecto ``CONFIG_PATH``).
    :param must_exist: si es True y el archivo no existe, lanza FileNotFoundError;
                       si es False devuelve la configuración general.
    :raises ValueError: si algún JSON es inválido o la configuración no valida.
    """
    path = Path(path or CONFIG_PATH)
    base = load_global_config(path.parent)
    if not path.exists():
        if must_exist:
            raise FileNotFoundError(
                f"No existe el archivo de configuración: {path}. "
                "Ejecute primero el Centro de control (o config_panel.py) y guarde la configuración."
            )
        return base

    config = {**base, **_read_dict(path)}
    errors = validate_config(config)
    if errors:
        raise ValueError("Configuración inválida:\n  - " + "\n  - ".join(errors))
    return apply_profile_overrides(config)


def apply_profile_overrides(config: dict[str, Any]) -> dict[str, Any]:
    """Aplica los ajustes propios del símbolo que sustituyen a los generales (salida)."""
    override = str(config.get("exit_override") or "")
    if override in VALID_EXIT_MODES:
        config = {**config, "exit_management": override}
    return config


def save_config(config: dict[str, Any], path: Path | None = None) -> Path:
    """
    Valida y guarda la configuración de forma atómica (archivo temporal + replace).

    :returns: la ruta escrita.
    :raises ValueError: si la configuración no es válida.
    """
    path = Path(path or CONFIG_PATH)
    merged = {**load_global_config(path.parent), **config}
    errors = validate_config(merged)
    if errors:
        raise ValueError("Configuración inválida:\n  - " + "\n  - ".join(errors))

    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=4, ensure_ascii=False)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def setup_logging(
    log_file: str = "bot.log",
    level: int = logging.INFO,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
) -> logging.Logger:
    """
    Configura el logger raíz con consola (stdout) + archivo rotativo en logs/.

    Es idempotente: llamarla varias veces no duplica handlers.
    Se usa stdout (no stderr) para que PowerShell no trate los logs como errores.

    :returns: el logger raíz configurado.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)

    if getattr(root, "_mt5bot_configured", False):
        return root

    formatter = logging.Formatter(LOG_FORMAT)

    if sys.stdout is not None:  # con pythonw.exe no hay consola
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(formatter)
        root.addHandler(console)

    file_handler = RotatingFileHandler(
        LOG_DIR / log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    root._mt5bot_configured = True  # type: ignore[attr-defined]
    return root
