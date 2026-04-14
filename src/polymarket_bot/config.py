from __future__ import annotations

import json
from pathlib import Path

from polymarket_bot.models import BotConfig


def load_config(path: str | None) -> BotConfig:
    if path is None:
        return BotConfig()

    file_path = Path(path)
    payload = json.loads(file_path.read_text(encoding="utf-8"))
    return BotConfig.from_dict(payload)
