"""Prepare local Compose credentials without replacing existing developer settings."""

import secrets
from pathlib import Path

from dotenv import dotenv_values


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / ".env"
    if not path.exists():
        with path.open("x", encoding="utf-8") as target:
            target.write((root / ".env.example").read_text(encoding="utf-8"))
    values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    missing = []
    for key in ("SLOTGUARD_DB_PASSWORD", "SLOTGUARD_REDIS_PASSWORD"):
        if key not in values:
            missing.append(f"{key}={secrets.token_hex(24)}")
        elif not values[key]:
            raise SystemExit(f"Remove the empty {key} line from .env and retry.")
    if missing:
        with path.open("a", encoding="utf-8") as target:
            target.write("\n" + "\n".join(missing) + "\n")
    print("Local .env ready. Keep this file private.")


if __name__ == "__main__":
    main()
