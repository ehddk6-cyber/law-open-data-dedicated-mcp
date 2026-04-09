"""
Constitutional Decision Repository - 헌재결정 검색 및 조회 기능
"""
import requests
import json
from typing import Optional, List
from .base import BaseLawRepository, logger, LAW_API_SEARCH_URL, LAW_API_BASE_URL, search_cache, failure_cache
from .constitutional_decision_phrase_index import ConstitutionalDecisionPhraseIndex


class ConstitutionalDecisionRepository(BaseLawRepository):
    """헌재결정 검색 및 조회 관련 기능을 담당하는 Repository"""

    def __init__(self, phrase_index: Optional[ConstitutionalDecisionPhraseIndex] = None):
        self.phrase_index = phrase_index or ConstitutionalDecisionPhraseIndex()
    
    def search_constitutional_decision(
        self,
        query: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        arguments: Optional[dict] = None
    ) -> dict:
        """헌재결정을 검색합니다."""
        logger.debug("search_constitutional_decision called | query=%r page=%d per_page=%d", query, page, per_page)
        
        if per_page < 1:
            per_page = 1
        if per_page > 100:
            per_page = 100
        
        cache_key = ("constitutional_decision", query or "", page, per_page, date_from or "", date_to or "")
        
        if cache_key in search_cache:
            return search_cache[cache_key]
        if cache_key in failure_cache:
            return failure_cache[cache_key]
        
        try:
            params = {
                "target": "detc",
                "type": "JSON",
                "page": page,
                "display": per_page
            }
            
            if query:
                params["query"] = self.normalize_search_query(query)
            
            if date_from and date_to:
                params["detcYd"] = f"{date_from}~{date_to}"
            elif date_from:
                params["detcYd"] = f"{date_from}~{date_from}"
            elif date_to:
                params["detcYd"] = f"{date_to}~{date_to}"
            
            _, api_key_error = self.attach_api_key(params, arguments, LAW_API_SEARCH_URL)
            if api_key_error:
                return api_key_error
            
            response = requests.get(LAW_API_SEARCH_URL, params=params, timeout=10)
            
            invalid_response = self.validate_drf_response(response)
            if invalid_response:
                return invalid_response
            response.raise_for_status()
            
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                return {
                    "error": f"API 응답이 유효한 JSON 형식이 아닙니다: {str(e)}",
                    "query": query,
                    "api_url": response.url,
                    "recovery_guide": "API 응답 형식 오류입니다. API 서버 상태를 확인하거나 잠시 후 다시 시도하세요."
                }
            
            result = {
                "query": query,
                "page": page,
                "per_page": per_page,
                "total": 0,
                "decisions": [],
                "api_url": response.url
            }
            
            if isinstance(data, dict):
                if "DetcSearch" in data:
                    detc_search = data["DetcSearch"]
                    if isinstance(detc_search, dict):
                        total_raw = detc_search.get("totalCnt", 0)
                        try:
                            result["total"] = int(total_raw)
                        except (TypeError, ValueError):
                            result["total"] = 0
                        decisions = detc_search.get("detc", [])
                    else:
                        decisions = []
                elif "detc" in data:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    decisions = data.get("detc", [])
                else:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    decisions = data.get("detc", [])
                
                if not isinstance(decisions, list):
                    decisions = [decisions] if decisions else []
                
                result["decisions"] = decisions[:per_page]
            
            # total은 있는데 목록이 비어 있는 경우 메타 정보 추가
            if result["total"] and not result["decisions"]:
                result["note"] = "API 응답에서 totalCnt는 있으나 헌재결정 목록(detc)이 비어 있습니다. 국가법령정보센터 응답 구조를 확인하세요."
            
            search_cache[cache_key] = result
            return result
            
        except requests.exceptions.Timeout:
            error_result = {
                "error": "API 호출 타임아웃",
                "recovery_guide": "네트워크 응답 시간이 초과되었습니다. 잠시 후 다시 시도하거나, 인터넷 연결을 확인하세요."
            }
            failure_cache[cache_key] = error_result
            return error_result
        except requests.exceptions.RequestException as e:
            error_result = {
                "error": f"API 요청 실패: {str(e)}",
                "recovery_guide": "네트워크 오류입니다. 잠시 후 다시 시도하거나, 인터넷 연결을 확인하세요."
            }
            failure_cache[cache_key] = error_result
            return error_result
        except Exception as e:
            logger.exception("예상치 못한 오류")
            return {
                "error": f"예상치 못한 오류: {str(e)}",
                "recovery_guide": "시스템 오류가 발생했습니다. 서버 로그를 확인하거나 관리자에게 문의하세요."
            }
    
    def get_constitutional_decision(
        self,
        decision_id: str,
        arguments: Optional[dict] = None
    ) -> dict:
        """헌재결정 상세 정보를 조회합니다."""
        logger.debug("get_constitutional_decision called | decision_id=%r", decision_id)
        
        cache_key = ("constitutional_decision_detail", decision_id)
        
        if cache_key in search_cache:
            return search_cache[cache_key]
        if cache_key in failure_cache:
            return failure_cache[cache_key]
        
        try:
            params = {
                "target": "detc",
                "type": "JSON",
                "ID": decision_id
            }
            
            _, api_key_error = self.attach_api_key(params, arguments, LAW_API_BASE_URL)
            if api_key_error:
                return api_key_error
            
            response = requests.get(LAW_API_BASE_URL, params=params, timeout=10)
            
            invalid_response = self.validate_drf_response(response)
            if invalid_response:
                return invalid_response
            response.raise_for_status()
            
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                return {
                    "error": f"API 응답이 유효한 JSON 형식이 아닙니다: {str(e)}",
                    "decision_id": decision_id,
                    "api_url": response.url,
                    "recovery_guide": "API 응답 형식 오류입니다. API 서버 상태를 확인하거나 잠시 후 다시 시도하세요."
                }
            
            result = {
                "decision_id": decision_id,
                "decision": data,
                "api_url": response.url
            }
            
            search_cache[cache_key] = result
            return result
            
        except requests.exceptions.Timeout:
            error_result = {
                "error": "API 호출 타임아웃",
                "decision_id": decision_id,
                "recovery_guide": "네트워크 응답 시간이 초과되었습니다. 잠시 후 다시 시도하거나, 인터넷 연결을 확인하세요."
            }
            failure_cache[cache_key] = error_result
            return error_result
        except requests.exceptions.RequestException as e:
            error_result = {"error": f"API 요청 실패: {str(e)}", "decision_id": decision_id}
            failure_cache[cache_key] = error_result
            return error_result
        except Exception as e:
            logger.exception("예상치 못한 오류")
            return {
                "error": f"예상치 못한 오류: {str(e)}",
                "recovery_guide": "시스템 오류가 발생했습니다. 서버 로그를 확인하거나 관리자에게 문의하세요."
            }

    def resolve_constitutional_decision(
        self,
        query: str,
        issue_type: Optional[str] = None,
        must_include: Optional[List[str]] = None,
        candidate_limit: int = 5,
        min_score: float = 0.72,
        min_margin: float = 0.2,
        min_term_matches: int = 2,
    ) -> dict:
        """
        헌재결정 번호 확정형 검색.
        현재는 검증된 로컬 인덱스를 최우선으로 사용하며, 기준 미달 시 HOLD-A 를 반환합니다.
        """
        local_matches = self.phrase_index.search(
            query=query,
            issue_type=issue_type,
            must_include=must_include,
            limit=candidate_limit,
        )
        if not local_matches:
            return {
                "query": query,
                "status": "HOLD-A",
                "reason": "검증된 로컬 헌재결정 인덱스에서 일치 후보를 찾지 못했습니다.",
                "resolution_confidence": 0.0,
                "matched_term_count": 0,
                "candidates": [],
                "source": "local_constitutional_index",
                "grounding_policy": {
                    "primary": ["constitutional_decision", "constitution"],
                    "secondary": ["model_knowledge"],
                    "instruction": "정답 판단의 직접 근거는 헌재결정과 헌법 조문으로 제시하고, 모델 지식은 보충 설명에만 사용합니다.",
                    "unresolved_action": "status가 HOLD-A이면 결정번호를 단정하지 말고 [NEEDS_VERIFICATION]로 처리합니다.",
                },
            }

        top_local = local_matches[0]
        local_margin = round(top_local["score"] - (local_matches[1]["score"] if len(local_matches) > 1 else 0.0), 3)
        matched_term_count = len(top_local.get("matched_terms", []))
        local_resolved = (
            top_local.get("verified")
            and bool(top_local.get("decision_id"))
            and bool(top_local.get("decision_number"))
            and top_local["score"] >= min_score
            and local_margin >= min_margin
            and matched_term_count >= min_term_matches
        )

        result = {
            "query": query,
            "status": "RESOLVED" if local_resolved else "HOLD-A",
            "reason": (
                "검증된 로컬 헌재결정 인덱스에서 결정번호를 확정했습니다."
                if local_resolved
                else "로컬 헌재결정 인덱스 후보는 있으나 점수, 격차, 또는 검증 기준이 부족합니다."
            ),
            "resolution_confidence": top_local["score"],
            "score_margin": local_margin,
            "matched_term_count": matched_term_count,
            "thresholds": {
                "min_score": min_score,
                "min_margin": min_margin,
                "min_term_matches": min_term_matches,
            },
            "issue_type": issue_type,
            "candidates": local_matches,
            "best_candidate": top_local,
            "source": "local_constitutional_index",
            "grounding_policy": {
                "primary": ["constitutional_decision", "constitution"],
                "secondary": ["model_knowledge"],
                "instruction": "정답 판단의 직접 근거는 헌재결정과 헌법 조문으로 제시하고, 모델 지식은 보충 설명에만 사용합니다.",
                "unresolved_action": "status가 HOLD-A이면 결정번호를 단정하지 말고 [NEEDS_VERIFICATION]로 처리합니다.",
            },
        }
        if local_resolved:
            result["decision_id"] = top_local.get("decision_id")
            result["decision_number"] = top_local.get("decision_number")
        return result

