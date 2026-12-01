"""
Cuentas de MetaTrader 5 y equivalencias de símbolos entre brókers (mapeo de símbolos).

Un solo conjunto de bots puede usarse en varias cuentas: cada perfil guarda el
símbolo con el que opera en la cuenta a la que está adaptado (``symbol``,
``account``) y recuerda en ``symbol_map`` qué símbolo, spread máximo y estado
tenía en cada cuenta registrada. Al cambiar de cuenta:

* si la cuenta ya se conoce, se recupera lo guardado para ella;
* si no, se busca el símbolo equivalente en el bróker conectado: mismo nombre,
  el mismo con un sufijo (``EURUSD.a``, ``XAUUSDm``, ``US500.cash``) o un alias
  conocido del mismo activo (``US500`` = ``SPX500``, ``GER40`` = ``DE40``,
  ``XAUUSD`` = ``GOLD``…). Solo se adopta sola si hay UN candidato claro.

Las cuentas registradas se guardan en ``accounts.json`` (junto a los perfiles).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bot_common import BASE_DIR, load_global_config, now_iso, read_json, validate_config, write_json_atomic

ACCOUNTS_FILE = "accounts.json"

#: Claves del perfil que cambian al adaptarlo a otra cuenta.
ACCOUNT_PROFILE_KEYS: tuple[str, ...] = ("symbol", "max_spread", "enabled", "account", "symbol_map")

#: Nombres habituales de un mismo activo en distintos brókers (sin signos, en mayúsculas).
ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("US500", "SPX500", "SP500", "USA500", "SPX", "USSPX500", "SPXUSD", "SANDP500", "S500"),
    ("US30", "DJ30", "DJI30", "WS30", "USA30", "DOW30", "DJIUSD", "DOWJONES30", "DJI"),
    ("US100", "NAS100", "USTEC", "NDX100", "NSDQ100", "NQ100", "USA100", "NASDAQ100", "NDX", "USTECH100"),
    ("US2000", "RUSSELL2000", "USSC2000", "RTY", "US2K"),
    ("GER40", "DE40", "GER30", "DE30", "DAX40", "DAX30", "GERMANY40", "DEU40", "DAX"),
    ("UK100", "FTSE100", "GB100", "FTSE", "UKX100"),
    ("FRA40", "FR40", "CAC40", "FRANCE40", "F40", "CAC"),
    ("EUSTX50", "EU50", "STOXX50", "ESTX50", "EUROSTOXX50", "EUSTOXX50", "STOXX50E", "SX5E"),
    ("ESP35", "ES35", "SPA35", "IBEX35", "SPAIN35", "IBEX"),
    ("ITA40", "IT40", "FTSEMIB", "ITALY40"),
    ("JPN225", "JP225", "NIKKEI225", "NI225", "JAP225", "J225", "NIKKEI", "JPN225USD"),
    ("AUS200", "AU200", "ASX200", "AUSTRALIA200", "ASX"),
    ("HK50", "HSI", "HK33", "HSI50", "HONGKONG50", "HKG33"),
    ("CHINA50", "CN50", "CHINAA50", "A50"),
    ("SWI20", "CH20", "SMI20", "SMI", "SWISS20"),
    ("NETH25", "NL25", "AEX25", "AEX"),
    ("USDX", "DXY", "USDINDEX", "DOLLARINDEX", "DX"),
    ("VIX", "VOLX", "USVIX"),
    ("XAUUSD", "GOLD", "XAU", "GOLDUSD"),
    ("XAGUSD", "SILVER", "XAG", "SILVERUSD"),
    ("XPTUSD", "PLATINUM", "XPT"),
    ("XPDUSD", "PALLADIUM", "XPD"),
    ("XAUEUR", "GOLDEUR"),
    ("USOIL", "WTI", "XTIUSD", "OILUSD", "USOUSD", "CRUDEOIL", "SPOTCRUDE", "WTIUSD", "USCRUDE", "CL", "OIL",
     "WTICRUDE", "CRUDE"),
    ("UKOIL", "BRENT", "XBRUSD", "BRENTOIL", "UKOUSD", "SPOTBRENT", "BRNUSD", "BRENTUSD", "BRENTCRUDE"),
    ("NATGAS", "XNGUSD", "NGAS", "NATURALGAS", "NGUSD", "NG", "GAS"),
    ("COPPER", "XCUUSD", "HGCOPPER", "COPPERUSD", "HG"),
    ("BTCUSD", "BITCOIN", "XBTUSD", "BTCUSDX"),
    ("ETHUSD", "ETHEREUM", "ETHUSDX"),
    ("LTCUSD", "LITECOIN"),
    ("XRPUSD", "RIPPLE"),
)

#: Sufijos de varias letras que los brókers añaden a un símbolo (se ignoran al comparar).
LONG_SUFFIXES: tuple[str, ...] = ("CASH", "SPOT", "ECN", "PRO", "RAW", "STD", "MICRO", "MINI", "PLUS", "SB",
                                  "ZERO", "VIP", "CFD", "FX")
MAX_SUFFIX = 4

_ALIAS_INDEX: dict[str, int] = {alias: i for i, group in enumerate(ALIAS_GROUPS) for alias in group}


def normalize(name: str) -> str:
    """Nombre sin signos ni espacios y en mayúsculas: 'US500.cash' -> 'US500CASH'."""
    return re.sub(r"[^A-Z0-9]", "", str(name).upper())


def _bases(wanted: str) -> list[str]:
    """Formas base del símbolo buscado (sin un sufijo de bróker reconocible)."""
    norm = normalize(wanted)
    out = [norm] if norm else []
    for suffix in LONG_SUFFIXES:
        if norm.endswith(suffix) and len(norm) > len(suffix) + 1:
            out.append(norm[: -len(suffix)])
    # Un sufijo de una letra solo se quita si lo que queda es un par de divisas o un alias conocido.
    if len(norm) >= 4 and norm[-1].isalpha():
        stem = norm[:-1]
        if stem in _ALIAS_INDEX or (len(stem) == 6 and stem.isalpha()):
            out.append(stem)
    return list(dict.fromkeys(out))


def _suffix_ok(rest: str) -> bool:
    return bool(rest) and len(rest) <= MAX_SUFFIX and rest.isalpha()


@dataclass
class Resolution:
    """Resultado de buscar un símbolo en el bróker conectado."""

    status: str                      # exacto | equivalente | ambiguo | no_existe
    symbol: str | None = None        # el elegido (exacto o equivalente único)
    candidates: list[str] = field(default_factory=list)
    how: str = ""                    # explicación breve para la interfaz

    @property
    def ok(self) -> bool:
        return self.symbol is not None


def resolve_symbol(wanted: str, available: list[str]) -> Resolution:
    """
    Busca ``wanted`` entre los nombres ``available`` del bróker conectado.

    Orden de preferencia: nombre exacto; mismo nombre con otras mayúsculas o signos;
    el mismo con un sufijo del bróker; un alias conocido del mismo activo; un alias
    con sufijo. Solo se elige solo si el mejor nivel tiene UN candidato.
    """
    names = list(dict.fromkeys(str(n) for n in available if n))
    if wanted in names:
        return Resolution("exacto", wanted, [wanted], "mismo nombre")
    bases = _bases(wanted)
    groups = [ALIAS_GROUPS[_ALIAS_INDEX[b]] for b in bases if b in _ALIAS_INDEX]
    aliases = [a for g in groups for a in g if a not in bases]
    tiers: list[tuple[str, list[str]]] = [
        ("mismo nombre con otro formato", [n for n in names if normalize(n) in bases]),
        ("mismo nombre con sufijo del bróker",
         [n for n in names if any(normalize(n).startswith(b) and _suffix_ok(normalize(n)[len(b):]) for b in bases)]),
        ("nombre equivalente del mismo activo", [n for n in names if normalize(n) in aliases]),
        ("nombre equivalente con sufijo del bróker",   # alias cortos (CL, NG, DAX…) solo sin sufijo
         [n for n in names if any(len(a) >= 4 and normalize(n).startswith(a) and _suffix_ok(normalize(n)[len(a):])
                                  for a in aliases)]),
    ]
    for how, found in tiers:
        found = sorted(dict.fromkeys(found), key=lambda n: (len(n), n))
        if len(found) == 1:
            return Resolution("equivalente", found[0], found, how)
        if found:
            return Resolution("ambiguo", None, found, f"varios candidatos ({how})")
    return Resolution("no_existe", None, [], "no hay ningún símbolo equivalente")


# --------------------------------------------------------------------------- cuentas
def account_key(login: Any, server: Any) -> str:
    """Identificador estable de una cuenta: 'login@servidor'."""
    return f"{login}@{server}"


def identity_from_info(info: Any, demo_mode: int = 0) -> dict[str, Any]:
    """Datos de la cuenta a partir de ``mt5.account_info()``."""
    login = int(getattr(info, "login", 0) or 0)
    server = str(getattr(info, "server", "") or "")
    return {"key": account_key(login, server), "login": login, "server": server,
            "company": str(getattr(info, "company", "") or "") or server.split("-")[0],
            "currency": str(getattr(info, "currency", "") or ""),
            "demo": getattr(info, "trade_mode", None) == demo_mode}


def accounts_path(base_dir: Path | None = None) -> Path:
    return Path(base_dir or BASE_DIR) / ACCOUNTS_FILE


def load_accounts(base_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Cuentas registradas: {clave: {name, login, server, company, currency, demo, first_seen, last_seen}}."""
    data = read_json(accounts_path(base_dir)) or {}
    accounts = data.get("accounts") if isinstance(data, dict) else None
    return dict(accounts) if isinstance(accounts, dict) else {}


