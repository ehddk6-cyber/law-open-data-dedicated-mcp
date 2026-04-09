"""
Curated precedent phrase index for exam-style exact citation resolution.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional


DEFAULT_INDEX_PATH = Path(__file__).resolve().parent.parent / "data" / "precedent_phrase_index.json"


class PrecedentPhraseIndex:
    """Load and search a curated phrase -> precedent citation index."""

    def __init__(self, index_path: Optional[Path] = None):
        self.index_path = Path(index_path) if index_path else DEFAULT_INDEX_PATH
        self.entries = self._load_entries()

    @staticmethod
    def _normalize(text: Optional[str]) -> str:
        value = (text or "").lower()
        value = re.sub(r"\s+", "", value)
        return value

    def _load_entries(self) -> List[Dict]:
        if not self.index_path.exists():
            return []
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        return data.get("entries", []) if isinstance(data, dict) else []

    def search(
        self,
        query: str,
        issue_type: Optional[str] = None,
        must_include: Optional[List[str]] = None,
        limit: int = 5,
    ) -> List[Dict]:
        normalized_query = self._normalize(query)
        normalized_issue_type = self._normalize(issue_type)
        must_include = must_include or []
        matches = []

        for entry in self.entries:
            aliases = entry.get("aliases", [])
            keywords = entry.get("keywords", [])
            case_number = entry.get("case_number")
            precedent_id = entry.get("precedent_id")
            title = entry.get("title")
            court = entry.get("court")
            verified = bool(entry.get("verified", False))

            score = 0.0
            matched_terms = []

            for alias in aliases:
                normalized_alias = self._normalize(alias)
                if normalized_alias and normalized_alias in normalized_query:
                    score += 0.55
                    matched_terms.append(alias)

            for keyword in keywords:
                normalized_keyword = self._normalize(keyword)
                if normalized_keyword and normalized_keyword in normalized_query:
                    score += 0.14
                    matched_terms.append(keyword)

            for term in must_include:
                normalized_term = self._normalize(term)
                if normalized_term and normalized_term in normalized_query:
                    score += 0.08
                    matched_terms.append(term)

            if normalized_issue_type:
                for category in entry.get("issue_types", []):
                    if self._normalize(category) == normalized_issue_type:
                        score += 0.12
                        matched_terms.append(category)
                        break

            if case_number and self._normalize(case_number) in normalized_query:
                score += 0.5
                matched_terms.append(case_number)

            if score <= 0:
                continue

            matches.append({
                "source": "local_phrase_index",
                "precedent_id": precedent_id,
                "case_number": case_number,
                "title": title,
                "court": court,
                "score": round(min(score, 1.0), 3),
                "matched_terms": sorted(set(matched_terms)),
                "verified": verified,
                "note": entry.get("note"),
            })

        matches.sort(key=lambda item: item["score"], reverse=True)
        return matches[:limit]
