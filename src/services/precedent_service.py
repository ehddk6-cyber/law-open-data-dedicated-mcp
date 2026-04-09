"""
Precedent Service - 판례 관련 비즈니스 로직
"""
import asyncio
from typing import Optional, List
from ..repositories.precedent_repository import PrecedentRepository
from ..models import SearchPrecedentRequest, GetPrecedentRequest, ResolvePrecedentRequest
from ..core.error_handler import convert_to_error_dict, handle_api_errors
from ..core.exceptions import ValidationError


class PrecedentService:
    """판례 관련 비즈니스 로직을 처리하는 Service"""

    def __init__(self, repository: Optional[PrecedentRepository] = None):
        self.repository = repository or PrecedentRepository()

    @staticmethod
    def _infer_issue_type(query: Optional[str]) -> Optional[str]:
        if not query:
            return None
        # 헌법·행정법 키워드
        if any(keyword in query for keyword in ["무효", "명백", "중대", "하자", "취소"]):
            return "행정행위무효"
        if any(keyword in query for keyword in ["원고적격", "피고적격", "소송요건"]):
            return "소송요건"
        if any(keyword in query for keyword in ["처분성", "공권력성"]):
            return "처분성"
        if any(keyword in query for keyword in ["재량", "남용", "일탈"]):
            return "재량권남용"
        if any(keyword in query for keyword in ["정보공개", "비공개"]):
            return "정보공개"
        if any(keyword in query for keyword in ["개인정보", "유출"]):
            return "개인정보"
        # 근로자성 관련
        if any(keyword in query for keyword in ["근로자성", "프리랜서", "사용종속관계", "지휘감독"]):
            return "근로자성"
        if any(keyword in query for keyword in ["부당해고", "해고", "계약해지"]):
            return "부당해고"
        if any(keyword in query for keyword in ["임금체불", "퇴직금", "임금"]):
            return "임금체불"
        if any(keyword in query for keyword in ["재산분할", "이혼"]):
            return "재산분할"
        return None

    @convert_to_error_dict
    @handle_api_errors
    async def search_precedent(self, req: SearchPrecedentRequest, arguments: Optional[dict] = None) -> dict:
        """판례 검색 (항상 fallback 사용)"""
        if arguments is None:
            arguments = {}

        issue_type = req.issue_type or self._infer_issue_type(req.query)
        result = await self.search_precedent_with_fallback(
            req, arguments, issue_type, req.must_include
        )

        if (not result.get("precedents")) and issue_type:
            direct_issue_req = SearchPrecedentRequest(
                query=issue_type,
                page=req.page,
                per_page=req.per_page,
                court=req.court,
                date_from=req.date_from,
                date_to=req.date_to,
                use_fallback=False,
            )
            direct_issue_result = await asyncio.to_thread(
                self.repository.search_precedent,
                direct_issue_req.query,
                direct_issue_req.page,
                direct_issue_req.per_page,
                direct_issue_req.court,
                direct_issue_req.date_from,
                direct_issue_req.date_to,
                arguments
            )
            if direct_issue_result.get("precedents"):
                return direct_issue_result
        return result

    @convert_to_error_dict
    @handle_api_errors
    async def search_precedent_with_fallback(
        self,
        req: SearchPrecedentRequest,
        arguments: Optional[dict] = None,
        issue_type: Optional[str] = None,
        must_include: Optional[List[str]] = None
    ) -> dict:
        """판례 검색 (다단계 fallback 전략 사용)"""
        if arguments is None:
            arguments = {}
        return await asyncio.to_thread(
            self.repository.search_precedent_with_fallback,
            req.query,
            req.page,
            req.per_page,
            req.court,
            req.date_from,
            req.date_to,
            arguments,
            issue_type,
            must_include
        )

    @convert_to_error_dict
    @handle_api_errors
    async def get_precedent(self, req: GetPrecedentRequest, arguments: Optional[dict] = None) -> dict:
        """판례 조회"""
        if arguments is None:
            arguments = {}
        if not req.precedent_id and not req.case_number:
            raise ValidationError(
                "precedent_id 또는 case_number 중 하나는 필수입니다.",
                recovery_guide="판례 일련번호 (precedent_id) 또는 사건번호 (case_number) 중 하나를 입력해주세요."
            )
        return await asyncio.to_thread(
            self.repository.get_precedent,
            req.precedent_id,
            req.case_number,
            arguments
        )

    @convert_to_error_dict
    @handle_api_errors
    async def resolve_precedent(self, req: ResolvePrecedentRequest, arguments: Optional[dict] = None) -> dict:
        """사건번호/판례번호 확정형 검색"""
        if arguments is None:
            arguments = {}
        issue_type = req.issue_type or self._infer_issue_type(req.query)
        return await asyncio.to_thread(
            self.repository.resolve_precedent,
            req.query,
            req.court,
            req.date_from,
            req.date_to,
            arguments,
            issue_type,
            req.must_include,
            req.candidate_limit,
            req.min_score,
            req.min_margin,
            req.min_term_matches,
        )
