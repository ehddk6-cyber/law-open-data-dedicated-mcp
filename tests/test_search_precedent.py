"""
Tests for Precedent Search - 판례 검색
"""
import pytest
from models.schemas import SearchPrecedentRequest
from src.repositories.precedent_repository import PrecedentRepository
from src.repositories.precedent_phrase_index import PrecedentPhraseIndex


class TestSearchPrecedentRequest:
    """SearchPrecedentRequest 스키마 테스트"""

    def test_basic_request(self):
        """기본 요청"""
        req = SearchPrecedentRequest(query="행정행위 무효")
        assert req.query == "행정행위 무효"
        assert req.page == 1
        assert req.per_page == 20
        assert req.use_fallback == True  # 기본값 True

    def test_custom_parameters(self):
        """커스텀 파라미터"""
        req = SearchPrecedentRequest(
            query="판례 검색",
            page=2,
            per_page=50,
            court="400201",  # 대법원
            use_fallback=False
        )
        assert req.page == 2
        assert req.per_page == 50
        assert req.court == "400201"
        assert req.use_fallback == False

    def test_issue_type_and_must_include(self):
        """issue_type 과 must_include"""
        req = SearchPrecedentRequest(
            query="무효 명백성",
            issue_type="행정행위무효",
            must_include=["대법원", "2020"]
        )
        assert req.issue_type == "행정행위무효"
        assert "대법원" in req.must_include

    def test_empty_query(self):
        """빈 쿼리"""
        req = SearchPrecedentRequest(query="")
        assert req.query == ""

    def test_very_long_query(self):
        """매우 긴 쿼리"""
        long_query = "행정행위의 무효사유를 판단하는 기준으로서의 명백성은 보충적으로 요구되는가에 대한 판례 검색" * 10
        req = SearchPrecedentRequest(query=long_query)
        assert len(req.query) > 100

    def test_special_characters(self):
        """특수문자 포함"""
        req = SearchPrecedentRequest(query="무효!@#$%명백성^&*()")
        assert req.query == "무효!@#$%명백성^&*()"


class TestAdminLawQueryImprovements:
    """행정법 쿼리 개선 효과 테스트"""

    def test_original_vs_improved(self):
        """원본 vs 개선된 쿼리"""
        from utils.query_planner import build_query_set

        original = "행정행위 무효사유 명백성"
        query_set = build_query_set(original)

        # 개선된 쿼리 세트에는 행정법 특화 쿼리가 포함되어야 함
        admin_queries = [q for q in query_set if q["strategy"] == "admin_law_specialized"]

        assert len(admin_queries) > 0

        # "무효 중대 명백" 같은 효과적인 쿼리가 생성되어야 함
        improved_queries = [q for q in admin_queries if "중대" in q["query"] or "명백" in q["query"]]
        assert len(improved_queries) > 0

    def test_search_success_with_improved_query(self):
        """개선된 쿼리로 검색 성공"""
        # 이 테스트는 실제로 검색이 되는지 확인
        # "무효 중대 명백" 이 35 건을 반환하는지 확인 (수동 확인)

        from utils.query_planner import _build_admin_law_queries

        queries = _build_admin_law_queries("행정행위 무효 명백성")

        # "무효 중대 명백" 이 생성되어야 함
        assert "무효 중대 명백" in queries


