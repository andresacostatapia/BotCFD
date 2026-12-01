"""
backup.py
=========
Copias de seguridad de la configuración en archivos ZIP (carpeta ``backups/``).

Incluye la configuración general (con el token de Telegram, si lo hay: guarde las
copias en un lugar privado), la configuración de cada símbolo, sus parámetros
evolucionados y su historial de evolución, el estado del explorador y del
laboratorio, y el registro de posiciones de los bots (break-even/trailing).
No incluye logs de texto, el estado del día ni los archivos de estado en vivo.

* ``create_backup``: crea una copia ahora.
* ``restore_backup``: restaura una copia (antes guarda otra del estado actual); los
  perfiles que no estaban en la copia se eliminan, para dejarlo igual que entonces.
* ``auto_backup``: una copia automática al día como mucho; conserva las N últimas.

Sin dependencias de MetaTrader 5.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger("backup")

BACKUP_DIRNAME = "backups"
#: Archivos incluidos (rutas relativas a la carpeta del bot, con "/").
PATTERNS: tuple[str, ...] = (
    "global_config.json",
    "accounts.json",
    "risk_config.json",
    "risk_config_*.json",
    "evolved_params.json",
    "evolved_params_*.json",
    "logs/evolution_history_*.jsonl",
    "logs/scout_state.json",
    "logs/scout_decisions.json",
    "logs/lab_results.json",
    "logs/trades_*.json",
)
#: Archivos que definen los perfiles: al restaurar se eliminan los que no estén en la copia.
PROFILE_PATTERNS: tuple[str, ...] = ("risk_config.json", "risk_config_*.json",
                                     "evolved_params.json", "evolved_params_*.json")
MANIFEST = "manifest.json"


def backup_dir(base_dir: Path) -> Path:
    return Path(base_dir) / BACKUP_DIRNAME


def _allowed(name: str) -> bool:
    """Ruta relativa segura y de un tipo incluido en las copias."""
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        return False
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in PATTERNS)


def collect_files(base_dir: Path) -> list[str]:
    """Archivos de configuración existentes (rutas relativas con '/')."""
    base = Path(base_dir)
    found: set[str] = set()
    for pattern in PATTERNS:
        for path in base.glob(pattern):
            if path.is_file():
                found.add(path.relative_to(base).as_posix())
    return sorted(found)


def create_backup(base_dir: Path, reason: str = "manual", now: datetime | None = None) -> Path:
    """Crea ``backups/copia_AAAAMMDD_HHMMSS_<motivo>.zip`` y devuelve su ruta."""
    base = Path(base_dir)
    now = now or datetime.now()
    files = collect_files(base)
    folder = backup_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    tag = "".join(c for c in reason if c.isalnum() or c in "-_")[:30] or "manual"
    target = folder / f"copia_{now:%Y%m%d_%H%M%S}_{tag}.zip"
    n = 1
    while target.exists():
        target = folder / f"copia_{now:%Y%m%d_%H%M%S}_{tag}_{n}.zip"
        n += 1
    manifest = {"created": now.isoformat(timespec="seconds"), "reason": reason, "files": files}
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in files:
            zf.write(base / name, name)
        zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    logger.info("Copia de seguridad creada: %s (%d archivos)", target.name, len(files))
    return target


def read_manifest(zip_path: Path) -> dict[str, Any]:
    """Manifiesto de una copia (o uno deducido de su contenido si no lo tiene)."""
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if MANIFEST in names:
            try:
                return json.loads(zf.read(MANIFEST).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        return {"created": "", "reason": "", "files": [n for n in names if _allowed(n)]}


def list_backups(base_dir: Path) -> list[dict[str, Any]]:
    """Copias existentes, de la más reciente a la más antigua."""
    out = []
    for path in sorted(backup_dir(base_dir).glob("copia_*.zip"), reverse=True):
        try:
            info = read_manifest(path)
        except (zipfile.BadZipFile, OSError):
            continue
        out.append({"path": path, "name": path.name, "created": info.get("created", ""),
                    "reason": info.get("reason", ""), "files": len(info.get("files") or []),
                    "size": path.stat().st_size})
    return out


def restore_backup(zip_path: Path, base_dir: Path) -> tuple[list[str], Path]:
    """
    Restaura una copia. Antes crea una copia del estado actual (motivo
    ``antes_de_restaurar``). Solo se extraen archivos de los tipos incluidos y con
    rutas seguras. Devuelve (archivos restaurados, copia previa).

    :raises ValueError: si el archivo no es una copia válida.
    """
    base = Path(base_dir)
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"no es un archivo de copia válido: {exc}") from exc
    with zf:
        names = [n for n in zf.namelist() if n != MANIFEST and not n.endswith("/")]
        rejected = [n for n in names if not _allowed(n)]
        if rejected:
            raise ValueError("la copia contiene archivos no permitidos: " + ", ".join(rejected[:5]))
        if not any(fnmatch.fnmatchcase(n, "risk_config*.json") or n == "global_config.json" for n in names):
            raise ValueError("la copia no contiene configuración")
        for name in names:  # validar que los JSON se pueden leer antes de tocar nada
            if name.endswith(".json"):
                try:
                    json.loads(zf.read(name).decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    raise ValueError(f"{name} está dañado: {exc}") from exc
        previous = create_backup(base, "antes_de_restaurar")
        current = set(collect_files(base))
        for name in current - set(names):
            if any(fnmatch.fnmatchcase(name, p) for p in PROFILE_PATTERNS):
                (base / name).unlink(missing_ok=True)  # perfil que no existía en la copia
        for name in names:
            target = base / name
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_bytes(zf.read(name))
            tmp.replace(target)
    logger.info("Copia restaurada: %s (%d archivos). Copia previa: %s", Path(zip_path).name, len(names),
                previous.name)
    return names, previous


def auto_backup(base_dir: Path, keep: int = 10, now: datetime | None = None) -> Path | None:
    """
    Copia automática: como mucho una al día (si hay algo que copiar). Elimina las
    automáticas más antiguas para conservar ``keep``. Devuelve la nueva copia o None.
    """
    now = now or datetime.now()
    folder = backup_dir(base_dir)
    autos = sorted(folder.glob("copia_*_auto*.zip"))
    created = None
    if not any(p.name.startswith(f"copia_{now:%Y%m%d}_") for p in autos) and collect_files(base_dir):
        created = create_backup(base_dir, "auto", now)
        autos = sorted(folder.glob("copia_*_auto*.zip"))
    for old in autos[: max(0, len(autos) - max(1, int(keep)))]:
        try:
            old.unlink()
        except OSError:
            logger.debug("No se pudo borrar %s", old)
    return created


__all__ = ["create_backup", "restore_backup", "auto_backup", "list_backups", "collect_files",
           "read_manifest", "backup_dir", "PATTERNS"]
