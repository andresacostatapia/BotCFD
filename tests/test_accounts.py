"""Cuentas de MT5 y equivalencias de símbolos entre brókers."""
from __future__ import annotations

import pytest

import accounts as acc
import bot_common

NEXTTRADE = ["EURUSD", "GBPUSD", "SPX500", "US30", "DE40", "GOLD", "XAGUSD", "UKOil", "FRA40", "BTCUSD"]
SUFFIXED = ["EURUSD.a", "GBPUSD.a", "US500.cash", "XAUUSDm", "GER40.cash"]

PEPPER = {"key": "111@Pepperstone-Demo", "login": 111, "server": "Pepperstone-Demo",
          "company": "Pepperstone Group Limited", "currency": "USD", "demo": True}
NEXT = {"key": "222@NextTrade-Live", "login": 222, "server": "NextTrade-Live",
        "company": "NextTrade", "currency": "USD", "demo": False}


@pytest.mark.parametrize("wanted, available, status, symbol", [
    ("EURUSD", NEXTTRADE, "exacto", "EURUSD"),
    ("US500", NEXTTRADE, "equivalente", "SPX500"),
    ("GER40", NEXTTRADE, "equivalente", "DE40"),
    ("XAUUSD", NEXTTRADE, "equivalente", "GOLD"),
    ("EURUSD", SUFFIXED, "equivalente", "EURUSD.a"),
    ("US500", SUFFIXED, "equivalente", "US500.cash"),
    ("XAUUSD", SUFFIXED, "equivalente", "XAUUSDm"),
    ("GER40", SUFFIXED, "equivalente", "GER40.cash"),
    ("US500.cash", NEXTTRADE, "equivalente", "SPX500"),       # quita el sufijo y busca el alias
    ("EURUSD.a", NEXTTRADE, "equivalente", "EURUSD"),
    ("eurusd", NEXTTRADE, "equivalente", "EURUSD"),
    ("XPTUSD", NEXTTRADE, "no_existe", None),
])
def test_resolve_symbol(wanted, available, status, symbol) -> None:
    res = acc.resolve_symbol(wanted, available)
    assert (res.status, res.symbol) == (status, symbol)


def test_resolve_symbol_ambiguous_and_no_false_matches() -> None:
    res = acc.resolve_symbol("EURUSD", ["EURUSD.a", "EURUSD.m", "GBPUSD"])
    assert res.status == "ambiguo" and res.candidates == ["EURUSD.a", "EURUSD.m"] and res.symbol is None
    # Un contrato con vencimiento (dígitos) o un índice distinto no son equivalentes.
    assert acc.resolve_symbol("US500", ["US500Z26", "US5000"]).status == "no_existe"
    assert acc.resolve_symbol("US30", ["US300", "US2000"]).status == "no_existe"


def test_register_rename_remove(tmp_path) -> None:
    rec = acc.register_account(PEPPER, tmp_path)
    assert rec["name"] == "Pepperstone demo 111" and rec["demo"] is True
    acc.register_account(NEXT, tmp_path, name="Real NextTrade")
    assert set(acc.load_accounts(tmp_path)) == {PEPPER["key"], NEXT["key"]}
    assert acc.rename_account(PEPPER["key"], "Práctica", tmp_path)
    assert acc.account_name(PEPPER["key"], tmp_path) == "Práctica"
    acc.register_account(PEPPER, tmp_path)                       # volver a verla no borra el nombre
    assert acc.account_name(PEPPER["key"], tmp_path) == "Práctica"
    assert acc.remove_account(NEXT["key"], tmp_path) and not acc.remove_account("x@y", tmp_path)


def _profile(**kw):
    return {**bot_common.DEFAULT_CONFIG, "symbol": "US500", "max_spread": 1.5, "magic": 7, **kw}


