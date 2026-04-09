"""
Tests for constitutional decision resolution.
"""
import asyncio

from src.models.schemas import ResolveConstitutionalDecisionRequest
from src.repositories.constitutional_decision_phrase_index import ConstitutionalDecisionPhraseIndex
from src.repositories.constitutional_decision_repository import ConstitutionalDecisionRepository
from src.services.legal_source_service import LegalSourceService


class TestConstitutionalDecisionResolution:
    def test_default_index_contains_verified_proportionality_entry(self):
        phrase_index = ConstitutionalDecisionPhraseIndex()

        matches = phrase_index.search(
            query="과잉금지원칙 최소침해 법익균형성",
            issue_type="기본권제한",
        )

        assert matches
        assert matches[0]["decision_number"] == "2019헌바446"
        assert matches[0]["verified"] is True

    def test_repository_resolves_local_constitutional_entry(self):
        repo = ConstitutionalDecisionRepository()

        result = repo.resolve_constitutional_decision(
            query="자의금지원칙과 평등원칙",
            issue_type="평등권",
        )

        assert result["status"] == "RESOLVED"
        assert result["decision_number"] == "2008헌바56"
        assert result["decision_id"] == "14934"
        assert result["source"] == "local_constitutional_index"

    def test_service_returns_hold_when_no_local_match(self):
        repo = ConstitutionalDecisionRepository()
        service = LegalSourceService(constitutional_repository=repo)

        result = asyncio.run(
            service.resolve_constitutional_decision(
                ResolveConstitutionalDecisionRequest(
                    query="전혀 다른 문구",
                    issue_type="평등권",
                )
            )
        )

        assert result["status"] == "HOLD-A"
        assert result["source"] == "local_constitutional_index"
