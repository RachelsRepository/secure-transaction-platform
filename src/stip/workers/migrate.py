"""One-shot Alembic migration runner for Compose and CI."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> None:
    """Apply Alembic migrations to head and exit non-zero on failure."""
    from alembic import command
    from alembic.config import Config

    # Prefer packaged layout: /app/alembic.ini when running in the container.
    candidates = [
        Path.cwd() / "alembic.ini",
        Path(__file__).resolve().parents[3] / "alembic.ini",
        Path("/app/alembic.ini"),
    ]
    ini_path = next((path for path in candidates if path.is_file()), None)
    if ini_path is None:
        print("alembic.ini not found", file=sys.stderr)
        raise SystemExit(1)

    config = Config(str(ini_path))
    # Ensure script location resolves relative to the ini file.
    config.set_main_option("script_location", str(ini_path.parent / "alembic"))
    command.upgrade(config, "head")
    print("migrations_applied revision=head")


if __name__ == "__main__":
    main()
