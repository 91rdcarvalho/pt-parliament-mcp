"""Download initiative JSON files from the Parliament open-data portal.

The portal (parlamento.pt > Dados Abertos > Iniciativas) has one folder per
legislature; each folder links an ``Iniciativas<LEG>_json.txt`` file whose URL
contains a generated id, so the links are scraped rather than hard-coded.
"""

from __future__ import annotations

import html
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

INDEX_URL = "https://www.parlamento.pt/Cidadania/Paginas/DAIniciativas.aspx"
DEFAULT_LEGISLATURES = ("XIV", "XV", "XVI", "XVII")
USER_AGENT = "pt-parliament-mcp (open-data downloader)"


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https host)
        return r.read()


def find_folder_url(index_html: str, legislature: str) -> str | None:
    m = re.search(rf'title="Pasta {legislature} Legislatura"[^>]*href="([^"]+)"', index_html)
    return urljoin(INDEX_URL, html.unescape(m.group(1))) if m else None


def find_json_url(folder_html: str, legislature: str) -> str | None:
    m = re.search(rf'href="([^"]*fich=Iniciativas{legislature}_json\.txt[^"]*)"', folder_html)
    return html.unescape(m.group(1)) if m else None


def download(legislatures: list[str], out_dir: str | Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    index_html = _get(INDEX_URL).decode("utf-8", "replace")
    saved = []
    for leg in legislatures:
        folder = find_folder_url(index_html, leg)
        if not folder:
            print(f"[{leg}] folder not found on {INDEX_URL}", file=sys.stderr)
            continue
        url = find_json_url(_get(folder).decode("utf-8", "replace"), leg)
        if not url:
            print(f"[{leg}] JSON file not found in {folder}", file=sys.stderr)
            continue
        target = out_dir / f"Iniciativas{leg}.json"
        print(f"[{leg}] downloading {url}")
        target.write_bytes(_get(url, timeout=600))
        print(f"[{leg}] saved {target} ({target.stat().st_size / 1e6:.1f} MB)")
        saved.append(target)
    return saved
