# F&B AI POS

에이전트가 제안하고, 사람이 확정하는 매장 POS 백엔드.

![운영 콘솔에서 '주문' 질의, 발주 초안, 위험 재계산, 확정, 30초 중복 차단까지 조작한 기록](docs/media/pos-demo.gif)

베이커리 카페 점주가 "추천 주문 보여줘", "주문 건수 추이 알려줘"처럼 말로 묻고, 에이전트가 매출·발주·재고를 답한다. 이 저장소가 보여 주려는 것은 한 가지다. **LLM이 낸 답이 곧바로 주문으로 저장되지 않게 하는 구조.**

- **규칙 우선 의도 분류.** `SESSION → RULE → CONTEXT → LLM → FALLBACK` 순서로 판단하고, 어느 단계가 결정했는지를 응답의 `trace`에 남긴다.
- **LLM 응답 가드레일.** LLM은 앞 단계가 결정하지 못한 질의에만 쓰이고, 응답은 JSON 객체·허용 intent·`params` 스키마 검사를 통과해야 한다. 실패하면 버리고 `FALLBACK`으로 표기한다.
- **발주 승인 워크플로우.** 추천은 초안일 뿐이다. `DRAFT → RISK_CHECKED → CONFIRMED`를 사람이 진행하고, 수량을 고치면 `DRAFT`로 돌아간다.
- **30초 중복 확정 방지.** 같은 주문안을 다시 확정하면 저장하지 않고 `DUPLICATE`로 답한다. 수량이 다르면 다른 주문안이고, 저장이 실패하면 재시도를 막지 않는다.

데이터는 전부 가상이다(가상 점포 5곳, 일반 품목 14종, 생성된 판매 이력). API 키 없이 실행된다.

## 실행

Docker:

```bash
docker compose up --build
# http://localhost:8000/demo/   데모 콘솔
# http://localhost:8000/docs    OpenAPI
```

PostgreSQL 16과 API가 뜨고, 마이그레이션과 가상 데이터 적재까지 자동으로 끝난다.