def _save_accounts(accounts: dict[str, dict[str, Any]], base_dir: Path | None = None) -> None:
    write_json_atomic(accounts_path(base_dir), {"accounts": accounts})


def default_name(identity: dict[str, Any]) -> str:
    kind = "demo" if identity.get("demo") else "real"
    company = str(identity.get("company") or identity.get("server") or "Cuenta").split(" ")[0]
    return f"{company} {kind} {identity.get('login')}"


def register_account(identity: dict[str, Any], base_dir: Path | None = None,
                     name: str | None = None) -> dict[str, Any]:
    """Añade la cuenta (o actualiza su fecha de uso y, si se da, su nombre) y la devuelve."""
    accounts = load_accounts(base_dir)
    key = identity["key"]
    rec = dict(accounts.get(key) or {"first_seen": now_iso()})
    rec.update({k: identity.get(k) for k in ("login", "server", "company", "currency", "demo")})
    rec["name"] = (name or "").strip() or rec.get("name") or default_name(identity)
    rec["last_seen"] = now_iso()
    accounts[key] = rec
    _save_accounts(accounts, base_dir)
    return rec


def rename_account(key: str, name: str, base_dir: Path | None = None) -> bool:
    accounts = load_accounts(base_dir)
    if key not in accounts or not name.strip():
        return False
    accounts[key]["name"] = name.strip()
    _save_accounts(accounts, base_dir)
    return True