def test_round_trip_between_two_accounts() -> None:
    cfg = _profile(account=PEPPER["key"])
    plan = acc.plan_profile(cfg, NEXT, NEXTTRADE)
    assert plan["source"] == "auto" and plan["target"] == "SPX500"
    moved = acc.adapted_profile(cfg, NEXT, "SPX500", max_spread=0.9)
    assert moved["symbol"] == "SPX500" and moved["max_spread"] == 0.9 and moved["account"] == NEXT["key"]
    assert moved["symbol_map"][PEPPER["key"]] == {"symbol": "US500", "max_spread": 1.5, "enabled": True}
    assert not bot_common.validate_config(moved)
    # Volver a Pepperstone recupera lo guardado para esa cuenta.
    back = acc.plan_profile(moved, PEPPER, ["US500", "EURUSD"])
    assert (back["source"], back["target"], back["max_spread"]) == ("guardado", "US500", 1.5)
    restored = acc.adapted_profile(moved, PEPPER, back["target"], back["max_spread"], back["enabled"])
    assert restored["symbol"] == "US500" and restored["symbol_map"][NEXT["key"]]["symbol"] == "SPX500"


def test_unavailable_symbol_disables_and_is_remembered() -> None:
    cfg = _profile(symbol="XPTUSD", account=PEPPER["key"])
    moved = acc.adapted_profile(cfg, NEXT, None)
    assert moved["enabled"] is False and moved["symbol"] == "XPTUSD"
    assert moved["symbol_map"][NEXT["key"]]["symbol"] == ""
    back = acc.plan_profile(moved, PEPPER, ["XPTUSD"])
    assert back["target"] == "XPTUSD" and back["enabled"] is True   # en Pepperstone sigue activo


def test_adapt_for_bot() -> None:
    # Perfil antiguo (sin cuenta) con un símbolo que existe: solo se registra la cuenta.
    new, msg = acc.adapt_for_bot(_profile(symbol="EURUSD"), NEXT, NEXTTRADE)
    assert new["account"] == NEXT["key"] and new["symbol"] == "EURUSD" and msg == ""
    # Ya adaptado: nada que hacer.
    assert acc.adapt_for_bot(new, NEXT, NEXTTRADE) == (None, "")
    # Equivalente único: se adopta y se avisa.
    new, msg = acc.adapt_for_bot(_profile(account=PEPPER["key"]), NEXT, NEXTTRADE)
    assert new["symbol"] == "SPX500" and "SPX500" in msg and "US500" in msg
    # Ambiguo o inexistente: no opera y explica qué hacer.
    with pytest.raises(ValueError, match="varios equivalentes"):
        acc.adapt_for_bot(_profile(symbol="EURUSD"), NEXT, ["EURUSD.a", "EURUSD.m"])
    with pytest.raises(ValueError, match="no existe"):
        acc.adapt_for_bot(_profile(symbol="XPTUSD"), NEXT, NEXTTRADE)


def test_save_profile_keeps_account_keys(tmp_path) -> None:
    path = tmp_path / "risk_config_us500.json"
    cfg = acc.adapted_profile(_profile(account=PEPPER["key"]), NEXT, "SPX500")
    bot_common.save_profile(cfg, path)
    # 'Editar…' guarda solo sus campos: las equivalencias por cuenta deben conservarse.
    bot_common.save_profile({"symbol": "SPX500", "timeframe": "H4", "max_spread": 1.0, "magic": 7}, path)
    saved = bot_common.load_config(path)
    assert saved["timeframe"] == "H4" and saved["account"] == NEXT["key"]
    assert saved["symbol_map"][PEPPER["key"]]["symbol"] == "US500"


def test_marked_unavailable_stays_unchanged_and_bot_explains() -> None:
    moved = acc.adapted_profile(_profile(symbol="XPTUSD", account=PEPPER["key"]), NEXT, None)
    plan = acc.plan_profile(moved, NEXT, NEXTTRADE)
    assert plan["source"] == "actual" and plan["target"] is None      # ya estaba decidido: sin cambios
    with pytest.raises(ValueError, match="marcado como no disponible"):
        acc.adapt_for_bot(moved, NEXT, NEXTTRADE)
