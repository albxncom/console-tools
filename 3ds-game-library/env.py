"""Settings for the scripts here: a command-line flag wins, then the environment, then the repo's .env.

.env sits at the repo root (gitignored), one KEY=value per line; .env.example lists the keys.
"""
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def setting(name, default=None):
    if name in os.environ:
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("\"'")
    return default


def add_data(parser):
    """--data DIR, defaulting to GAME_LIBRARY_DATA; required when that is not set."""
    default = setting("GAME_LIBRARY_DATA")
    parser.add_argument("--data", default=default, required=default is None, metavar="DIR",
                        help="data dir with data.json, covers/, web/ ... (default: GAME_LIBRARY_DATA)")
