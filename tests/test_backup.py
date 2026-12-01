"""Pruebas de las copias de seguridad de la configuración."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime

import pytest

import backup


def _write(base, name: str, data) -> None:
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")


@pytest.fixture
def base(tmp_path):
    _write(tmp_path, "global_config.json", {"risk_percent": 1.0})
    _write(tmp_path, "risk_config.json", {"symbol": "EURUSD"})
    _write(tmp_path, "risk_config_us500.json", {"symbol": "US500"})
    _write(tmp_path, "evolved_params.json", {"accepted": True})
    _write(tmp_path, "logs/evolution_history_principal.jsonl", '{"a": 1}\n')
    _write(tmp_path, "logs/trading_bot.log", "no se copia")
    _write(tmp_path, "logs/day_state.json", {"no": "se copia"})
    return tmp_path


def test_create_and_list(base) -> None:
    path = backup.create_backup(base, "manual", datetime(2026, 12, 1, 10, 0, 0))
    assert path.name == "copia_20261201_100000_manual.zip"
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
    assert {"global_config.json", "risk_config.json", "risk_config_us500.json", "evolved_params.json",
            "logs/evolution_history_principal.jsonl", "manifest.json"} == names
    second = backup.create_backup(base, "manual", datetime(2026, 12, 1, 10, 0, 0))
    assert second != path  # mismo segundo: no se sobrescribe
    listed = backup.list_backups(base)
    assert len(listed) == 2 and listed[0]["files"] == 5 and listed[0]["reason"] == "manual"


def test_restore_replaces_profiles_and_keeps_previous(base) -> None:
    saved = backup.create_backup(base, "manual")
    # cambios posteriores: se edita EURUSD, se añade un perfil y se borra otro
    _write(base, "risk_config.json", {"symbol": "EURUSD", "risk_percent": 5})
    _write(base, "risk_config_gbpusd.json", {"symbol": "GBPUSD"})
    (base / "risk_config_us500.json").unlink()
    restored, previous = backup.restore_backup(saved, base)
    assert "risk_config.json" in restored and previous.exists()
    assert json.loads((base / "risk_config.json").read_text()) == {"symbol": "EURUSD"}
    assert (base / "risk_config_us500.json").exists()
    assert not (base / "risk_config_gbpusd.json").exists()      # no existía en la copia
    assert (base / "logs" / "trading_bot.log").exists()          # los logs no se tocan
    with zipfile.ZipFile(previous) as zf:                       # pero el estado previo se guardó
        assert "risk_config_gbpusd.json" in zf.namelist()


def test_restore_rejects_unsafe_or_broken_files(base, tmp_path_factory) -> None:
    other = tmp_path_factory.mktemp("zips")
    evil = other / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("risk_config.json", "{}")
        zf.writestr("../fuera.json", "{}")
    with pytest.raises(ValueError, match="no permitidos"):
        backup.restore_backup(evil, base)
    broken = other / "broken.zip"
    with zipfile.ZipFile(broken, "w") as zf:
        zf.writestr("risk_config.json", "{no es json")
    with pytest.raises(ValueError, match="dañado"):
        backup.restore_backup(broken, base)
    empty = other / "empty.zip"
    with zipfile.ZipFile(empty, "w") as zf:
        zf.writestr("logs/lab_results.json", "{}")
    with pytest.raises(ValueError, match="no contiene configuración"):
        backup.restore_backup(empty, base)
    not_zip = other / "x.zip"
    not_zip.write_text("hola")
    with pytest.raises(ValueError):
        backup.restore_backup(not_zip, base)
    assert json.loads((base / "risk_config.json").read_text()) == {"symbol": "EURUSD"}  # intacto


def test_auto_backup_once_a_day_and_prunes(base) -> None:
    assert backup.auto_backup(base, keep=3, now=datetime(2026, 12, 1, 9, 0)) is not None
    assert backup.auto_backup(base, keep=3, now=datetime(2026, 12, 1, 18, 0)) is None  # mismo día
    for day in range(2, 7):
        backup.auto_backup(base, keep=3, now=datetime(2026, 12, day, 9, 0))
    autos = sorted(p.name for p in backup.backup_dir(base).glob("copia_*_auto*.zip"))
    assert autos == ["copia_20261204_090000_auto.zip", "copia_20261205_090000_auto.zip",
                     "copia_20261206_090000_auto.zip"]
    backup.create_backup(base, "manual")
    backup.auto_backup(base, keep=1, now=datetime(2026, 12, 7, 9, 0))
    assert len(list(backup.backup_dir(base).glob("copia_*_manual.zip"))) == 1  # las manuales no se borran