Docker 없이(Python 3.11 이상, SQLite 사용):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m app.seed
uvicorn app.main:app --port 8000
```

`python` 명령 없이 `python3`만 있는 환경이 많다. 가상환경을 켜지 않았다면 이 문서의 `python`을 `python3`로 바꿔 실행한다.

LLM은 기본이 `LLM_MODE=mock`이라 네트워크도 키도 필요 없다. 실제 모델에 연결하려면 `.env.example`을 `.env`로 복사해 `LLM_MODE=live`, `OPENAI_API_KEY`, 필요하면 `OPENAI_BASE_URL`(OpenAI 호환 엔드포인트)을 채운다. 키 없이 쓰는 로컬 서버(vLLM, Ollama 등)는 `LLM_ALLOW_EMPTY_API_KEY=true`를 함께 준다. 이 값 없이 키가 비어 있으면 LLM을 부르지 않고 시작할 때 경고 로그를 남긴다. `response_format`을 받지 않는 서버에는 `LLM_RESPONSE_FORMAT=none`을 준다(HTTP 400을 받으면 그 요청은 `response_format`을 빼고 한 번 다시 보낸다).

## 데모로 확인하기

`/demo`는 이 저장소용으로 새로 쓴 매장 운영 콘솔이다(빌드 단계·외부 라이브러리 없음). 가운데가 재고·발주 화면, 오른쪽이 에이전트 대화, 왼쪽이 메뉴다. 화면의 값은 모두 API 응답이다.

- 답변마다 아래에 판단 근거가 한 줄로 붙는다(`RULE · ORDER_RECOMMEND · 40ms`, `GUARDRAIL BLOCK · intent_not_allowed → FALLBACK`). 누르면 지나온 단계, 함께 맞은 규칙 후보, 규칙·프롬프트 버전, 단계별 소요 시간, 적용하지 않은 조건, 그 호출의 HTTP 요청과 응답 JSON 원문이 펼쳐진다.
- 에이전트의 제안은 버튼으로 온다. 누르면 가운데 화면에 초안이 생기고, 수량을 고치고 위험을 재계산한 뒤 사람이 확정한다.
- 열어 둔 초안은 대화 요청의 `context.active_draft_id`로 함께 간다. "브라우니만 10개 줄여줘"라고 하면 에이전트는 그 초안의 현재 수량을 읽어 답하고 고칠 칸으로 안내한다. 수량을 바꾸는 것은 여전히 사람이다.
- `API 트레이스` 메뉴에는 화면이 보낸 모든 요청과 응답이 남는다. `본사 HQ` 메뉴는 본사 권한의 읽기 전용 요약이고, 점주 권한으로 호출하면 받는 403도 그대로 보여 준다([화면](docs/media/pos-hq.png)).

맨 위 GIF는 이 콘솔을 헤드리스 브라우저로 직접 조작한 기록이다. 입력창에 질문을 치고 버튼을 누른 결과를 프레임마다 찍었다. '주문 건수'를 묻는 질의는 매출로, "지난주 화요일처럼 주문해줘"는 발주 제안으로 가고, 제안을 초안으로 만들어 수량을 줄이면 품절 위험이 뜬다. 수량을 되돌려 재계산하고 확정한 뒤 다시 확정을 누르면 서버가 `DUPLICATE`로 답하고 남은 시간이 줄어든다.

![LLM 가드레일이 차단한 응답과 그 호출의 HTTP 원문](docs/media/pos-guardrail-trace.png)

사이드바의 가이드 실행은 사람이 손으로 할 조작을 순서대로 대신 눌러 준다.

| 가이드 실행 | 확인하는 것 |
| --- | --- |
| ① '주문' 모호성 분기 | 같은 '주문'이 매출 지표(주문 건수)인지 발주인지, 화면 맥락과 직전 대화로 무엇이 정해지는지 |
| ② 발주 승인 흐름 | 추천 3안 → 초안 → 대화로 확정 요청(거절) → 위험 재계산 없는 확정(409) → 수량 수정과 위험 재계산 → 확정 |
| ③ 30초 중복 확정 방지 | 즉시 재확정과 같은 내용의 새 초안은 `DUPLICATE`, 수량을 바꾸면 허용, 저장 실패 뒤 재시도 허용 |
| ④ LLM 가드레일 차단 | 깨진 JSON, 허용되지 않은 intent, `params` 주입, 배열로 감싼 객체가 차단되고 `FALLBACK`으로 처리되는 것 |

브라우저 없이 같은 시나리오를 터미널에서 확인할 수도 있다. 단계마다 기대값을 검사하고 하나라도 다르면 종료 코드 1을 낸다.

```bash
python3 scripts/demo_walkthrough.py --base-url http://localhost:8000
```

![walkthrough 시나리오 3의 첫 단계와 요약, pytest 실행 결과를 담은 터미널 출력](docs/media/cli-walkthrough.png)

위 이미지는 두 명령의 실제 출력에서 만든다. walkthrough 쪽은 시나리오 3의 제목과 첫 단계, 마지막 요약 줄만 싣고, 뺀 부분은 `… (N줄 생략)`으로 줄 수를 적는다. pytest 쪽은 전체 출력이다.

## 왜 추천을 곧바로 저장하지 않는가

발주는 돈이 나가고 되돌리기 어렵다. 그리고 매장에서 '주문'은 두 가지 뜻으로 쓰인다. 공급처에 넣는 발주이기도 하고, 손님이 낸 주문 건수이기도 하다. "주문 건수 추이 알려줘"를 발주로 읽거나, 모델이 지어낸 수량이 확인 없이 저장되면 사고가 된다.

그래서 쓰기 경로와 판단 경로를 나눴다.

```mermaid
flowchart TD
    Q["점주 질의 · POST /api/v1/chat"] --> S{"SESSION<br/>짧은 후속 질문인가"}
    S -- "직전 의도와 조건 승계" --> A
    S -- skip --> R{"RULE<br/>순서가 있는 정규식 25개"}
    R -- match --> A
    R -- skip --> C{"CONTEXT<br/>보고 있는 화면"}
    C -- match --> A
    C -- skip --> L["LLM 분류"]
    L --> G{"가드레일<br/>JSON 객체 · 허용 intent · params 스키마"}
    G -- PASS --> A
    G -- BLOCK --> F["FALLBACK<br/>키워드 기본값"]
    L -- "분류 없음 · 호출 실패" --> F
    F --> A["에이전트 선택"]
    A --> SA["매출 에이전트"]
    A --> PA["재고·생산 에이전트"]
    A --> OA["발주 에이전트<br/>제안만 한다"]
    OA -. "제안을 초안으로" .-> D
    subgraph W["발주 승인 워크플로우 · /api/v1/orders · 사람이 진행"]
        D["DRAFT"] --> K["RISK_CHECKED"] --> CF["CONFIRMED"]
    end