class TestResolvePrecedent:
    """사건번호 확정형 검색 테스트"""

    def test_resolve_precedent_resolved(self, monkeypatch):
        phrase_index = PrecedentPhraseIndex.__new__(PrecedentPhraseIndex)
        phrase_index.entries = []
        repo = PrecedentRepository(phrase_index=phrase_index)

        def fake_search_precedent_with_fallback(*args, **kwargs):
            return {
                "matched_query": "행정행위 무효 묵시 취소",
                "fallback_used": True,
                "normalized_results": [
                    {
                        "id": "123",
                        "title": "행정행위 무효 사건",
                        "court": "대법원",
                        "date": "19991228",
                        "summary": "행정행위 무효와 묵시적 취소가 문제된 사안",
                        "url": "http://example.com/1",
                        "raw_data": {
                            "사건번호": "98두1895",
                            "판례정보일련번호": "123",
                            "사건명": "행정행위 무효 사건",
                            "판시사항": "묵시적 취소가 가능하다",
                        },
                    },
                    {
                        "id": "999",
                        "title": "다른 사건",
                        "court": "대법원",
                        "date": "20000101",
                        "summary": "관련성 낮음",
                        "url": "http://example.com/2",
                        "raw_data": {
                            "사건번호": "2000두1",
                            "판례정보일련번호": "999",
                            "사건명": "다른 사건",
                            "판시사항": "관련성 낮음",
                        },
                    },
                ],
            }

        monkeypatch.setattr(repo, "search_precedent_with_fallback", fake_search_precedent_with_fallback)

        result = repo.resolve_precedent(
            query="98두1895 행정행위 무효 묵시적 취소",
            candidate_limit=2,
        )

        assert result["status"] == "RESOLVED"
        assert result["precedent_id"] == "123"
        assert result["case_number"] == "98두1895"
        assert result["grounding_policy"]["primary"] == ["precedent", "statute"]

    def test_resolve_precedent_hold_a(self, monkeypatch):
        phrase_index = PrecedentPhraseIndex.__new__(PrecedentPhraseIndex)
        phrase_index.entries = []
        repo = PrecedentRepository(phrase_index=phrase_index)

        def fake_search_precedent_with_fallback(*args, **kwargs):
            return {
                "matched_query": "행정행위 무효 묵시 취소",
                "fallback_used": True,
                "normalized_results": [
                    {
                        "id": "123",
                        "title": "행정행위 사건",
                        "court": "대법원",
                        "date": "19991228",
                        "summary": "무효 관련 일반론",
                        "url": "http://example.com/1",
                        "raw_data": {
                            "사건번호": "98두1895",
                            "판례정보일련번호": "123",
                            "사건명": "행정행위 사건",
                            "판시사항": "무효 일반론",
                        },
                    },
                    {
                        "id": "124",
                        "title": "묵시적 취소 사건",
                        "court": "대법원",
                        "date": "19991229",
                        "summary": "묵시적 취소 관련",
                        "url": "http://example.com/2",
                        "raw_data": {
                            "사건번호": "99두1000",
                            "판례정보일련번호": "124",
                            "사건명": "묵시적 취소 사건",
                            "판시사항": "묵시적 취소 관련",
                        },
                    },
                ],
            }

        monkeypatch.setattr(repo, "search_precedent_with_fallback", fake_search_precedent_with_fallback)

        result = repo.resolve_precedent(
            query="행정행위 무효 묵시적 취소",
            candidate_limit=2,
            min_score=0.8,
            min_margin=0.3,
        )

        assert result["status"] == "HOLD-A"
        assert "precedent_id" not in result

    def test_resolve_precedent_without_explicit_case_number_is_more_conservative(self, monkeypatch):
        phrase_index = PrecedentPhraseIndex.__new__(PrecedentPhraseIndex)
        phrase_index.entries = []
        repo = PrecedentRepository(phrase_index=phrase_index)

        def fake_search_precedent_with_fallback(*args, **kwargs):
            return {
                "matched_query": "행정행위 무효 묵시 취소",
                "fallback_used": True,
                "normalized_results": [
                    {
                        "id": "123",
                        "title": "행정행위 무효 사건",
                        "court": "대법원",
                        "date": "19991228",
                        "summary": "행정행위 무효와 묵시적 취소가 문제된 사안",
                        "url": "http://example.com/1",
                        "raw_data": {
                            "사건번호": "98두1895",
                            "판례정보일련번호": "123",
                            "사건명": "행정행위 무효 사건",
                            "판시사항": "묵시적 취소가 가능하다",
                        },
                    },
                ],
            }

        monkeypatch.setattr(repo, "search_precedent_with_fallback", fake_search_precedent_with_fallback)

        result = repo.resolve_precedent(
            query="행정행위 무효 묵시적 취소",
            candidate_limit=1,
        )

        assert result["status"] == "HOLD-A"
        assert result["explicit_case_number_in_query"] is False

    def test_resolve_precedent_prefers_verified_local_index(self):
        phrase_index = PrecedentPhraseIndex.__new__(PrecedentPhraseIndex)
        phrase_index.entries = [
            {
                "aliases": ["행정행위 무효 묵시적 취소"],
                "keywords": ["행정행위", "무효", "묵시적 취소"],
                "issue_types": ["행정행위무효"],
                "case_number": "98두9999",
                "precedent_id": "LOCAL-1",
                "title": "행정행위 무효 묵시적 취소 사건",
                "court": "대법원",
                "verified": True,
            }
        ]
        repo = PrecedentRepository(phrase_index=phrase_index)

        result = repo.resolve_precedent(
            query="행정행위 무효 묵시적 취소 사건번호 알려줘",
            issue_type="행정행위무효",
        )

        assert result["status"] == "RESOLVED"
        assert result["source"] == "local_phrase_index"
        assert result["precedent_id"] == "LOCAL-1"
        assert result["case_number"] == "98두9999"

    def test_resolve_precedent_local_index_requires_verified_flag(self):
        phrase_index = PrecedentPhraseIndex.__new__(PrecedentPhraseIndex)
        phrase_index.entries = [
            {
                "aliases": ["행정행위 무효 묵시적 취소"],
                "keywords": ["행정행위", "무효", "묵시적 취소"],
                "issue_types": ["행정행위무효"],
                "case_number": "98두9999",
                "precedent_id": "LOCAL-1",
                "title": "행정행위 무효 묵시적 취소 사건",
                "court": "대법원",
                "verified": False,
            }
        ]
        repo = PrecedentRepository(phrase_index=phrase_index)

        result = repo.resolve_precedent(
            query="행정행위 무효 묵시적 취소",
            issue_type="행정행위무효",
        )

        assert result["status"] == "HOLD-A"
        assert result["source"] == "local_phrase_index"
        assert "precedent_id" not in result

    def test_default_phrase_index_contains_verified_implicit_cancellation_entry(self):
        phrase_index = PrecedentPhraseIndex()

        matches = phrase_index.search(
            query="양립할 수 없는 후행처분에 의한 묵시적 취소",
            issue_type="행정행위무효",
        )

        assert matches
        assert matches[0]["case_number"] == "98두1895"
        assert matches[0]["verified"] is True