def remove_account(key: str, base_dir: Path | None = None) -> bool:
    """Quita la cuenta de la lista (las equivalencias guardadas en los perfiles se conservan)."""
    accounts = load_accounts(base_dir)
    if accounts.pop(key, None) is None:
        return False
    _save_accounts(accounts, base_dir)
    return True


def account_name(key: str, base_dir: Path | None = None) -> str:
    rec = load_accounts(base_dir).get(key) or {}
    return str(rec.get("name") or key)


# --------------------------------------------------------------------------- perfiles
def _entry(cfg: dict[str, Any]) -> dict[str, Any]:
    return {"symbol": cfg["symbol"], "max_spread": cfg["max_spread"], "enabled": bool(cfg.get("enabled", True))}


def plan_profile(cfg: dict[str, Any], identity: dict[str, Any], available: list[str]) -> dict[str, Any]:
    """
    Qué símbolo usaría el perfil en la cuenta ``identity`` (sin cambiar nada).

    :returns: dict con source ('actual' | 'guardado' | 'auto'), status, target (o None),
              candidates, how, max_spread y enabled propuestos.
    """
    key = identity["key"]
    current = str(cfg.get("account") or "")
    stored = (cfg.get("symbol_map") or {}).get(key) if current != key else None
    if current == key and not str(((cfg.get("symbol_map") or {}).get(key) or {}).get("symbol", "x")):
        return {"source": "actual", "status": "no_existe", "target": None, "candidates": [],
                "how": "marcado como no disponible en esta cuenta", "max_spread": cfg["max_spread"],
                "enabled": False}
    if current == key and cfg["symbol"] in available:
        return {"source": "actual", "status": "exacto", "target": cfg["symbol"], "candidates": [cfg["symbol"]],
                "how": "ya adaptado a esta cuenta", "max_spread": cfg["max_spread"],
                "enabled": bool(cfg.get("enabled", True))}
    if stored:
        sym = str(stored.get("symbol") or "")
        if not sym:
            return {"source": "guardado", "status": "no_existe", "target": None, "candidates": [],
                    "how": "marcado como no disponible en esta cuenta", "max_spread": cfg["max_spread"],
                    "enabled": False}
        if sym in available:
            return {"source": "guardado", "status": "exacto" if sym == cfg["symbol"] else "equivalente",
                    "target": sym, "candidates": [sym], "how": "equivalencia guardada para esta cuenta",
                    "max_spread": float(stored.get("max_spread") or cfg["max_spread"]),
                    "enabled": bool(stored.get("enabled", True))}
    # Desde el nombre actual y, si no aparece, desde los que tuvo en otras cuentas.
    res = resolve_symbol(cfg["symbol"], available)
    if not res.ok:
        for other in (cfg.get("symbol_map") or {}).values():
            alt = str((other or {}).get("symbol") or "")
            if alt and alt != cfg["symbol"]:
                again = resolve_symbol(alt, available)
                if again.ok:
                    res = again
                    break
    return {"source": "auto", "status": res.status, "target": res.symbol, "candidates": res.candidates,
            "how": res.how, "max_spread": cfg["max_spread"], "enabled": bool(cfg.get("enabled", True))}