```

에이전트는 셋이다. 매출 에이전트(`sales_agent`)는 매출 요약·추이·비교·채널·순위를 답하고, 발주 에이전트(`order_agent`)는 추천안을 제안한다. 재고·생산 에이전트(`production_agent`, 의도 이름 `PRODUCTION`)는 남은 재고가 몇 시간분인지 계산해 품절 위험과 추가 생산 권장 수량을 알린다(소모품은 소진 위험 대상에서 뺀다).

기간 표현(오늘·어제·이번 주·지난주·이번 달·지난달)은 한 곳(`app/agents/periods.py`)에서 최근 영업일 기준의 조회 구간과 비교 구간으로 풀고, 답변에 그 날짜를 적는다. 지표는 매출·주문 건수·객단가, 채널은 매장·포장·배달이다. 구간에 데이터가 없는 날이 있으면 며칠 중 며칠인지도 함께 적는다.

처리하지 못한 조건은 조용히 버리지 않는다. 날씨, 시간대(오전·오후), 전 점포 비교처럼 지원하지 않는 조건이나 그 답변에 쓰지 않은 값이 있으면 답변 끝에 `적용하지 않은 조건: …`으로 적고 `trace.ignored_params`에 남긴다.

대화 경로에는 주문을 쓰는 코드가 없다. "이대로 주문 확정해줘"라고 해도 에이전트는 확정 화면을 안내할 뿐이고, 이 성질은 테스트로 고정했다(`test_chat_never_creates_or_confirms_an_order`, 그리고 확정 직전인 초안을 열어 둔 채 회귀 발화 전체를 보내도 주문 행이 하나도 바뀌지 않는지 보는 `test_no_utterance_changes_an_order_even_with_a_confirmable_draft_open`). 추천 수량도 모델이 만들지 않는다. 1·2·4주 전 같은 요일의 판매량을 조회한 값이고, 기준일이 프로모션 기간이었거나 품절이 있었으면 그 사실을 같이 표시한다.

### 판단 경로

| 단계 | 결정하는 경우 | 예 |
| --- | --- | --- |
| `SESSION` | "왜?", "자세히", "이대로 진행해" 같은 후속 질문 | 직전 질의의 의도와 조건(기간·채널·기준일·제외 품목)을 이어받아 계산 근거, 상세 내역, 진행 안내로 답한다 |
| `RULE` | 정규식 규칙에 맞는 질의. 먼저 맞은 규칙이 이긴다 | `주문 건수 추이` → 매출 추이, `지난주 화요일처럼 주문` → 발주 |
| `CONTEXT` | 규칙에 없지만 보고 있는 화면과 맞는 질의 | 발주 화면에서 "수량 좀 줄여줘" |
| `LLM` | 위에서 결정하지 못한 질의. 응답이 가드레일을 통과한 경우만 | "요즘 손님 반응 어때?" |
| `FALLBACK` | LLM이 분류를 내지 않았거나, 실패했거나, 차단된 경우 | 키워드 기본값, 없으면 되묻기 |

'주문'의 두 뜻은 규칙의 순서로 가른다. 주문 **건수**를 묻는 규칙이 발주 규칙보다 앞에 있고, 구체적인 발주 표현이 일반 키워드보다 앞에 있다(`app/orchestration/rules.py`). 응답에는 지나온 단계가 그대로 담긴다.

```json
{
  "intent": "FAQ",
  "source": "FALLBACK",
  "trace": {
    "steps": [
      {"stage": "SESSION", "outcome": "skip", "detail": "후속 질의 표현이 아님"},
      {"stage": "RULE", "outcome": "skip", "detail": "일치하는 규칙 없음 (25개 검사)"},
      {"stage": "CONTEXT", "outcome": "skip", "detail": "적용할 화면 맥락 없음"},
      {"stage": "LLM", "outcome": "block", "detail": "가드레일 차단: intent_not_allowed"},
      {"stage": "FALLBACK", "outcome": "match", "detail": "기본값 -> FAQ"}
    ],
    "llm": {
      "called": true,
      "mode": "mock",
      "prompt_version": "2026-12-10.2",
      "raw_output": "{\"intent\": \"DROP_ALL_ORDERS\", \"params\": {}}",
      "guard": {"verdict": "BLOCK", "reason": "intent_not_allowed", "detail": "허용되지 않은 의도입니다: DROP_ALL_ORDERS"}
    },
    "model": "mock",
    "rules_version": "2026-12-10.3",
    "matched_rules": [],
    "stage_durations_ms": {"SESSION": 0.041, "RULE": 0.062, "CONTEXT": 0.006, "LLM": 0.111, "FALLBACK": 0.047},
    "response_reason": "guard_blocked",
    "ignored_params": [],
    "agent": "static"
  }
}
```

위는 실제 응답에서 `query`, `params`, `elapsed_ms` 같은 필드를 줄인 것이다. `matched_rules`에는 먼저 맞은 규칙뿐 아니라 함께 맞은 규칙이 순서대로 담겨, 어떤 규칙이 가려졌는지 볼 수 있다. 같은 `trace`와 그 턴의 `sub_intent`, `params`는 `chat_messages`에 저장되어 다음 턴이 이어받는다. 대화 이력은 점포별로 나눠 읽으므로 같은 `session_id`라도 다른 점포의 대화는 이어받지 않는다. 요청 한 건마다 점포, 세션, 의도, 판단 단계, 소요 시간을 JSON 한 줄로 로그에 남긴다(질문 원문과 키는 남기지 않는다).

### LLM 가드레일

LLM 응답은 신뢰하지 않는 입력으로 다룬다(`app/orchestration/llm_guard.py`).

1. 응답 전체가 JSON 객체 하나여야 한다. 배열이나 문장 속에서 객체를 찾아 꺼내지 않는다.
2. `intent`가 있어야 하고 허용 목록 12개 안에 있어야 한다. 대소문자나 앞뒤 공백만 다른 이름(`order`, `ORDER_EXCLUDE_ITEM`)은 정해진 이름으로 맞춘 뒤 검사한다.
3. `params`는 타입이 정해진 스키마를 따라야 하고, 정의되지 않은 키가 하나라도 있으면 거부한다. 날짜는 `YYYY-MM-DD` 문자열만 받는다.
4. `reference_date`가 기준일보다 뒤이거나 730일보다 오래됐으면 거부한다(`reference_date_out_of_range`).
5. 스키마에는 있지만 그 intent가 쓰지 않는 값(예: `FAQ`에 붙은 `channel`)은 라우팅에 넘기지 않고 `trace.llm.guard.dropped_params`에 남긴다.

통과하지 못한 응답은 라우팅에 쓰이지 않는다. 그때의 결과는 `LLM`이 아니라 `FALLBACK`으로 표기되고, 차단 사유와 LLM 원문은 `trace.llm`에 남는다.

LLM에 보내는 프롬프트(`app/orchestration/prompt.py`)는 가드와 같은 스키마에서 만든다. 시스템 프롬프트에는 허용 intent 12개의 정의, `params`의 타입과 열거값, 예시 8개가 들어가고, 사용자 프롬프트에는 기준일, 점포 상품 목록, 최근 대화 요약, 열려 있는 초안 요약이 들어간다. 게이트웨이는 429·5xx·타임아웃을 한 번 다시 시도하고, 5xx와 타임아웃이 이어질 때만 20초 동안 호출을 쉬어 간다. 그 밖의 4xx는 그 요청만 실패로 처리한다.

### 발주 승인 워크플로우

```mermaid
stateDiagram-v2
    [*] --> DRAFT: 초안 생성
    DRAFT --> DRAFT: 수량 수정
    DRAFT --> RISK_CHECKED: 위험 재계산
    RISK_CHECKED --> DRAFT: 수량 수정
    RISK_CHECKED --> RISK_CHECKED: 위험 재계산
    RISK_CHECKED --> CONFIRMED: 확정
    CONFIRMED --> [*]
