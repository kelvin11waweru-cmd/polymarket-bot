from __future__ import annotations

import re


SLUG_PATTERN = re.compile(r"btc-updown-5m-\d+")
URL_PATTERN = re.compile(r"https://polymarket\.com/event/([a-z0-9-]+)", re.IGNORECASE)
IFRAME_PATTERN = re.compile(r"market=([a-z0-9-]+)", re.IGNORECASE)


def extract_slug(text: str) -> str | None:
    direct = SLUG_PATTERN.search(text)
    if direct:
        return direct.group(0)

    url_match = URL_PATTERN.search(text)
    if url_match:
        return url_match.group(1)

    iframe_match = IFRAME_PATTERN.search(text)
    if iframe_match:
        return iframe_match.group(1)

    return None
