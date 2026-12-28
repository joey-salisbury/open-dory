"""Small, best-effort persistent pilot diagnostics; no packet or input capture."""

from __future__ import annotations

import importlib.metadata
import logging
import logging.handlers
import os
import sys
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

LOG_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 4


def default_log_path() -> Path:
    """Use per-user OS conventions without adding an SDK dependency."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return base / "OpenDory/logs/pilot.log"
    if sys.platform == "darwin":
        return Path.home() / "Library/Logs/OpenDory/pilot.log"
    state = os.environ.get("XDG_STATE_HOME", "")
    base = (
        Path(state)
        if state and Path(state).is_absolute()
        else Path.home() / ".local/state"
    )
    return base / "opendory/pilot.log"


def log_sinks(path: Path | None) -> tuple[list[logging.Handler], Path | None]:
    """Always retain console output; warn and fall back if a file cannot be opened."""
    sinks: list[logging.Handler] = [logging.StreamHandler()]
    actual = None
    if path is not None:
        try:
            path = path.expanduser().absolute()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            sinks.append(
                logging.handlers.RotatingFileHandler(
                    path, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
                )
            )
            actual = path
        except OSError as exc:
            print(f"Pilot log unavailable: {exc}; using console only", file=sys.stderr)
    for sink in sinks:
        sink.setFormatter(
            logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s")
        )
    return sinks, actual


def log_environment(transport: str) -> None:
    """Record version provenance, not host/user identifiers or environment dumps."""
    versions = {}
    logging.info("pilot source=%s", Path(__file__).resolve())
    logging.info(
        "pilot run_id=%s utc_offset=%s",
        uuid.uuid4().hex,
        datetime.now().astimezone().strftime("%z"),
    )
    for name in ("open-dory", "pygame-ce", "av", "numpy", "pymavlink"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "unavailable"
    logging.info(
        "pilot started transport=%s python=%s platform=%s versions=%s",
        transport,
        sys.version.split()[0],
        sys.platform,
        versions,
    )


def log_health(client: Any, video: Any) -> None:
    """Use public snapshots only; diagnostics must not cause application failure."""
    try:
        vehicle = client.status
        heartbeat = client.telemetry.heartbeat
        health: dict[str, Any] = {
            "session": asdict(vehicle),
            "last_heartbeat_at": None if heartbeat is None else heartbeat.received_at,
            "last_prepared_frame_at": None if video is None else video.last_frame_at,
        }
        video_health = client.video.health
        health["binding"] = dict(getattr(client, "connection_details", {}))
        health["video"] = None if video_health is None else asdict(video_health)
        if vehicle.initialization == "READY":
            try:
                motor = client.motors.status
                health["motor"] = asdict(motor)
            except Exception:
                pass  # Motor runtime may not have been selected yet.
        logging.info("pilot health %s", health)
    except Exception as exc:
        logging.warning("health snapshot unavailable: %s", exc)