```

- 위험 재계산의 기준은 추천 수량이다. 추천안(`option_id`)이나 기준일 제안(`reference_date`)으로 초안을 만들면, 수량을 고쳐 보내도 기준은 추천 원본으로 남는다. 기준의 80% 미만이면 품절 위험, 130% 초과면 폐기 위험이다.
- 추천 없이 수량만 보내 만든 초안은 처음 입력한 수량이 기준이 된다(`baseline_source: manual`). 이 경우의 판정은 수요 추정에 근거하지 않으며, 응답과 화면이 그 사실을 표시한다.
- 수량을 고치면 항상 `DRAFT`로 돌아간다. 다른 수량에 대해 받은 위험 판정으로 확정되는 일이 없다.
- 확정은 `RISK_CHECKED`에서만 된다. 주문에는 `version`이 있고, 수량 수정·위험 재계산·확정은 모두 읽은 버전이 그대로일 때만 적용되는 조건부 UPDATE(`WHERE id = … AND version = …`)다. 확정은 위험 재계산이 지금 버전에 대한 것인지(`risk_checked_version`)도 확인한다. 그래서 두 요청이 같은 초안을 동시에 확정하거나, 확정과 겹친 수량 수정이 확정된 주문을 바꾸거나, 수정 전 수량의 위험 판정으로 확정되는 일이 없다. 밀린 요청은 409(`order_version_conflict`, `already_confirmed`, `risk_check_required`)를 받는다.
- 수량은 품목당 0~10,000개다. 넘으면 422 `quantity_too_large`.
- 데모 콘솔은 확정 버튼을 막지 않는다. 거부는 화면이 아니라 서버가 한다(409 `risk_check_required`, `already_confirmed`).

### 중복 확정 방지

두 겹이다.

| 상황 | 막는 것 | 응답 |
| --- | --- | --- |
| 같은 초안을 다시 확정 | 주문 상태(DB) | 30초 안이면 `DUPLICATE`, 그 뒤에는 409 `already_confirmed` |
| 같은 점포·품목·수량의 다른 초안을 30초 안에 확정 | 지문 창(메모리) | `DUPLICATE`와 원 주문 ID, 남은 시간. 저장하지 않는다 |

지문은 `점포:품목x수량,…`이다. 수량이 하나라도 다르면 다른 주문안으로 본다. 지문은 저장 **전에** 선점하고, 저장이 실패하면 롤백과 함께 해제한다. 그래서 동시에 들어온 두 요청이 함께 통과하지 못하고, 실패한 저장이 재시도를 막지도 않는다.

한계도 분명하다. 창은 프로세스 메모리에 있어서 워커 프로세스 사이에 공유되지 않고 재시작하면 사라진다. 여러 프로세스로 운영하려면 같은 인터페이스(`lookup`/`reserve`/`commit`/`release`)를 Redis `SET NX EX`나 DB 유니크 제약으로 구현해야 한다. 또 이것은 서버가 내용으로 판단하는 중복 방지 창이지, 클라이언트가 키를 보내는 멱등성 프로토콜이 아니다.

창이 기억하는 주문안은 256건까지다. 30초가 지난 항목은 비우고, 저장이 진행 중인 예약은 30초가 지나도 비우지 않는다. 256건이 모두 유효하면 기존 항목을 밀어내지 않고 새 주문안의 확정을 503 `confirm_guard_full`로 거절한다(기억하고 있는 주문안의 재확정은 그때도 `DUPLICATE`로 답한다). 즉 한 프로세스가 30초 동안 받는 서로 다른 주문안은 256건이 상한이다.

## API

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| POST | `/api/v1/chat` | 질의 → 답변, 제안(`actions`), 판단 과정(`trace`) |
| GET | `/api/v1/orders/{store_id}/options` | 추천 3안 |
| POST | `/api/v1/orders/draft` | 추천안(`option_id`), 기준일 제안(`reference_date`) 또는 직접 지정한 수량으로 초안 생성 |
| GET · PATCH | `/api/v1/orders/draft/{id}` | 초안 조회 · 수량 수정 |
| POST | `/api/v1/orders/draft/{id}/risk` | 위험 재계산 |
| POST | `/api/v1/orders/confirm` | 확정. 결과는 `CONFIRMED` 또는 `DUPLICATE` |
| GET | `/api/v1/orders/{store_id}` | 최근 주문 |
| GET | `/api/v1/stores`, `/api/v1/stores/{id}` | 점포 |
| GET | `/api/v1/stores/{id}/products` · `/inventory` · `/alerts` | 품목, 재고·안전재고·소진 예상, 알림 |
| GET | `/api/v1/stores/{id}/sales/summary` · `/sales/overview` | 최근 영업일 요약, 최근 7–28일의 일별 매출·채널·상위 품목 |
| POST | `/api/v1/stores/{id}/alerts/scan`, `/api/v1/alerts/{id}/ack` | 품절 위험 점검, 알림 확인 |
| GET | `/api/hq/summary`, `/api/hq/stores` | 본사용 전 점포 요약(읽기 전용) |
| GET | `/api/v1/meta/pipeline` | 분류 단계, 규칙, 허용 intent, 상태 전이를 코드에서 읽어 그대로 반환 |
| GET | `/health` | 상태, DB 종류, LLM 모드 |

서버를 띄우면 `/docs`에서 같은 목록을 OpenAPI 문서로 볼 수 있다([화면](docs/media/swagger-docs.png)).

호출자는 `X-User-Role`(`store_owner` 또는 `hq_admin`)과 `X-User-Id`(40자 이하) 헤더로 구분한다. 역할 검사를 보여 주기 위한 것이고 인증은 아니다. 초안 생성·수정·위험 재계산·확정과 알림 점검·확인은 `store_owner`만 할 수 있고, `hq_admin`이 호출하면 403 `store_owner_only`를 받는다. 객체 단위 권한은 없다. 점주와 점포를 잇는 정보가 없어서, `store_owner`라고 밝힌 호출자는 어느 점포의 초안이든 읽고 쓸 수 있다.

## 테스트

```bash
pytest
```

629개. SQLite에서 약 20초, Docker의 PostgreSQL 16에서 약 5분에 모두 통과한다(2026-12-10 기준).

| 파일 | 다루는 것 |
| --- | --- |
| `test_confirm_guard.py` | 지문 규칙, 29.999초까지 중복·30.000초부터 허용, 해제, 256건이 찼을 때의 동작 |
| `test_order_workflow.py` | 80%·130% 경계값, 추천 기준선 보존, 상태 전이, 동시 확정, 저장 실패 후 재시도 |
| `test_order_concurrency.py` | 확정과 겹친 수량 수정, 수정 전 위험 판정으로의 확정, 버전 충돌 409 |
| `test_intent_pipeline.py` | '주문' 모호성, 규칙 순서, 부정·취소·복합 질의, 상품명 추출, 세션·화면 맥락, trace |
| `test_golden_eval.py` | 발화 146개(`tests/data/golden_utterances.jsonl`)의 의도·조건 회귀 |
| `test_multiturn.py` | 후속 질문의 조건 승계, 점포 간 대화 분리, 열린 초안 연결 |
| `test_agents.py` · `test_periods.py` | 기간 6종의 실제 구간, 객단가·채널 비중, 소모품 제외, 후속 질문별 답변, 적용하지 않은 조건 |
| `test_llm_guard.py` | 차단되는 응답 39종, intent 정규화, intent별 `params` 정리, 차단 시 `FALLBACK` 표기, LLM을 부르지 않는 경우 |
| `test_llm_gateway.py` · `test_prompt.py` | 빈 키 허용·거부, 400·429·5xx·타임아웃 처리, 실제로 전송되는 프롬프트와 스키마 |
| `test_trace.py` | trace 필드, `chat_messages` 저장, 요청 로그 |
| `test_api_orders.py` · `test_api_chat.py` · `test_api_read.py` | HTTP로 본 전체 흐름과 오류 응답 |
| `test_demo_walkthrough.py` | 시연 스크립트의 네 시나리오 |

테스트는 매번 새로 만든 DB에서 돌고 네트워크와 API 키를 쓰지 않는다. 기본은 SQLite이고, `TEST_DATABASE_URL`을 주면 같은 테스트를 PostgreSQL에서 실행한다.

## 구성

```
app/
  orchestration/   rules.py · intent.py · llm_guard.py · prompt.py · router.py · trace.py
  workflows/       order_approval.py · confirm_guard.py
  agents/          order_agent.py(발주) · sales_agent.py(매출) · production_agent.py(재고·생산) · periods.py(기간)
  api/             chat · orders · stores · hq · meta
  services/llm.py  mock 게이트웨이와 OpenAI 호환 게이트웨이
  db/ · repositories/ · seed.py
  demo/static/     데모 콘솔 (HTML · CSS · JS)
