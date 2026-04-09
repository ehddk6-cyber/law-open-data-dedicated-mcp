# Constitutional Phrase Index Guide

이 문서는 `constitutional_phrase_index.json`에 헌재결정형 기출 문구를 추가할 때의 입력 규칙을 정리합니다.

## 목적

- 헌법 객관식에서 반복되는 대표 문구를 헌재결정 번호와 빠르게 연결
- 원격 검색보다 먼저 검증된 로컬 인덱스를 조회
- 검증되지 않은 결정번호 추정을 방지

## 기본 원칙

- `verified=true`는 헌재결정 원문 또는 국가법령정보센터 1차 출처로 확인한 경우만 사용
- 결정번호를 확인하지 못했으면 인덱스에 넣지 않거나 `verified=false` 상태로 별도 검증
- 하나의 문구에 복수 결정이 경쟁하면 확정하지 말고 `pending` 목록으로 관리

## 필드 규칙

### 필수 필드

- `aliases`
- `keywords`
- `issue_types`
- `title`
- `verified`

### verified=true일 때 추가 필수

- `decision_number`
- `decision_id`
- `court`

### 선택 필드

- `note`
- `source_note`

## 검증 절차

1. `resolve_constitutional_decision_tool`이 `HOLD-A`를 반환한 문구를 수집
2. 국가법령정보센터 또는 헌재 원문 1차 출처에서 결정번호 확인
3. 사건명, 결정번호, 결정요지가 문구와 실제로 맞는지 대조
4. `decision_id`까지 확보
5. 그 다음에만 `verified=true`로 추가

## 금지 규칙

- 추정 결정번호 입력 금지
- 블로그/강의노트만 보고 `verified=true` 처리 금지
- 비슷한 결정례를 대표 결정으로 단정 금지
