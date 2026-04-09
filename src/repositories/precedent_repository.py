"""
Precedent Repository - 판례 검색 및 조회 기능
"""
import re
import requests
import json
from typing import Optional, List, Dict, Tuple
from .base import BaseLawRepository, logger, LAW_API_SEARCH_URL, LAW_API_BASE_URL, search_cache, failure_cache
from .precedent_phrase_index import PrecedentPhraseIndex
from ..utils.query_planner import extract_keywords, expand_synonyms, build_query_set, expand_date_range_stepwise
from ..utils.result_normalizer import normalize_search_response
from ..utils.retry_policy import RetryPolicy, ResultQuality
from ..utils.domain_classifier import get_domain_classifier
from ..utils.reranker import get_reranker
from ..utils.evidence_builder import get_evidence_builder
from ..utils.query_telemetry import get_telemetry
from ..utils.query_judge import get_query_judge
from ..utils.axis_query_builder import get_axis_query_builder
from ..core.exceptions import APIInvalidResponseError, APIRequestError, APITimeoutError, APINotFoundError, ValidationError


class PrecedentRepository(BaseLawRepository):
    """판례 검색 및 조회 관련 기능을 담당하는 Repository"""

    def __init__(self, phrase_index: Optional[PrecedentPhraseIndex] = None):
        self.phrase_index = phrase_index or PrecedentPhraseIndex()

    @staticmethod
    def _cache_error(cache_key, error):
        failure_cache[cache_key] = error.to_dict()
        raise error

    @staticmethod
    def _normalize_case_number(value: Optional[str]) -> str:
        return re.sub(r"\s+", "", value or "").lower()

    @classmethod
    def _contains_explicit_case_number(cls, text: Optional[str]) -> bool:
        normalized = cls._normalize_case_number(text)
        return bool(re.search(r"\d{2,4}[가-힣]{1,3}\d{1,8}", normalized))

    @classmethod
    def _extract_match_terms(cls, query: Optional[str], issue_type: Optional[str], must_include: Optional[List[str]]) -> List[str]:
        terms = extract_keywords(query or "")
        if issue_type:
            terms.extend(extract_keywords(issue_type))
        if must_include:
            terms.extend(must_include)
        seen = set()
        deduped = []
        for term in terms:
            norm = cls._normalize_case_number(term)
            if norm and norm not in seen:
                seen.add(norm)
                deduped.append(term)
        return deduped[:8]

    @classmethod
    def _score_precedent_candidate(cls, candidate: Dict, match_terms: List[str], query: str) -> Dict:
        raw = candidate.get("raw_data", {}) if isinstance(candidate.get("raw_data"), dict) else {}
        title = (candidate.get("title") or raw.get("사건명") or "").strip()
        summary = (candidate.get("summary") or raw.get("판시사항") or raw.get("판결요지") or "").strip()
        case_number = raw.get("case_number") or raw.get("사건번호") or ""
        text = f"{title} {summary} {case_number}".lower()
        query_norm = cls._normalize_case_number(query)

        matched_terms = []
        score = 0.0

        if case_number and cls._normalize_case_number(case_number) in query_norm:
            score += 0.5
            matched_terms.append(case_number)

        for term in match_terms:
            norm_term = cls._normalize_case_number(term)
            if not norm_term:
                continue
            if norm_term in text:
                matched_terms.append(term)
                if norm_term == cls._normalize_case_number(case_number):
                    score += 0.25
                elif len(norm_term) >= 4:
                    score += 0.14
                else:
                    score += 0.08

        if title and query and title.lower() in query.lower():
            score += 0.15

        coverage = len(set(matched_terms)) / max(len(match_terms), 1)
        score = min(1.0, score + (coverage * 0.2))

        return {
            "precedent_id": candidate.get("id") or raw.get("판례정보일련번호") or raw.get("id"),
            "case_number": case_number or None,
            "title": title,
            "court": candidate.get("court") or raw.get("법원명"),
            "date": candidate.get("date") or raw.get("선고일자"),
            "summary": summary[:300] if summary else None,
            "score": round(score, 3),
            "matched_terms": sorted(set(matched_terms)),
            "url": candidate.get("url"),
        }
    
    def search_precedent(
        self,
        query: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        court: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        arguments: Optional[dict] = None
    ) -> dict:
        """
        판례를 검색합니다.
        
        Args:
            query: 검색어 (판례명 또는 키워드)
            page: 페이지 번호 (기본값: 1)
            per_page: 페이지당 결과 수 (기본값: 20, 최대: 100)
            court: 법원 종류 (대법원:400201, 하위법원:400202)
            date_from: 시작일자 (YYYYMMDD)
            date_to: 종료일자 (YYYYMMDD)
            arguments: 추가 인자 (API 키 등)
            
        Returns:
            검색 결과 딕셔너리 또는 {"error": "error message"}
        """
        logger.debug("search_precedent called | query=%r page=%d per_page=%d", query, page, per_page)
        
        if per_page < 1:
            per_page = 1
        if per_page > 100:
            per_page = 100
        
        cache_key = ("precedent", query or "", page, per_page, court or "", date_from or "", date_to or "")
        
        if cache_key in search_cache:
            logger.debug("Cache hit for precedent search")
            return search_cache[cache_key]
        
        if cache_key in failure_cache:
            logger.debug("Failure cache hit, skipping")
            return failure_cache[cache_key]
        
        try:
            params = {
                "target": "prec",
                "type": "JSON",
                "page": page,
                "display": per_page
            }
            
            if query:
                params["query"] = self.normalize_search_query(query)
            
            if court:
                params["org"] = court
            
            if date_from and date_to:
                params["prncYd"] = f"{date_from}~{date_to}"
            elif date_from:
                params["prncYd"] = f"{date_from}~{date_from}"
            elif date_to:
                params["prncYd"] = f"{date_to}~{date_to}"
            
            _, api_key_error = self.attach_api_key(params, arguments, LAW_API_SEARCH_URL)
            self.raise_for_error_result(api_key_error)
            
            response = requests.get(LAW_API_SEARCH_URL, params=params, timeout=10)
            
            invalid_response = self.validate_drf_response(response)
            self.raise_for_error_result(invalid_response)
            response.raise_for_status()
            
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                error_msg = f"API 응답이 유효한 JSON 형식이 아닙니다: {str(e)}"
                logger.error("Invalid JSON response | error=%s", str(e))
                raise APIInvalidResponseError(
                    error_msg,
                    extra={"query": query, "api_url": response.url, "raw_response": response.text[:500]}
                )
            
            result = {
                "query": query,
                "page": page,
                "per_page": per_page,
                "total": 0,
                "precedents": [],
                "api_url": response.url
            }
            
            # JSON 구조 파싱
            if isinstance(data, dict):
                if "PrecSearch" in data:
                    prec_search = data["PrecSearch"]
                    if isinstance(prec_search, dict):
                        total_raw = prec_search.get("totalCnt", 0)
                        try:
                            result["total"] = int(total_raw)
                        except (TypeError, ValueError):
                            result["total"] = 0
                        precedents = prec_search.get("prec", [])
                    else:
                        precedents = []
                elif "prec" in data:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    precedents = data.get("prec", [])
                else:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    precedents = data.get("prec", [])
                
                if not isinstance(precedents, list):
                    precedents = [precedents] if precedents else []
                
                result["precedents"] = precedents[:per_page]
            
            if result["total"] == 0:
                result["message"] = "검색 결과가 없습니다."
            elif result["total"] and not result["precedents"]:
                # total은 있는데 목록이 비어 있는 경우, 디버깅용 메타 정보 추가
                result["note"] = "API 응답에서 totalCnt는 있으나 개별 판례 목록(prec)이 비어 있습니다. 국가법령정보센터 응답 구조를 확인하세요."
            
            search_cache[cache_key] = result
            logger.debug("API call successful for precedent search | total=%d", result["total"])
            
            return result
            
        except requests.exceptions.Timeout as e:
            error_msg = "API 호출 타임아웃"
            logger.error(error_msg)
            self._cache_error(cache_key, APITimeoutError(error_msg))
        except requests.exceptions.RequestException as e:
            error_msg = f"API 요청 실패: {str(e)}"
            logger.error(error_msg)
            self._cache_error(cache_key, APIRequestError(error_msg))
        except Exception as e:
            error_msg = f"예상치 못한 오류: {str(e)}"
            logger.exception(error_msg)
            raise APIRequestError(error_msg) from e
    
    def _search_precedent_internal(
        self,
        query: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        court: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        arguments: Optional[dict] = None
    ) -> dict:
        """
        내부 검색 메서드 (캐시 체크 없이 직접 API 호출)
        """
        try:
            params = {
                "target": "prec",
                "type": "JSON",
                "page": page,
                "display": per_page
            }
            
            if query:
                params["query"] = self.normalize_search_query(query)
            
            if court:
                params["org"] = court
            
            if date_from and date_to:
                params["prncYd"] = f"{date_from}~{date_to}"
            elif date_from:
                params["prncYd"] = f"{date_from}~{date_from}"
            elif date_to:
                params["prncYd"] = f"{date_to}~{date_to}"
            
            _, api_key_error = self.attach_api_key(params, arguments, LAW_API_SEARCH_URL)
            self.raise_for_error_result(api_key_error)
            
            response = requests.get(LAW_API_SEARCH_URL, params=params, timeout=10)
            
            invalid_response = self.validate_drf_response(response)
            self.raise_for_error_result(invalid_response)
            response.raise_for_status()
            
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                raise APIInvalidResponseError(
                    f"API 응답이 유효한 JSON 형식이 아닙니다: {str(e)}",
                    extra={"query": query, "api_url": response.url}
                )
            
            result = {
                "query": query,
                "page": page,
                "per_page": per_page,
                "total": 0,
                "precedents": [],
                "api_url": response.url
            }
            
            # JSON 구조 파싱
            if isinstance(data, dict):
                if "PrecSearch" in data:
                    prec_search = data["PrecSearch"]
                    if isinstance(prec_search, dict):
                        total_raw = prec_search.get("totalCnt", 0)
                        try:
                            result["total"] = int(total_raw)
                        except (TypeError, ValueError):
                            result["total"] = 0
                        precedents = prec_search.get("prec", [])
                    else:
                        precedents = []
                elif "prec" in data:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    precedents = data.get("prec", [])
                else:
                    total_raw = data.get("totalCnt", 0)
                    try:
                        result["total"] = int(total_raw)
                    except (TypeError, ValueError):
                        result["total"] = 0
                    precedents = data.get("prec", [])
                
                if not isinstance(precedents, list):
                    precedents = [precedents] if precedents else []
                
                result["precedents"] = precedents[:per_page]
            
            return result
            
        except requests.exceptions.Timeout as e:
            raise APITimeoutError("API 호출 타임아웃", extra={"query": query}) from e
        except requests.exceptions.RequestException as e:
            raise APIRequestError(f"API 요청 실패: {str(e)}", extra={"query": query}) from e
        except Exception as e:
            raise APIRequestError(f"예상치 못한 오류: {str(e)}", extra={"query": query}) from e
    
    def search_precedent_with_fallback(
        self,
        query: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        court: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        arguments: Optional[dict] = None,
        issue_type: Optional[str] = None,
        must_include: Optional[List[str]] = None
    ) -> dict:
        """
        다단계 fallback 전략을 사용한 판례 검색
        
        Step A: 원본 쿼리 (기본 날짜 범위: 5년)
        Step B: 키워드 추출 + 동의어 확장
        Step C: 날짜 범위 확장 (5년 → 10년 → 전체)
        Step D: 부분일치 (키워드만)
        
        Returns:
            검색 결과 + attempts 정보 포함
        """
        attempts: List[Dict] = []
        best_result: Optional[dict] = None
        query_plan: List[Dict] = []
        
        # 기본 날짜 범위 설정 (5년)
        if not date_from and not date_to:
            from ..utils.query_planner import calculate_date_range
            date_from, date_to = calculate_date_range(5)
        
        original_query = query
        original_date_from = date_from
        original_date_to = date_to
        
        # 쿼리 세트 생성
        if query:
            query_plan = build_query_set(
                query,
                issue_type=issue_type,
                must_include=must_include
            )
        else:
            query_plan = [{"query": query, "strategy": "original", "priority": 1}]
        
        # Step A: 원본 쿼리로 검색 (5년 범위)
        if query:
            logger.debug("Step A: Original query | query=%r date_from=%r date_to=%r", 
                        query, date_from, date_to)
            result = self._search_precedent_internal(
                query, page, per_page, court, date_from, date_to, arguments
            )
            attempts.append({
                "step": "A",
                "query": query,
                "date_from": date_from,
                "date_to": date_to,
                "strategy": "original",
                "total": result.get("total", 0),
                "success": result.get("total", 0) > 0 and "error" not in result
            })
            
            if result.get("total", 0) > 0 and "error" not in result:
                best_result = result
                logger.debug("Step A succeeded | total=%d", result.get("total", 0))
                
                # Retry Policy로 품질 평가
                retry_policy = RetryPolicy()
                quality = retry_policy.evaluate_quality(
                    result.get("total", 0),
                    result.get("precedents", []),
                    query,
                    must_include
                )
                
                # 품질이 좋으면 바로 반환 (정규화/재랭킹 적용)
                if quality in [ResultQuality.EXCELLENT, ResultQuality.GOOD]:
                    return self._finalize_result(
                        best_result, query_plan, attempts, original_query,
                        issue_type, must_include, False
                    )
                # 품질이 낮으면 계속 fallback 진행
        
        # Step B: 쿼리 세트로 검색 (동의어 확장)
        for q_plan in query_plan[:5]:  # 상위 5개만 시도
            q = q_plan.get("query")
            if not q or q == original_query:
                continue
            
            logger.debug("Step B: Query set | query=%r strategy=%s", 
                        q, q_plan.get("strategy"))
            result = self._search_precedent_internal(
                q, page, per_page, court, date_from, date_to, arguments
            )
            attempts.append({
                "step": "B",
                "query": q,
                "date_from": date_from,
                "date_to": date_to,
                "strategy": q_plan.get("strategy", "unknown"),
                "total": result.get("total", 0),
                "success": result.get("total", 0) > 0 and "error" not in result
            })
            
            if result.get("total", 0) > 0 and "error" not in result:
                if not best_result or result.get("total", 0) > best_result.get("total", 0):
                    best_result = result
                    logger.debug("Step B succeeded | query=%r total=%d", q, result.get("total", 0))
        
        if best_result:
            return {
                **best_result,
                "query_plan": query_plan,
                "attempts": attempts,
                "best_result": best_result,
                "fallback_used": True
            }
        
        # Step C: 날짜 범위 확장 (5년 → 10년 → 전체)
        for step in [1, 2, 3]:  # 1=10년, 2=전체
            expanded_from, expanded_to = expand_date_range_stepwise(
                date_from, date_to, step
            )
            
            if expanded_from == date_from and expanded_to == date_to:
                continue  # 변화 없으면 스킵
            
            logger.debug("Step C: Date expansion | step=%d date_from=%r date_to=%r", 
                        step, expanded_from, expanded_to)
            
            # 원본 쿼리로 다시 시도
            if original_query:
                result = self._search_precedent_internal(
                    original_query, page, per_page, court, expanded_from, expanded_to, arguments
                )
                attempts.append({
                    "step": "C",
                    "query": original_query,
                    "date_from": expanded_from,
                    "date_to": expanded_to,
                    "strategy": f"date_expansion_step_{step}",
                    "total": result.get("total", 0),
                    "success": result.get("total", 0) > 0 and "error" not in result
                })
                
                if result.get("total", 0) > 0 and "error" not in result:
                    if not best_result or result.get("total", 0) > best_result.get("total", 0):
                        best_result = result
                        logger.debug("Step C succeeded | step=%d total=%d", step, result.get("total", 0))
                        break
        
        if best_result:
            return {
                **best_result,
                "query_plan": query_plan,
                "attempts": attempts,
                "best_result": best_result,
                "fallback_used": True
            }
        
        # Step D: 키워드만 추출해서 최소 1개라도 반환 시도
        if original_query:
            keywords = extract_keywords(original_query)
            if keywords:
                fallback_queries = []
                keyword_query = " ".join(keywords[:3])  # 상위 3개만
                fallback_queries.append((keyword_query, "keyword_only"))

                # 긴 문구보다 단일 법리 키워드가 더 잘 잡히는 경우가 많아 개별 키워드도 시도
                for keyword in sorted(set(keywords), key=len, reverse=True):
                    fallback_queries.append((keyword, "single_keyword"))

                for fallback_query, strategy in fallback_queries:
                    logger.debug("Step D: %s | query=%r", strategy, fallback_query)

                    result = self._search_precedent_internal(
                        fallback_query, page, per_page, court, None, None, arguments  # 날짜 제한 없음
                    )
                    attempts.append({
                        "step": "D",
                        "query": fallback_query,
                        "date_from": None,
                        "date_to": None,
                        "strategy": strategy,
                        "total": result.get("total", 0),
                        "success": result.get("total", 0) > 0 and "error" not in result
                    })

                    if result.get("total", 0) > 0 and "error" not in result:
                        best_result = result
                        logger.debug("Step D succeeded | query=%r total=%d", fallback_query, result.get("total", 0))
                        break
        
        # 최종 결과 반환 (0개여도 attempts 정보 포함)
        if best_result:
            return self._finalize_result(
                best_result, query_plan, attempts, original_query,
                issue_type, must_include, True
            )
        else:
            # 모든 시도 실패
            return {
                "query": original_query,
                "page": page,
                "per_page": per_page,
                "total": 0,
                "precedents": [],
                "normalized_results": [],
                "query_plan": query_plan,
                "attempts": attempts,
                "best_result": None,
                "fallback_used": True,
                "message": "모든 검색 시도가 실패했습니다."
            }
    
    def _finalize_result(
        self,
        best_result: dict,
        query_plan: List[Dict],
        attempts: List[Dict],
        original_query: Optional[str],
        issue_type: Optional[str],
        must_include: Optional[List[str]],
        fallback_used: bool
    ) -> dict:
        """
        최종 결과 정규화 및 후처리
        
        - Domain Classifier로 이슈 분류
        - Reranker로 재랭킹
        - Evidence Builder로 근거 추출
        - Result Normalizer로 정규화
        """
        # Domain Classifier로 이슈 분류
        domain_classifier = get_domain_classifier()
        classified_domains = []
        if original_query:
            classified_domains = domain_classifier.classify(original_query, max_domains=2)
            if classified_domains:
                primary_domain = classified_domains[0][0]
                if not issue_type:
                    issue_type = primary_domain
                    # 도메인 기반 must_include 추가
                    domain_must_include = domain_classifier.get_must_include_for_domain(primary_domain)
                    if domain_must_include:
                        must_include = (must_include or []) + domain_must_include
        
        # 법리축/사실축 키워드 추출 (Query Judge와 최종 결과에 사용)
        axis_builder = get_axis_query_builder()
        axis_queries = None
        legal_axis = []
        fact_axis = []
        if original_query:
            axis_queries = axis_builder.build_axis_queries(original_query, issue_type)
            legal_axis = axis_queries.get("legal_axis", [])
            fact_axis = axis_queries.get("fact_axis", [])
        
        # Query Judge로 결과 적합도 평가
        query_judge = get_query_judge()
        precedents = best_result.get("precedents", [])
        judge_result = None
        if precedents and original_query:
            
            judge_result = query_judge.evaluate_results(
                original_query,
                issue_type,
                precedents[:10],  # 상위 10개만 평가
                legal_axis_keywords=legal_axis,
                fact_axis_keywords=fact_axis
            )
            
            # 적합도가 낮으면 재검색 제안
            if judge_result.get("relevance_score", 0) < 0.4:
                next_plan = judge_result.get("next_plan", {})
                if next_plan.get("action") == "strengthen_query" or next_plan.get("action") == "adjust_query":
                    # 쿼리 정제 시도
                    refined = axis_builder.refine_query_by_axis(
                        legal_axis,
                        fact_axis,
                        judge_result.get("missing_aspects", [])
                    )
                    if refined:
                        # 정제된 쿼리로 재검색 (간단한 버전)
                        logger.debug("Query Judge suggests refinement | refined_queries=%r", refined)
        
        # Reranker로 재랭킹 (BM25 사용)
        reranker = get_reranker()
        if precedents:
            reranked = reranker.rerank(
                precedents,
                original_query or "",
                issue_type=issue_type,
                must_include=must_include,
                method="bm25"  # BM25 사용
            )
            best_result["precedents"] = reranked
        
        # Evidence Builder로 근거 추출
        evidence_builder = get_evidence_builder()
        evidence_summary = evidence_builder.build_evidence_summary(
            best_result.get("precedents", [])[:5],  # 상위 5개만
            issue_type=issue_type,
            query=original_query,
            max_evidences=5
        )
        
        # Result Normalizer로 정규화
        normalized_response = normalize_search_response(best_result, result_type="precedent")
        
        # Telemetry 로깅
        telemetry = get_telemetry()
        telemetry.log_query(
            query=original_query or "",
            total=best_result.get("total", 0),
            attempts=len(attempts),
            fallback_used=fallback_used,
            issue_type=issue_type,
            classified_domains=[d[0] for d in classified_domains]
        )
        
        # Query Judge 결과 포함
        judge_info = None
        if judge_result:
            judge_info = {
                "relevance_score": judge_result.get("relevance_score"),
                "missing_aspects": judge_result.get("missing_aspects"),
                "next_plan": judge_result.get("next_plan")
            }
        
        return {
            **normalized_response,
            "original_query": original_query,
            "matched_query": best_result.get("query"),
            "query_plan": query_plan,
            "attempts": attempts,
            "best_result": best_result,
            "fallback_used": fallback_used,
            "issue_type": issue_type,
            "classified_domains": [d[0] for d in classified_domains],
            "evidence_summary": evidence_summary,
            "query_judge": judge_info,
            "axis_queries": axis_queries if axis_queries else None
        }
    
    def get_precedent(
        self,
        precedent_id: Optional[str] = None,
        case_number: Optional[str] = None,
        arguments: Optional[dict] = None
    ) -> dict:
        """
        판례 상세 정보를 조회합니다.
        
        Args:
            precedent_id: 판례 일련번호
            case_number: 사건번호 (precedent_id와 둘 중 하나는 필수)
            arguments: 추가 인자 (API 키 등)
            
        Returns:
            판례 상세 정보 딕셔너리 또는 {"error": "error message"}
        """
        logger.debug("get_precedent called | precedent_id=%r case_number=%r", precedent_id, case_number)
        
        if not precedent_id and not case_number:
            raise ValidationError(
                "precedent_id 또는 case_number 중 하나는 필수입니다.",
                recovery_guide="판례 일련번호(precedent_id) 또는 사건번호(case_number) 중 하나를 입력해주세요."
            )
        
        # case_number로 검색해서 precedent_id 찾기
        if case_number and not precedent_id:
            search_result = self.search_precedent(query=case_number, per_page=1, arguments=arguments)
            self.raise_for_error_result(search_result)
            
            precedents = search_result.get("precedents", [])
            if precedents and isinstance(precedents[0], dict):
                # 사건번호로 매칭
                for prec in precedents:
                    if prec.get("사건번호") == case_number or prec.get("사건번호", "").endswith(case_number):
                        precedent_id = (prec.get("판례정보일련번호") or 
                                       prec.get("일련번호") or
                                       prec.get("id"))
                        break
                
                if not precedent_id and precedents:
                    # 첫 번째 결과 사용
                    precedent_id = (precedents[0].get("판례정보일련번호") or 
                                   precedents[0].get("일련번호") or
                                   precedents[0].get("id"))
            
            if not precedent_id:
                raise APINotFoundError("판례 ID를 찾을 수 없습니다.", extra={"case_number": case_number})
        
        cache_key = ("precedent_detail", precedent_id)
        
        if cache_key in search_cache:
            logger.debug("Cache hit for precedent detail")
            return search_cache[cache_key]
        
        if cache_key in failure_cache:
            logger.debug("Failure cache hit, skipping")
            return failure_cache[cache_key]
        
        try:
            params = {
                "target": "prec",
                "type": "JSON",
                "ID": precedent_id
            }
            
            _, api_key_error = self.attach_api_key(params, arguments, LAW_API_BASE_URL)
            self.raise_for_error_result(api_key_error)
            
            response = requests.get(LAW_API_BASE_URL, params=params, timeout=10)
            
            invalid_response = self.validate_drf_response(response)
            self.raise_for_error_result(invalid_response)
            response.raise_for_status()
            
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                error_msg = f"API 응답이 유효한 JSON 형식이 아닙니다: {str(e)}"
                logger.error("Invalid JSON response | error=%s", str(e))
                raise APIInvalidResponseError(
                    error_msg,
                    extra={"precedent_id": precedent_id, "api_url": response.url}
                )
            
            result = {
                "precedent_id": precedent_id,
                "precedent": data,
                "api_url": response.url
            }
            
            search_cache[cache_key] = result
            logger.debug("API call successful for precedent detail")
            
            return result
            
        except requests.exceptions.Timeout as e:
            error_msg = "API 호출 타임아웃"
            logger.error(error_msg)
            self._cache_error(cache_key, APITimeoutError(error_msg, extra={"precedent_id": precedent_id}))
        except requests.exceptions.RequestException as e:
            error_msg = f"API 요청 실패: {str(e)}"
            logger.error(error_msg)
            self._cache_error(cache_key, APIRequestError(error_msg, extra={"precedent_id": precedent_id}))
        except Exception as e:
            error_msg = f"예상치 못한 오류: {str(e)}"
            logger.exception(error_msg)
            raise APIRequestError(error_msg) from e

    def resolve_precedent(
        self,
        query: str,
        court: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        arguments: Optional[dict] = None,
        issue_type: Optional[str] = None,
        must_include: Optional[List[str]] = None,
        candidate_limit: int = 5,
        min_score: float = 0.72,
        min_margin: float = 0.2,
        min_term_matches: int = 2,
    ) -> dict:
        """
        후보 수집이 아니라 사건번호/판례번호 확정 여부를 판단하는 검색.
        점수가 낮거나 후보 간 격차가 작으면 HOLD-A 를 반환합니다.
        """
        local_matches = self.phrase_index.search(
            query=query,
            issue_type=issue_type,
            must_include=must_include,
            limit=candidate_limit,
        )
        if local_matches:
            top_local = local_matches[0]
            local_margin = round(top_local["score"] - (local_matches[1]["score"] if len(local_matches) > 1 else 0.0), 3)
            local_resolved = (
                top_local.get("verified")
                and bool(top_local.get("precedent_id"))
                and bool(top_local.get("case_number"))
                and top_local["score"] >= 0.9
                and local_margin >= 0.2
            )
            local_result = {
                "query": query,
                "status": "RESOLVED" if local_resolved else "HOLD-A",
                "reason": (
                    "검증된 로컬 판례 인덱스에서 사건번호를 확정했습니다."
                    if local_resolved
                    else "로컬 판례 인덱스 후보는 있으나, 검증 플래그 또는 점수 기준이 부족합니다."
                ),
                "resolution_confidence": top_local["score"],
                "score_margin": local_margin,
                "explicit_case_number_in_query": self._contains_explicit_case_number(query),
                "matched_term_count": len(top_local.get("matched_terms", [])),
                "thresholds": {
                    "min_score": 0.9,
                    "min_margin": 0.2,
                    "min_term_matches": 1,
                },
                "matched_query": query,
                "fallback_used": False,
                "issue_type": issue_type,
                "candidates": local_matches,
                "best_candidate": top_local,
                "grounding_policy": {
                    "primary": ["precedent", "statute"],
                    "secondary": ["model_knowledge"],
                    "instruction": "정답 판단의 직접 근거는 판례와 법령으로 제시하고, 모델 지식은 보충 설명에만 사용합니다.",
                    "unresolved_action": "status가 HOLD-A이면 사건번호를 단정하지 말고 [NEEDS_VERIFICATION]로 처리합니다.",
                    "local_index_rule": "로컬 인덱스에는 검증된 매핑만 추가합니다.",
                },
                "source": "local_phrase_index",
            }
            if local_resolved:
                local_result["precedent_id"] = top_local.get("precedent_id")
                local_result["case_number"] = top_local.get("case_number")
            return local_result

        search_result = self.search_precedent_with_fallback(
            query=query,
            page=1,
            per_page=max(candidate_limit, 5),
            court=court,
            date_from=date_from,
            date_to=date_to,
            arguments=arguments,
            issue_type=issue_type,
            must_include=must_include,
        )
        self.raise_for_error_result(search_result)

        normalized = search_result.get("normalized_results", [])
        if not normalized:
            return {
                "query": query,
                "status": "HOLD-A",
                "reason": "검색 결과에서 판례 후보를 확보하지 못했습니다.",
                "resolution_confidence": 0.0,
                "candidates": [],
                "matched_query": search_result.get("matched_query"),
                "fallback_used": search_result.get("fallback_used", False),
            }

        match_terms = self._extract_match_terms(query, issue_type, must_include)
        scored = [
            self._score_precedent_candidate(candidate, match_terms, query)
            for candidate in normalized[:candidate_limit]
        ]
        scored.sort(key=lambda item: item["score"], reverse=True)

        top = scored[0]
        second_score = scored[1]["score"] if len(scored) > 1 else 0.0
        margin = round(top["score"] - second_score, 3)
        explicit_case_number = self._contains_explicit_case_number(query)
        matched_term_count = len(top.get("matched_terms", []))
        strict_score_threshold = min_score if explicit_case_number else max(min_score, 0.9)
        strict_term_threshold = min_term_matches if explicit_case_number else max(min_term_matches, 3)
        resolved = (
            bool(top.get("precedent_id"))
            and bool(top.get("case_number"))
            and top["score"] >= strict_score_threshold
            and margin >= min_margin
            and matched_term_count >= strict_term_threshold
        )

        result = {
            "query": query,
            "status": "RESOLVED" if resolved else "HOLD-A",
            "reason": (
                "상위 후보의 점수와 후보 간 격차가 기준을 충족해 사건번호를 확정했습니다."
                if resolved
                else "상위 후보 점수, 후보 간 격차, 또는 핵심 용어 일치 수가 부족해 사건번호 확정을 보류합니다."
            ),
            "resolution_confidence": top["score"],
            "score_margin": margin,
            "explicit_case_number_in_query": explicit_case_number,
            "matched_term_count": matched_term_count,
            "thresholds": {
                "min_score": strict_score_threshold,
                "min_margin": min_margin,
                "min_term_matches": strict_term_threshold,
            },
            "matched_query": search_result.get("matched_query"),
            "fallback_used": search_result.get("fallback_used", False),
            "issue_type": issue_type,
            "candidates": scored,
            "best_candidate": top,
            "grounding_policy": {
                "primary": ["precedent", "statute"],
                "secondary": ["model_knowledge"],
                "instruction": "정답 판단의 직접 근거는 판례와 법령으로 제시하고, 모델 지식은 보충 설명에만 사용합니다.",
                "unresolved_action": "status가 HOLD-A이면 사건번호를 단정하지 말고 [NEEDS_VERIFICATION]로 처리합니다.",
            },
        }

        if resolved:
            result["precedent_id"] = top.get("precedent_id")
            result["case_number"] = top.get("case_number")

        return result