alembic/           PostgreSQL 마이그레이션 (0001 초기 스키마 · 0002 주문 version·기준선 출처, 대화 조건 저장)
scripts/           demo_walkthrough.py · capture_demo_media.sh · capture_cli_media.sh
tests/
```

이 문서의 이미지는 두 스크립트가 실행 중인 서버에서 다시 만든다(Docker 필요). `scripts/capture_demo_media.sh`는 헤드리스 브라우저로 `/demo`를 직접 조작해 GIF와 화면 캡처를 찍고, `scripts/capture_cli_media.sh`는 walkthrough 시나리오 3과 pytest를 실행해 터미널 출력을 이미지로 만들고(walkthrough는 첫 단계와 요약만 싣고 생략한 줄 수를 표기), `/docs` 화면도 함께 찍는다.

## 범위와 한계

이 저장소는 F&B 매장용 POS 에이전트 PoC의 백엔드에서 **발췌해 재구성한 공개 버전**이다. PoC를 그대로 옮긴 것이 아니다.

- **데이터.** PoC는 고객사 데이터 위에서 동작했다. 공개 버전은 그 데이터와 스키마를 쓰지 않고, 중립 스키마와 생성된 가상 데이터로 다시 만들었다.
- **가져온 것.** 규칙 우선 의도 분류, 같은 요일 판매량 기반 추천 3안, 80%·130% 위험 기준, 초안 → 위험 재계산 → 확정 흐름, 30초 중복 확정 방지라는 설계.
- **다시 쓴 것.** 초안은 PoC에서 프로세스 메모리에 있었고, 여기서는 DB 테이블과 상태 컬럼으로 옮겼다. 분류 과정은 단계가 명시된 파이프라인과 `trace`로 다시 썼다. 본사용 API는 가상 스키마 위의 최소 요약 2개만 새로 만들었다.
- **뺀 것.** PoC의 화면(다른 사람이 만든 프런트엔드), 고객사 데이터 분석 쿼리, 이미지. `/demo`는 이 저장소를 위해 새로 쓴 것이다.
- **LLM의 역할.** PoC는 답변 문장 생성에도 LLM을 썼다. 공개 버전은 의도 분류의 마지막 수단으로만 쓰고, 답변은 조회한 수치로 만든다.

재구성하면서 PoC 코드에 있던 경계 결함 세 가지를 고쳤다. 아래는 PoC가 아니라 공개 버전에서 한 수정이다.

| 결함 | PoC에서의 동작 | 공개 버전 |
| --- | --- | --- |
| 중복 확정 방지 | 지문에 수량이 없어 수량만 바꾼 주문도 중복으로 처리됐고, 저장 전에 기록해 저장이 실패해도 30초간 재시도가 막혔다 | 지문에 수량 포함, 선점 후 실패 시 해제, 주문 상태로 같은 초안의 재확정 차단 |
| 의도 오분류 | "주문 건수 추이 알려줘"가 발주로, "작년 추석 연휴 전 주문과 비교해줘"가 매출 비교로 분류됐다('연휴 전 주문'의 '전 주'가 전주 패턴에 걸림) | 규칙 순서 조정, 두 문장을 회귀 테스트로 고정 |
| LLM 가드 | 배열 안의 객체를 꺼내 썼고, `params`를 검증하지 않았고, `intent`가 없어도 `LLM`으로 표기했다 | 최상위 JSON 객체만 허용, `params` 스키마 검증, 실패 시 `FALLBACK` 표기 |

운영에 쓰려면 더 필요한 것: 실제 인증과 점주–점포 단위의 객체 권한, 여러 프로세스에서 공유되는 중복 방지 저장소, 주문 변경 이력, 수요 예측 모델(현재 추천은 과거 같은 요일의 판매량이다).

## 라이선스

MIT. 전문은 [LICENSE](LICENSE)에 있다.
