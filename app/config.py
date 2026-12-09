"""Runtime config from environment variables.

Keys are never baked into the code or image. In dev, values come from a local
`.env.dev` (gitignored). In a container, the admin passes them as env vars.
Real environment variables always win over the file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


_load_env_file(Path(os.environ.get("REQUESTBOARD_ENV_FILE", ROOT / ".env.dev")))


@dataclass(frozen=True)
class Service:
    name: str
    url: str
    key: str

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)


def _service(name: str) -> Service:
    prefix = name.upper()
    return Service(
        name=name,
        url=os.environ.get(f"{prefix}_URL", "").rstrip("/"),
        key=os.environ.get(f"{prefix}_API_KEY", ""),
    )


def _name_map(raw: str) -> dict[str, str]:
    """REQUESTBOARD_NAME_MAP="admin=Jane,old name=New Name": rename Seerr display names."""
    out = {}
    for pair in raw.split(","):
        src, sep, dst = pair.partition("=")
        if sep and src.strip() and dst.strip():
            out[src.strip().casefold()] = dst.strip()
    return out


NAME_MAP = _name_map(os.environ.get("REQUESTBOARD_NAME_MAP", ""))
# "live" (default) or "mock". Live needs all three services configured.
SOURCE = os.environ.get("REQUESTBOARD_SOURCE", "live").strip().lower()

# Ping → Discord. Webhook URL and user id stay server-side.
DISCORD_WEBHOOK = os.environ.get("REQUESTBOARD_DISCORD_WEBHOOK", "").strip()
DISCORD_USER_ID = os.environ.get("REQUESTBOARD_DISCORD_USER_ID", "").strip()
PUBLIC_URL = os.environ.get("REQUESTBOARD_PUBLIC_URL", "").strip().rstrip("/")

SEERR = _service("seerr")
SONARR = _service("sonarr")
RADARR = _service("radarr")