def adapted_profile(cfg: dict[str, Any], identity: dict[str, Any], symbol: str | None,
                    max_spread: float | None = None, enabled: bool | None = None) -> dict[str, Any]:
    """
    Claves propias del perfil adaptadas a la cuenta ``identity``: guarda lo de la cuenta
    anterior en ``symbol_map`` y adopta ``symbol`` (None = no disponible: se desactiva).
    """
    key = identity["key"]
    out = dict(cfg)
    smap = {k: dict(v) for k, v in (cfg.get("symbol_map") or {}).items() if isinstance(v, dict)}
    old = str(cfg.get("account") or "")
    if old and old != key:
        smap[old] = _entry(cfg)                      # recordar cómo estaba en la cuenta anterior
    if symbol:
        out["symbol"] = symbol
        if max_spread is not None and max_spread > 0:
            out["max_spread"] = float(max_spread)
        if enabled is not None:
            out["enabled"] = bool(enabled)
    else:
        out["enabled"] = False                       # sin símbolo en esta cuenta: no puede operar
    smap[key] = {"symbol": symbol or "", "max_spread": out["max_spread"], "enabled": bool(out["enabled"])}
    out["symbol_map"] = smap
    out["account"] = key
    return out


def adapt_for_bot(cfg: dict[str, Any], identity: dict[str, Any], available: list[str]
                  ) -> tuple[dict[str, Any] | None, str]:
    """
    Adaptación automática al arrancar un bot.

    :returns: (perfil adaptado o None si no hay que cambiar nada, mensaje). Si el símbolo
              no puede resolverse con seguridad lanza ``ValueError`` con la explicación.
    """
    plan = plan_profile(cfg, identity, available)
    key = identity["key"]
    if plan["source"] == "actual" and plan["target"]:
        return None, ""
    if plan["target"] is None:
        if plan["status"] == "ambiguo":
            raise ValueError(f"'{cfg['symbol']}' tiene varios equivalentes en esta cuenta "
                             f"({', '.join(plan['candidates'][:6])}). Elija uno en 'Cuentas y símbolos…' "
                             "del Centro de control.")
        marked = plan["source"] in ("guardado", "actual")
        raise ValueError(f"'{cfg['symbol']}' {'está marcado como no disponible' if marked else 'no existe'} en "
                         f"esta cuenta ({identity.get('server')}). Revise 'Cuentas y símbolos…' en el Centro de "
                         "control.")
    new = adapted_profile(cfg, identity, plan["target"], plan["max_spread"], plan["enabled"])
    if not new["enabled"]:
        raise ValueError(f"'{plan['target']}' está desactivado para esta cuenta (Cuentas y símbolos…).")
    if plan["target"] == cfg["symbol"] and str(cfg.get("account") or "") in ("", key):
        msg = ""                                     # mismo símbolo: solo se registra la cuenta
    else:
        msg = (f"Cuenta {identity.get('login')} ({identity.get('server')}): se opera "
               f"{plan['target']} en lugar de {cfg['symbol']} ({plan['how']}).")
    return new, msg


def update_profile_file(path: Path, adapted: dict[str, Any]) -> None:
    """
    Escribe en el archivo del perfil SOLO las claves que cambian con la cuenta
    (``ACCOUNT_PROFILE_KEYS``), sin tocar el resto. ValueError si el resultado no valida.
    """
    path = Path(path)
    current = read_json(path)
    if not isinstance(current, dict):
        raise ValueError(f"No se pudo leer el perfil {path.name}")
    updated = {**current, **{k: adapted[k] for k in ACCOUNT_PROFILE_KEYS if k in adapted}}
    errors = validate_config({**load_global_config(path.parent), **updated})
    if errors:
        raise ValueError("Configuración inválida:\n  - " + "\n  - ".join(errors))
    if not write_json_atomic(path, updated):
        raise OSError(f"No se pudo escribir {path}")
