#!/usr/bin/env python3
"""
Download all LAW OPEN DATA OPEN API guide pages from open.law.go.kr.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import List
from urllib.parse import urljoin
from urllib.request import Request, urlopen


BASE_URL = "https://open.law.go.kr/LSO/openApi/"
GUIDE_LIST_URL = urljoin(BASE_URL, "guideList.do")
GUIDE_RESULT_URL = urljoin(BASE_URL, "guideResult.do")
DEFAULT_OUTPUT_DIR = Path("downloads/openapi_guides")


ANCHOR_RE = re.compile(
    r"""<a\s+href="#"\s+onclick="javascript:openApiGuide\('(?P<html_name>[^']+)'\)">(?P<label>.*?)</a>""",
    re.IGNORECASE | re.DOTALL,
)
REQUEST_URL_RE = re.compile(r"- 요청 URL\s*:\s*(https?://[^\s<]+)")
SAMPLE_URL_RE = re.compile(r"""https?://www\.law\.go\.kr/DRF/[^\s"'<>]+""")
TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class GuideEntry:
    html_name: str
    label: str


def fetch(url: str, data: bytes | None = None) -> str:
    request = Request(
        url,
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def clean_label(raw: str) -> str:
    text = raw.replace("<br />", " ").replace("<br/>", " ").replace("<br>", " ")
    text = TAG_RE.sub(" ", text)
    text = unescape(text)
    return WHITESPACE_RE.sub(" ", text).strip()


def parse_guide_list(html: str) -> List[GuideEntry]:
    seen = set()
    entries: List[GuideEntry] = []
    for match in ANCHOR_RE.finditer(html):
        html_name = match.group("html_name").strip()
        label = clean_label(match.group("label"))
        if html_name in seen:
            continue
        seen.add(html_name)
        entries.append(GuideEntry(html_name=html_name, label=label))
    return entries


def fetch_guide_detail(html_name: str) -> str:
    payload = f"htmlName={html_name}".encode("utf-8")
    return fetch(GUIDE_RESULT_URL, data=payload)


def extract_request_url(html: str) -> str | None:
    match = REQUEST_URL_RE.search(html)
    return match.group(1) if match else None


def extract_sample_urls(html: str) -> List[str]:
    urls = []
    seen = set()
    for url in SAMPLE_URL_RE.findall(html):
        normalized = unescape(url.replace("&amp;", "&"))
        if normalized in seen:
            continue
        seen.add(normalized)
        urls.append(normalized)
    return urls


def save_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    output_dir: Path = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    guide_list_html = fetch(GUIDE_LIST_URL)
    save_text(output_dir / "guide_list.html", guide_list_html)

    entries = parse_guide_list(guide_list_html)
    metadata = []

    for index, entry in enumerate(entries, start=1):
        detail_html = fetch_guide_detail(entry.html_name)
        save_text(output_dir / "html" / f"{entry.html_name}.html", detail_html)
        metadata.append(
            {
                "index": index,
                "html_name": entry.html_name,
                "label": entry.label,
                "guide_url": GUIDE_RESULT_URL,
                "request_url": extract_request_url(detail_html),
                "sample_urls": extract_sample_urls(detail_html),
                "saved_html": str((output_dir / "html" / f"{entry.html_name}.html").relative_to(output_dir)),
            }
        )
        print(f"[{index}/{len(entries)}] saved {entry.html_name} - {entry.label}", file=sys.stderr)

    (output_dir / "metadata.json").write_text(
        json.dumps(
            {
                "source": GUIDE_LIST_URL,
                "count": len(metadata),
                "entries": metadata,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(json.dumps({"output_dir": str(output_dir), "count": len(metadata)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
