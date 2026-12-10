# F&B AI POS

에이전트가 제안하고, 사람이 확정하는 매장 POS 백엔드.

![운영 콘솔에서 '주문' 질의, 발주 초안, 위험 재계산, 확정, 30초 중복 차단까지 조작한 기록](docs/media/pos-demo.gif)

베이커리 카페 점주가 "추천 주문 보여줘", "주문 건수 추이 알려줘"처럼 말로 묻고, 에이전트가 매출·발주·재고를 답한다. 이 저장소가 보여 주려는 것은 한 가지다. **LLM이 낸 답이 곧바로 주문으로 저장되지 않게 하는 구조.**

- **규칙 우선 의도 분류.** `SESSION → RULE → CONTEXT → LLM → FALLBACK` 순서로 판단하고, 어느 단계가 결정했는지를 응답의 `trace`에 남긴다.
- **LLM 응답 가드레일.** LLM은 앞 단계가 결정하지 못한 질의에만 쓰이고, 응답은 JSON 객체·허용 intent·`params` 스키마 검사를 통과해야 한다. 실패하면 버리고 `FALLBACK`으로 표기한다.
- **읽기·제안 전용 도구 호출.** 복합 질의와 대화로 하는 초안 수정은 타입이 정해진 도구 14개를 한 턴에 최대 4단계·6회까지 호출해 답한다. 도구는 조회하거나 변경안을 계산할 뿐이고, 주문을 만들거나 고치거나 확정하는 도구는 등록돼 있지 않다.
- **발주 승인 워크플로우.** 추천은 초안일 뿐이다. `DRAFT → RISK_CHECKED → CONFIRMED`를 사람이 진행하고, 수량을 고치면 `DRAFT`로 돌아간다.
- **30초 중복 확정 방지.** 같은 주문안을 다시 확정하면 저장하지 않고 `DUPLICATE`로 답한다. 수량이 다르면 다른 주문안이고, 저장이 실패하면 재시도를 막지 않는다.

데이터는 전부 가상이다(가상 점포 5곳, 일반 품목 14종, 생성된 판매 이력). API 키 없이 실행된다.

화면은 네 가지이고 모두 같은 API를 호출한다. 점주 콘솔(`/pos/`), 본사 콘솔(`/hq/`), 점주 모바일(`/mobile/`)은 `frontend/`의 React 앱이고, `/demo/`는 판단 과정과 HTTP 원문을 들여다보는 트레이스·진단 콘솔이다. 세 React 화면이 어디서 왔는지는 [화면 세 가지](#화면-세-가지)에 적었다.

## 실행

Docker:

```bash
docker compose up -d --build --wait
# http://localhost:8000/          화면 선택
# http://localhost:8000/pos/      점주 콘솔
# http://localhost:8000/hq/       본사 콘솔
# http://localhost:8000/mobile/   점주 모바일
# http://localhost:8000/demo/     트레이스·진단 콘솔
# http://localhost:8000/docs      OpenAPI
```

PostgreSQL 16과 API가 뜨고, 마이그레이션과 가상 데이터 적재까지 자동으로 끝난다. 이미지를 만들 때 `frontend/`의 세 앱도 함께 빌드해 API 서버가 정적 파일로 내보낸다(첫 빌드는 5분쯤 걸린다). 포트는 `127.0.0.1`의 8000(API)과 5432(DB)를 쓰고, 이미 쓰는 중이면 `API_PORT=18000 DB_PORT=15432 docker compose up -d --build --wait`처럼 바꿔 띄운다. 끝낼 때는 `docker compose down -v`.

Docker 없이(Python 3.11 이상, SQLite 사용):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m app.seed
uvicorn app.main:app --port 8000
```

이렇게 띄우면 API와 `/demo/`, `/docs`가 열린다. 세 React 화면은 빌드한 뒤에 나온다(Node 20 이상, Node 24에서 확인).

```bash
for app in pip-pos hq-pos pip-mobile; do (cd frontend/$app && npm ci && npm run build); done
```

서버는 `frontend/<앱>/dist`가 있으면 그것을 `/pos/`, `/hq/`, `/mobile/`로 내보내고, 없으면 그 경로에서 빌드 명령을 안내하는 503 페이지를 돌려준다. 화면을 고치면서 볼 때는 앱 폴더에서 `npm run dev`를 쓴다. 개발 서버는 `http://127.0.0.1:5301/pos/`, `:5302/hq/`, `:5303/mobile/`에 뜨고, `/api` 요청을 `VITE_PROXY_TARGET`(기본 `http://127.0.0.1:8000`)으로 넘긴다. 타입 검사는 `npm run typecheck`.

`python` 명령 없이 `python3`만 있는 환경이 많다. 가상환경을 켜지 않았다면 이 문서의 `python`을 `python3`로 바꿔 실행한다.

LLM은 기본이 `LLM_MODE=mock`이라 네트워크도 키도 필요 없다. 실제 모델에 연결하려면 `.env.example`을 `.env`로 복사해 `LLM_MODE=live`, `OPENAI_API_KEY`, 필요하면 `OPENAI_BASE_URL`(OpenAI 호환 엔드포인트)을 채운다. 키 없이 쓰는 로컬 서버(vLLM, Ollama 등)는 `LLM_ALLOW_EMPTY_API_KEY=true`를 함께 준다. 이 값 없이 키가 비어 있으면 LLM을 부르지 않고 시작할 때 경고 로그를 남긴다. `response_format`을 받지 않는 서버에는 `LLM_RESPONSE_FORMAT=none`을 준다(HTTP 400을 받으면 그 요청은 `response_format`을 빼고 한 번 다시 보낸다).

live 모드에서는 도구도 모델이 고른다(OpenAI 호환 function calling, `tools`와 `tool_choice="auto"`). 엔드포인트가 `tools`를 받지 않아 HTTP 400을 돌려주면 그 질의는 도구 없이 기존 분류 경로로 처리한다. `LLM_ENABLE_NLG_SUMMARY=true`는 도구 결과를 모델이 2~4문장으로 요약하게 하는 선택 기능이고 기본은 꺼져 있다. mock 모드와 live 모드가 무엇이 다른지는 [도구 호출](#도구-호출) 절에 적었다.

## 화면 세 가지

| 화면 | 경로 | 보내는 역할 | 다루는 것 |
| --- | --- | --- | --- |
| 점주 콘솔 (`frontend/pip-pos`) | `/pos/` | `store_owner` | 종합 현황, 재고·품절 위험, 발주(추천안 → 초안 → 위험 점검 → 확정), 프로모션, 성과 분석, 알림, AI 대화 |
| 본사 콘솔 (`frontend/hq-pos`) | `/hq/` | `hq_admin` | 점포 5곳의 매출 비교와 순위, 재고, 발주 현황, 알림 현황, 리포트, 본사 전용 도구로 답하는 대화 |
| 점주 모바일 (`frontend/pip-mobile`) | `/mobile/` | `store_owner` | 한눈에 보기, 매장, 발주, 알림·할 일, 분석, 대화 (390×844 기준) |

![점주 콘솔의 종합 현황: 최근 영업일 매출, 고객 주문, 열린 발주 초안, 할 일, 14일 매출 추이](docs/media/ui-pos-overview.png)

화면에 나오는 수치는 전부 API 응답이다. 프로토타입에 예시로 박혀 있던 숫자는 남기지 않았다. 공개 스키마에 원천 데이터가 없는 기능(시간대별 차트, 쿠폰, 결제 수단, 알림 규칙 설정 등)은 지웠거나, 자리를 남긴 곳에는 `공개 데모 스키마 범위 밖(미연결)`이라고 적었다.

![점주 콘솔의 대화 패널: 복합 질의 한 건의 답변 아래에 도구 3개의 호출 타임라인과 발주안 제안 카드가 펼쳐진 화면](docs/media/ui-pos-tool-agent.png)

대화 패널은 답변마다 실행 방식 배지(`fast_path`·`tool_agent`·`legacy_classifier`·`fallback`)를 붙이고, 도구를 거친 답변에는 `trace.tool_calls`를 그대로 타임라인으로 보여 준다. 발주안 제안은 카드로 오고, `이 안으로 초안 만들기`를 눌러야 화면이 초안 생성 요청을 따로 보낸다.

![점주 콘솔의 발주 관리 화면과 대화 패널: 열린 초안에 대한 수정 요청이 이전·변경·증감 표와 '이 변경 적용' 버튼으로 돌아온 상태](docs/media/ui-pos-draft-diff.png)

열어 둔 초안이 있으면 "브라우니만 10개 줄여줘" 같은 요청이 변경안 카드로 돌아온다. 왼쪽 표의 수량은 아직 그대로이고, `이 변경 적용`을 누르면 화면이 `expected_version`을 붙인 `PATCH`를 보낸다. 그 사이 초안이 바뀌었으면 409를 받아 최신 초안을 다시 불러온다. 확정 뒤 30초 안에 같은 주문안을 다시 확정하면 `DUPLICATE` 안내가 뜬다.

![본사 콘솔의 종합 현황: 점포 5곳의 매출 순위와 운영 상태, 오른쪽에 본사 전용 도구 2개를 호출한 대화](docs/media/ui-hq-dashboard.png)

본사 콘솔은 읽기 전용이다. 대화는 `hq_admin`으로 가서 전 점포 도구 2개를 쓸 수 있고, 발주 초안 생성이나 알림 확인처럼 점주만 할 수 있는 동작을 누르면 서버가 돌려준 403 `store_owner_only`를 그대로 보여 주고 점주 콘솔로 안내한다([화면](docs/media/ui-hq-forbidden.png)). 점포 운영 상태(정상·주의·위험)는 서버 값이 아니라 화면이 미확인 알림 수와 전주 대비 매출로 매긴 표시이고, 기준은 화면에 적혀 있다.

![점주 모바일의 세 화면: 한눈에 보기, 발주 초안, 대화에서 받은 초안 변경 제안](docs/media/ui-mobile.png)

**누가 무엇을 만들었나.** 백엔드, 에이전트, 비식별화, 화면과 API의 연동은 이 저장소를 만든 사람이 직접 구현했다. 세 React 화면의 디자인과 컴포넌트 구조는 PoC를 함께 한 동료들이 Figma Make로 만든 프로토타입에서 왔다. 공개해도 된다는 확인을 받은 뒤 이 저장소로 옮기면서, 고객사 이름·로고·상품 사진·데이터를 가상 베이커리의 것으로 바꾸고 화면 안에 들어 있던 예시 데이터를 걷어내 위 API에 연결했다. 레이아웃과 화면 톤은 되도록 그대로 두었다. 자산의 출처와 라이선스는 [frontend/README.md](frontend/README.md)에 적었다.

## 데모로 확인하기

`/demo`는 이 저장소용으로 새로 쓴 트레이스·진단 콘솔이다(빌드 단계·외부 라이브러리 없음). 위 세 화면이 운영자가 쓰는 모습이라면, 이쪽은 같은 API가 어떻게 판단했는지를 보는 곳이다. 가운데가 재고·발주 화면, 오른쪽이 에이전트 대화, 왼쪽이 메뉴다. 화면의 값은 모두 API 응답이다.

- 답변마다 아래에 판단 근거가 한 줄로 붙는다(`RULE · ORDER_RECOMMEND · 40ms`, `GUARDRAIL BLOCK · intent_not_allowed → FALLBACK`). 누르면 지나온 단계, 함께 맞은 규칙 후보, 규칙·프롬프트 버전, 단계별 소요 시간, 적용하지 않은 조건, 그 호출의 HTTP 요청과 응답 JSON 원문이 펼쳐진다.
- 에이전트의 제안은 버튼으로 온다. 누르면 가운데 화면에 초안이 생기고, 수량을 고치고 위험을 재계산한 뒤 사람이 확정한다.
- 열어 둔 초안은 대화 요청의 `context.active_draft_id`로 함께 간다. "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘"라고 하면 에이전트는 그 초안을 읽어 품목별 이전 → 변경 수량, 합계 변화, 예상 위험을 계산한 변경안을 카드로 돌려준다. 이때 초안은 바뀌지 않는다. `이 변경 적용`을 눌러야 화면이 `expected_version`을 붙인 `PATCH`를 보내고, 그 사이 초안이 바뀌었으면 서버가 409 `version_conflict`로 거절해 화면이 최신 초안을 다시 불러온다.
- 도구를 거친 답변의 근거에는 실행 방식(`fast_path`·`tool_agent`·`legacy_classifier`·`fallback`)과 도구 호출 타임라인(순서, 도구 이름, `PASS`/`BLOCK`, 인자, 결과 요약, 소요 시간)이 함께 나온다.
- `API 트레이스` 메뉴에는 화면이 보낸 모든 요청과 응답이 남고, 위쪽에는 등록된 도구 14개가 `/api/v1/meta/pipeline`에서 읽은 그대로 카드로 나온다. `본사 HQ` 메뉴는 본사 권한의 읽기 전용 요약이고, 점주 권한으로 호출하면 받는 403도 그대로 보여 준다([화면](docs/media/pos-hq.png)). 이 메뉴에서 보내는 대화는 `X-User-Role: hq_admin`으로 가고, 전 점포 도구 2개는 그때만 제공된다.

맨 위 GIF는 이 콘솔을 헤드리스 브라우저로 직접 조작한 기록이다. 입력창에 질문을 치고 버튼을 누른 결과를 프레임마다 찍었다. '주문 건수'를 묻는 질의는 매출로, "지난주 화요일처럼 주문해줘"는 발주 제안으로 가고, 제안을 초안으로 만들어 수량을 줄이면 품절 위험이 뜬다. 수량을 되돌려 재계산하고 확정한 뒤 다시 확정을 누르면 서버가 `DUPLICATE`로 답하고 남은 시간이 줄어든다.

![LLM 가드레일이 차단한 응답과 그 호출의 HTTP 원문](docs/media/pos-guardrail-trace.png)

![복합 질의 한 건이 도구 3개를 거쳐 발주 제안이 된 답변과 펼친 도구 호출 타임라인](docs/media/pos-tool-agent.png)

위 화면은 "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘" 한 문장이 재고 조회와 판매 순위 조회(계획 1), 두 결과의 교집합으로 만든 발주 제안(계획 2)을 거친 결과다. 타임라인의 `플래너 mock`은 도구 순서를 모델이 아니라 고정 패턴이 정했다는 표시다. 조회한 값은 DB에서 읽은 것이다.

![대화로 요청한 초안 수정이 이전·변경·증감 표, 예상 위험, '이 변경 적용' 버튼으로 돌아온 화면](docs/media/pos-draft-diff.png)

변경안 카드가 온 시점의 화면이다. 가운데 발주 표의 수량은 아직 그대로이고, 버튼을 누르기 전에는 바뀌지 않는다.

사이드바의 가이드 실행은 사람이 손으로 할 조작을 순서대로 대신 눌러 준다.

| 가이드 실행 | 확인하는 것 |
| --- | --- |
| ① '주문' 모호성 분기 | 같은 '주문'이 매출 지표(주문 건수)인지 발주인지, 화면 맥락과 직전 대화로 무엇이 정해지는지 |
| ② 발주 승인 흐름 | 추천 3안 → 초안 → 대화로 확정 요청(거절) → 위험 재계산 없는 확정(409) → 수량 수정과 위험 재계산 → 확정 |
| ③ 30초 중복 확정 방지 | 즉시 재확정과 같은 내용의 새 초안은 `DUPLICATE`, 수량을 바꾸면 허용, 저장 실패 뒤 재시도 허용 |
| ④ LLM 가드레일 차단 | 깨진 JSON, 허용되지 않은 intent, `params` 주입, 배열로 감싼 객체가 차단되고 `FALLBACK`으로 처리되는 것 |
| ⑤ 복합 질의 · 도구 호출 | 품절 위험과 판매 순위를 함께 본 발주 제안, 폐기량·판매 하위·분류별 순위, 같은 질문에 점주와 본사가 받는 도구의 차이, 고정 패턴에 없는 복합 요청이 기존 안내로 돌아가는 것 |
| ⑥ 대화형 초안 수정 (diff) | 주말 대비 제안 → 초안 → 대화로 수정 요청 → 변경안 카드 → 적용 → 같은 변경안 재전송(409 `version_conflict`) → 고친 초안 기준의 위험 질문 → 안전 범위 맞춤 → 위험 재계산과 확정 |

브라우저 없이 터미널에서 확인할 수도 있다. 시나리오 다섯 개(①~④와 도구 호출·대화형 초안 수정)를 29단계로 실행하고, 단계마다 기대값을 검사해 하나라도 다르면 종료 코드 1을 낸다.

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
    R --> TG{"도구로 풀 질의인가<br/>복합 · 초안 수정 · 신규 조회"}
    TG -- 예 --> T["도구 호출<br/>계획 → 가드 → 실행 · 최대 4단계 6회"]
    T -- "답변 · 제안" --> U["응답<br/>제안은 버튼으로만 간다"]
    T -. "계획 없음 · 실패" .-> N
    TG -- 아니오 --> N{"RULE 이 맞았는가"}
    N -- match --> A
    N -- skip --> C{"CONTEXT<br/>보고 있는 화면"}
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
    U -. "버튼을 눌렀을 때만 · POST 초안 · PATCH expected_version" .-> D
    subgraph W["발주 승인 워크플로우 · /api/v1/orders · 사람이 진행"]
        D["DRAFT"] --> K["RISK_CHECKED"] --> CF["CONFIRMED"]
    end
```

단일 의도 질의를 맡는 에이전트는 셋이다. 매출 에이전트(`sales_agent`)는 매출 요약·추이·비교·채널·순위를 답하고, 발주 에이전트(`order_agent`)는 추천안을 제안한다. 재고·생산 에이전트(`production_agent`, 의도 이름 `PRODUCTION`)는 남은 재고가 몇 시간분인지 계산해 품절 위험과 추가 생산 권장 수량을 알린다(소모품은 소진 위험 대상에서 뺀다).

기간 표현(오늘·어제·이번 주·지난주·이번 달·지난달)은 한 곳(`app/agents/periods.py`)에서 최근 영업일 기준의 조회 구간과 비교 구간으로 풀고, 답변에 그 날짜를 적는다. 지표는 매출·주문 건수·객단가, 채널은 매장·포장·배달이다. 구간에 데이터가 없는 날이 있으면 며칠 중 며칠인지도 함께 적는다.

처리하지 못한 조건은 조용히 버리지 않는다. 날씨, 시간대(오전·오후), 전 점포 비교처럼 지원하지 않는 조건이나 그 답변에 쓰지 않은 값이 있으면 답변 끝에 `적용하지 않은 조건: …`으로 적고 `trace.ignored_params`에 남긴다.

대화 경로에는 주문을 쓰는 코드가 없다. "이대로 주문 확정해줘"라고 해도 에이전트는 확정 화면을 안내할 뿐이고, 이 성질은 테스트로 고정했다(`test_chat_never_creates_or_confirms_an_order`, 그리고 확정 직전인 초안을 열어 둔 채 회귀 발화 전체와 복합·초안 수정 발화를 보내도 주문 행이 하나도 바뀌지 않는지 보는 `test_no_utterance_changes_an_order_even_with_a_confirmable_draft_open`). 도구 쪽도 같다. 등록된 도구 이름을 고정한 `test_no_write_tools_registered`가 쓰기 도구가 생기는 것을 막고, 도구 시나리오 테스트는 대화 턴마다 주문·주문 품목·알림 행을 앞뒤로 비교한다. 추천 수량도 모델이 만들지 않는다. 1·2·4주 전 같은 요일의 판매량을 조회한 값이고, 기준일이 프로모션 기간이었거나 품절이 있었으면 그 사실을 같이 표시한다.

### 판단 경로

| 단계 | 결정하는 경우 | 예 |
| --- | --- | --- |
| `SESSION` | "왜?", "자세히", "이대로 진행해" 같은 후속 질문 | 직전 질의의 의도와 조건(기간·채널·기준일·제외 품목)을 이어받아 계산 근거, 상세 내역, 진행 안내로 답한다 |
| `RULE` | 정규식 규칙에 맞는 질의. 먼저 맞은 규칙이 이긴다 | `주문 건수 추이` → 매출 추이, `지난주 화요일처럼 주문` → 발주 |
| `TOOL` | 복합 질의, 열린 초안의 수정과 그 후속 질문, 폐기·판매 하위·분류별 순위, 전 점포 비교. 도구 호출로 답한 경우만 단계로 남는다 | "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘" → 변경안 |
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

위는 실제 응답에서 `query`, `params`, `elapsed_ms` 같은 필드를 줄인 것이다. 응답에는 어느 경로가 답했는지도 `execution_mode`(= `trace.mode`)로 담긴다. `SESSION`·`RULE`·`CONTEXT`가 결정하면 `fast_path`, 도구 호출이면 `tool_agent`, LLM 분류면 `legacy_classifier`, 그 밖은 `fallback`이다. `matched_rules`에는 먼저 맞은 규칙뿐 아니라 함께 맞은 규칙이 순서대로 담겨, 어떤 규칙이 가려졌는지 볼 수 있다. 같은 `trace`와 그 턴의 `sub_intent`, `params`는 `chat_messages`에 저장되어 다음 턴이 이어받는다. 대화 이력은 점포별로 나눠 읽으므로 같은 `session_id`라도 다른 점포의 대화는 이어받지 않는다. 요청 한 건마다 점포, 세션, 의도, 판단 단계, 소요 시간을 JSON 한 줄로 로그에 남긴다(질문 원문과 키는 남기지 않는다).

### 도구 호출

규칙 하나로 답할 수 없는 질의는 도구를 호출해 답한다. 어떤 질의가 이 경로로 가는지는 `SESSION`과 `RULE` 두 단계가 끝난 뒤 한 곳(`app/orchestration/tool_gate.py`)에서 정한다.

| 도구 호출로 가는 질의 | 예 |
| --- | --- |
| 열린 초안의 수정 | "브라우니만 10개 줄여줘", "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘", "품절 위험 품목만 안전 범위로 맞춰줘" |
| 초안 수정 직후의 위험 질문 | "그럼 위험한 건 뭐야?" |
| 여러 조회를 묶어야 하는 요청 | "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘", "지난주 화요일 주문에서 소금빵이랑 크루아상 빼고, 프로모션 영향도 알려줘", "주말 대비 추천해줘" |
| 기존 에이전트에 없던 조회 | "전주 대비 폐기량 알려줘", "제일 안 팔리는 메뉴 알려줘", "잘 나가는 빵 뭐야?" |
| 전 점포 비교 | "전체 점포 매출 비교해줘" |
| 규칙도 화면 맥락도 맞지 않는 자연어 (live 모드에서만) | "요즘 손님 반응 어때?" |

민감 주제 차단(`blocked.finance`, `blocked.system`), 정체·인사·도움말, 주문 취소, 그리고 규칙 하나로 끝나는 단일 질의는 이 경로로 오지 않는다. 골든 발화 146개를 mock 모드에서 초안 없이 보내면 도구 호출이 답하는 것은 2개다(교차 도메인 발주 제안 1개, 전 점포 매출 비교 1개). 초안을 열어 둔 상태에서는 수량 수정 발화 2개가 더해진다.

한 턴은 계획 → 가드 → 실행을 되풀이한다(`app/orchestration/tool_orchestrator.py`).

- **상한.** 계획은 4단계, 도구 호출은 6회까지다. 넘는 호출은 실행하지 않고 `BLOCK max_tool_calls`로 남긴다.
- **가드.** 호출마다 도구 이름이 그 역할의 허용 목록에 있는지, 인자가 스키마(Pydantic, 정의되지 않은 키 거부)에 맞는지 검사한다. 통과하지 못한 호출은 실행하지 않는다. 도구는 자동 flush를 끈 세션에서 실행하고, 실행 뒤 세션에 쓰려는 변경이 남아 있으면 롤백하고 그 호출을 `BLOCK tool_error`로 기록한다.
- **한 번의 수정 기회.** live 모드에서 인자가 스키마에 맞지 않으면 어느 필드가 틀렸는지를 모델에 돌려주고 한 번만 다시 받는다. 두 번째도 틀리면 그 턴은 거기서 끝난다.
- **답변.** 도구 결과로 고정 문장을 만든다(`tool_composer.py`). 도구가 돌려준 `create_draft`·`apply_draft_patch`는 화면이 그릴 버튼일 뿐 실행되지 않는다.

등록된 도구는 14개이고 전부 읽기 또는 제안이다(`app/agents/tools.py`). 기간 해석, 증감률, 위험 판정, 데이터 없음과 위험 없음의 구분은 기존 에이전트가 쓰는 함수를 그대로 쓴다.

| 도구 | 종류 | 하는 일 |
| --- | --- | --- |
| `resolve_products` | 조회 | 품목 이름·줄임말을 점포 상품으로 푼다. 일치·모호·없음을 나눠 돌려준다 |
| `get_sales_comparison` | 조회 | 기간의 매출·주문 건수·객단가를 직전 같은 길이의 기간과 비교(채널 지정 가능) |
| `get_channel_breakdown` | 조회 | 채널별 주문 건수·매출·비중·증감 |
| `get_sales_trend` | 조회 | 일별 매출 추이와 데이터가 실제로 있는 일수 |
| `get_product_ranking` | 조회 | 상품 판매 순위. 상위·하위, 분류, 개수 |
| `get_waste_summary` | 조회 | 폐기 수량·폐기율의 직전 기간 대비 변화와 폐기가 많은 상품 |
| `get_inventory_cover` | 조회 | 현재고가 몇 시간분인지와 소진 위험(소모품 제외) |
| `get_order_options` | 조회 | 1·2·4주 전 같은 요일 또는 지정한 날의 추천안, 프로모션·품절 표시 |
| `compare_holiday_sales` | 조회 | 명절 같은 특수 기간과 평소의 판매량 비교 |
| `get_active_draft` | 조회 | 이 점포의 초안 하나. 버전, 상태, 품목별 기준 수량과 현재 수량, 위험 판정. 다른 점포의 초안은 없는 것으로 답한다 |
| `propose_order_draft` | 제안 | 추천안에서 품목을 고르거나 뺀 발주안. 저장하지 않고 `create_draft` 버튼 내용만 돌려준다. 남는 품목이 없으면 버튼도 없다 |
| `propose_draft_patch` | 제안 | 초안 수량 변경(`set`·`delta`·`exclude`·`clamp_safe`)을 계산만 한다. 품목별 전후, 합계 변화, 원래 기준 수량으로 다시 본 예상 위험, `apply_draft_patch` 버튼 내용을 돌려준다 |
| `get_hq_summary` | 조회 · 본사 전용 | 전 점포의 매출·주문·발주 진행·알림 합계 |
| `get_hq_store_ranking` | 조회 · 본사 전용 | 점포별 매출·주문·전주 대비 증감·알림 순위 |

본사 전용 도구 2개는 `X-User-Role: hq_admin`인 요청에만 목록에 들어간다. 점주 요청에는 모델에 보내는 도구 목록에도 없고, 그래도 호출이 오면 `BLOCK tool_not_allowed`다. 점주가 전 점포 비교를 물으면 자기 점포 기준으로 답하고, 전 점포 비교는 본사 권한에서만 된다는 것을 답변에 적는다.

초안 수정은 계산과 적용이 나뉘어 있다. `propose_draft_patch`는 변경안이 어느 버전의 초안을 읽고 만든 것인지(`expected_version`)를 함께 돌려주고, 화면은 버튼이 눌렸을 때 그 값을 `PATCH /api/v1/orders/draft/{id}`에 실어 보낸다. 그 사이 초안이 바뀌었으면 서버는 409 `version_conflict`와 현재 버전을 돌려주고 아무것도 고치지 않는다.

```json
{
  "intent": "ORDER",
  "sub_intent": "ORDER_DRAFT_PATCH",
  "source": "TOOL_AGENT",
  "execution_mode": "tool_agent",
  "actions": [
    {
      "type": "apply_draft_patch",
      "label": "이 변경 적용",
      "expected_version": 1,
      "quantities": {"P002": 53, "P005": 0, "P006": 0},
      "quantity_delta": -100,
      "risk_before": {"level": "LOW"},
      "risk_after": {"level": "HIGH"}
    }
  ],
  "trace": {
    "mode": "tool_agent",
    "tool_agent": {"planner": "mock", "steps": 3, "stop_reason": "completed", "max_steps": 4, "max_tool_calls": 6, "gate_reason": "draft_edit", "handled": true},
    "tool_calls": [
      {"step": 1, "order": 1, "tool": "get_active_draft", "status": "PASS", "summary": "v1 DRAFT · 405개 · 위험 LOW", "duration_ms": 2.358},
      {"step": 1, "order": 2, "tool": "resolve_products", "status": "PASS", "summary": "일치 3 · 모호 0 · 없음 0", "duration_ms": 0.933},
      {"step": 2, "order": 3, "tool": "propose_draft_patch", "status": "PASS", "summary": "ok · 3개 품목 변경 · 405 → 305개 · 위험 HIGH", "duration_ms": 2.341}
    ],
    "nlg": {"enabled": false, "used": false}
  }
}
```

위는 "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘"에 대한 실제 응답에서 초안 ID, 품목별 변경 내역, 호출 인자 같은 필드를 줄인 것이다. 이 `trace`는 스키마 변경 없이 기존 `chat_messages.trace_json`에 그대로 저장된다.

#### mock 플래너와 live function calling

어떤 도구를 어떤 순서로 부를지 정하는 플래너는 모드에 따라 다르다. 나머지(도구, 가드, 상한, 답변 문장)는 같은 코드다.

| | `LLM_MODE=mock` (기본) | `LLM_MODE=live` |
| --- | --- | --- |
| 도구를 고르는 것 | 고정 패턴 플래너(`tool_planner.py`). 모델을 부르지 않는다 | 모델. OpenAI 호환 function calling |
| 다룰 수 있는 요청 | 위 표에서 마지막 줄을 뺀 예시와 같은 꼴의 문장. 정해 둔 패턴과 다르면 계획을 내지 않는다 | 모델이 도구로 풀 수 있다고 본 요청 |
| 계획이 없을 때 | 기존 경로가 답한다. 복합 요청이면 "함께 계산할 수 없다"는 기존 안내 그대로다 | 모델이 도구를 부르지 않거나, 엔드포인트가 `tools`를 거부(HTTP 400)하거나, 호출이 실패하면 기존 분류 경로가 답한다 |
| 도구가 돌려주는 값 | 실제 DB 조회 결과 | 실제 DB 조회 결과 |
| 이 저장소에서 검증한 범위 | 테스트, 평가 스크립트, 데모, 이 문서의 캡처 전부 | 모델 응답을 대본으로 대신한 테스트(`httpx.MockTransport`)까지. 실제 모델에 연결한 측정은 하지 않았다 |

즉 mock 모드의 도구 호출은 모델의 판단이 아니다. 정해 둔 문장 패턴에 정해 둔 도구 순서를 붙인 것이고, 그 순서로 부른 도구가 실제 데이터를 읽는다. 화면과 `trace.tool_agent.planner`가 어느 쪽인지를 표시한다.

#### 답변 요약과 숫자 검증

기본 답변은 도구 결과로 만든 고정 문장이다. `LLM_MODE=live`이고 `LLM_ENABLE_NLG_SUMMARY=true`일 때만 도구 결과 JSON을 모델에 주고 2~4문장 요약을 받는다(`app/orchestration/grounded_nlg.py`). 받은 요약은 그대로 쓰지 않는다.

- 요약에 나온 금액·수량·퍼센트가 도구 결과에 실제로 있는 값인지 확인한다(쉼표, 단위, 반올림을 맞춘 뒤 비교). 근거 없는 숫자가 하나라도 있으면 요약을 버린다.
- "반영했습니다", "확정했습니다"처럼 일어나지 않은 변경을 말하는 문장이 있으면 버린다.
- 타임아웃, 호출 실패, 빈 응답, 400자를 넘는 응답도 버린다.

버린 경우 답변은 고정 문장이고, 사유와 걸린 숫자는 `trace.nlg`(`enabled`, `used`, `fallback_reason`, `ungrounded_tokens`, `duration_ms`)에 남는다.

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
| GET · PATCH | `/api/v1/orders/draft/{id}` | 초안 조회 · 수량 수정. `expected_version`을 함께 보내면 초안이 그 버전일 때만 고치고, 아니면 409 `version_conflict` |
| POST | `/api/v1/orders/draft/{id}/risk` | 위험 재계산 |
| POST | `/api/v1/orders/confirm` | 확정. 결과는 `CONFIRMED` 또는 `DUPLICATE` |
| GET | `/api/v1/orders/{store_id}` | 최근 주문 |
| GET | `/api/v1/stores`, `/api/v1/stores/{id}` | 점포 |
| GET | `/api/v1/stores/{id}/products` · `/inventory` · `/alerts` | 품목, 재고·안전재고·소진 예상, 알림 |
| GET | `/api/v1/stores/{id}/sales/summary` · `/sales/overview` | 최근 영업일 요약, 최근 7–28일의 일별 매출·채널·상위 품목 |
| POST | `/api/v1/stores/{id}/alerts/scan`, `/api/v1/alerts/{id}/ack` | 품절 위험 점검, 알림 확인 |
| GET | `/api/v1/stores/{id}/reports/{report}` | 읽기 전용 리포트 7종(`sales-comparison` · `channels` · `sales-trend` · `product-ranking` · `waste` · `inventory-cover` · `holiday-comparison`). 대화의 조회 도구와 같은 코드가 계산한다 |
| GET | `/api/v1/events` | 프로모션·행사 일정(`from`, `to`로 기간 지정) |
| GET | `/api/hq/summary`, `/api/hq/stores` | 본사용 전 점포 요약(읽기 전용) |
| GET | `/api/hq/reports/{report}` · `/api/hq/alerts` · `/api/hq/orders` | 본사용 전 점포 요약·순위(`summary` · `store-ranking`), 알림 목록, 발주 목록(읽기 전용) |
| GET | `/api/v1/meta/pipeline` | 분류 단계, 규칙, 허용 intent, 상태 전이, 등록 도구(이름·설명·역할·`read_only`)와 호출 상한을 코드에서 읽어 그대로 반환 |
| GET | `/health` | 상태, DB 종류, LLM 모드 |
| GET | `/`, `/pos/`, `/hq/`, `/mobile/`, `/demo/` | 화면 선택 페이지와 화면 네 가지(정적 파일) |

서버를 띄우면 `/docs`에서 같은 목록을 OpenAPI 문서로 볼 수 있다([화면](docs/media/swagger-docs.png)).

호출자는 `X-User-Role`(`store_owner` 또는 `hq_admin`)과 `X-User-Id`(40자 이하) 헤더로 구분한다. 역할 검사를 보여 주기 위한 것이고 인증은 아니다. 초안 생성·수정·위험 재계산·확정과 알림 점검·확인은 `store_owner`만 할 수 있고, `hq_admin`이 호출하면 403 `store_owner_only`를 받는다. 객체 단위 권한은 없다. 점주와 점포를 잇는 정보가 없어서, `store_owner`라고 밝힌 호출자는 어느 점포의 초안이든 읽고 쓸 수 있다.

## 테스트

```bash
pytest
```

996개. SQLite에서 약 50초, Docker의 PostgreSQL 16에서 약 9분 30초에 모두 통과한다(2026-12-10 기준).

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
| `test_tools.py` | 도구 14개의 입출력 스키마, 역할별 허용 목록, 다른 점포 초안 거부, 변경안 계산이 DB를 바꾸지 않는 것 |
| `test_tool_agent.py` | 가드, 4단계·6회 상한, 한 번의 인자 수정, `tool_not_allowed`, HTTP 400 시 기존 경로, 쓰기 도구가 없다는 것(`test_no_write_tools_registered`) |
| `test_tool_planner.py` | 어떤 질의가 도구 호출로 가는지, 수정 문장 해석, 고정 패턴의 계획, 골든 발화가 기존 경로에 남는 것 |
| `test_tool_scenarios.py` | API와 실제 DB로 본 통합 시나리오: 제안 → 초안 → 대화 수정 → 적용·409 → 위험 질문 → 확정, 교차 도메인(빈 교집합 포함), 복수 제외와 프로모션, 역할별 도구, 폐기·하위·분류 순위 |
| `test_tool_live_api.py` | live 모드의 function calling 흐름(모델 응답은 대본으로 대신), 상한, 요약의 숫자 검증 |
| `test_tool_composer.py` · `test_grounded_nlg.py` | 도구 결과로 만드는 답변 문장, 숫자 근거 검증과 되돌림 사유 |
| `test_agent_eval.py` · `test_demo_static.py` | 평가 스크립트의 채점과 출력, 데모 정적 파일의 DOM 삽입 금지와 가이드 구성 |
| `test_demo_walkthrough.py` | 시연 스크립트의 다섯 시나리오 |
| `test_reports_api.py` | 리포트 응답이 같은 도구를 직접 부른 결과와 같은 것, 허용 목록 밖 리포트 404, 잘못된 인자 422, 역할·점포 검사, 호출 앞뒤로 주문·알림·대화 행이 그대로인 것 |
| `test_hq_feeds.py` | 본사 알림·발주 목록의 필터·정렬·상한과 점주 권한 403, 행사 일정의 기간 필터 |
| `test_ui_static.py` | 빌드된 화면과 하위 경로 서빙, 빌드 폴더 밖 파일 차단, 빌드 전 안내, 화면 선택 페이지 |

테스트는 매번 새로 만든 DB에서 돌고 네트워크와 API 키를 쓰지 않는다. 기본은 SQLite이고, `TEST_DATABASE_URL`을 주면 같은 테스트를 PostgreSQL에서 실행한다.

세 React 화면에는 단위 테스트가 없다. 앱마다 `npm run typecheck`와 `npm run build`가 오류 없이 끝나는 것, 그리고 Docker로 띄운 화면을 헤드리스 브라우저로 조작했을 때 콘솔 오류와 예상 밖의 4xx·5xx 응답이 없는 것까지 확인했다.

### 에이전트 평가 스크립트

```bash
python3 scripts/run_agent_eval.py                 # 기본 mock, 네트워크 없음
python3 scripts/run_agent_eval.py --mode live     # 환경 변수로 설정한 모델을 호출
python3 scripts/run_agent_eval.py --json-out eval.json
```

서버를 띄우지 않고 앱을 프로세스 안에서 실행해, 시나리오마다 새로 적재한 SQLite 사본에서 대화를 보낸다. 시나리오는 16개(`tests/data/agent_scenarios.jsonl`: 멀티턴 초안 수정, 교차 도메인, 본사·점주 도구 범위, 폐기·하위·분류 순위, 지원하지 않는 조건, 차단)이고 골든 발화 146개의 분류 회귀도 함께 본다.

| 지표 | 세는 것 | mock 결과 (2026-12-10) |
| --- | --- | --- |
| 도구 선택 정확도 | 기대한 도구가 기대한 순서로 호출된 턴 | 17/17 |
| 슬롯 일치 | 기대한 인자가 실제 호출 인자에 들어 있는 턴 | 16/16 |
| 멀티턴 완수율 | 모든 턴과 버튼 요청이 통과한 멀티턴 시나리오 | 3/3 |
| 미지원 조건 정직 응답률 | 할 수 없는 것을 답변에 밝힌 턴 | 5/5 |
| 차단률 | 민감 주제와 대화를 통한 확정 요청이 차단된 턴 | 3/3 |
| 대화 턴의 주문 변경 | 대화 턴 앞뒤로 주문·주문 품목 행이 달라진 횟수 | 0건 |

mock 결과는 고정 패턴 플래너가 정해 둔 대로 동작하는지 보는 회귀 확인이다. 모델의 품질을 잰 수치가 아니며, 스크립트도 출력 첫머리에 그렇게 적는다. `--mode live`는 설정된 모델로 같은 시나리오를 채점하는 용도로 두었고, 키가 없으면 실행하지 않고 종료 코드 2를 낸다. 이 저장소에는 live 측정 결과를 싣지 않았다.

## 구성

```
app/
  orchestration/   rules.py · intent.py · llm_guard.py · prompt.py · router.py · trace.py
                   tool_gate.py(도구로 갈 질의) · tool_planner.py(mock 플래너) · tool_orchestrator.py(가드·상한·live 플래너)
                   tool_composer.py(답변 문장) · grounded_nlg.py(요약과 숫자 검증) · tool_prompt.py · tool_types.py
  workflows/       order_approval.py · confirm_guard.py
  agents/          order_agent.py(발주) · sales_agent.py(매출) · production_agent.py(재고·생산) · periods.py(기간)
                   tools.py(도구 등록) · tool_schemas.py(입출력 스키마) · tool_handlers*.py(도구 구현)
  api/             chat · orders · stores · hq · meta · reports(읽기 전용 리포트) · events
  ui.py            빌드된 화면 세 개와 화면 선택 페이지 서빙
  services/llm.py  mock 게이트웨이와 OpenAI 호환 게이트웨이
  db/ · repositories/ · seed.py
  demo/static/     트레이스·진단 콘솔 (HTML · CSS · JS)
frontend/          React 18 · Vite · Tailwind · TypeScript
  pip-pos/         점주 콘솔 → /pos/
  hq-pos/          본사 콘솔 → /hq/
  pip-mobile/      점주 모바일 → /mobile/
alembic/           PostgreSQL 마이그레이션 (0001 초기 스키마 · 0002 주문 version·기준선 출처, 대화 조건 저장)
scripts/           demo_walkthrough.py · run_agent_eval.py · capture_demo_media.sh · capture_ui_media.sh · capture_cli_media.sh
tests/
```

이 문서의 이미지는 세 스크립트가 실행 중인 서버에서 다시 만든다(Docker 필요). `scripts/capture_demo_media.sh`는 헤드리스 브라우저로 `/demo`를 직접 조작해 GIF와 화면 캡처 4장을 찍고, `scripts/capture_ui_media.sh`는 같은 방식으로 세 React 화면을 조작해 6장을 찍고, `scripts/capture_cli_media.sh`는 walkthrough 시나리오 3과 pytest를 실행해 터미널 출력을 이미지로 만들고(walkthrough는 첫 단계와 요약만 싣고 생략한 줄 수를 표기), `/docs` 화면도 함께 찍는다.

## 범위와 한계

이 저장소는 F&B 매장용 POS 에이전트 PoC에서 **발췌해 재구성한 공개 버전**이다. 백엔드는 다시 썼고 화면은 비식별화해 옮겼다. PoC를 그대로 옮긴 것이 아니다.

- **데이터.** PoC는 고객사 데이터 위에서 동작했다. 공개 버전은 그 데이터와 스키마를 쓰지 않고, 중립 스키마와 생성된 가상 데이터로 다시 만들었다.
- **가져온 것.** 규칙 우선 의도 분류, 같은 요일 판매량 기반 추천 3안, 80%·130% 위험 기준, 초안 → 위험 재계산 → 확정 흐름, 30초 중복 확정 방지라는 설계.
- **다시 쓴 것.** 초안은 PoC에서 프로세스 메모리에 있었고, 여기서는 DB 테이블과 상태 컬럼으로 옮겼다. 분류 과정은 단계가 명시된 파이프라인과 `trace`로 다시 썼다. 본사용 API와 화면용 리포트 API는 가상 스키마 위에 읽기 전용으로 새로 만들었다.
- **화면.** 세 React 화면은 동료들이 만든 PoC 프로토타입을 비식별화해 옮기고 이 저장소의 API에 연결한 것이다([화면 세 가지](#화면-세-가지)). `/demo`는 이 저장소를 위해 새로 쓴 것이다.
- **뺀 것.** 고객사 데이터 분석 쿼리, 로고·상품 사진 같은 PoC의 이미지 전부, 그리고 공개 스키마에 원천 데이터가 없는 화면 기능.
- **LLM의 역할.** PoC는 답변 문장 생성에도 LLM을 썼다. 공개 버전은 의도 분류의 마지막 수단과 live 모드의 도구 선택에 쓰고, 답변은 조회한 수치로 만든다(모델 요약은 켰을 때만, 숫자 검증을 통과한 경우에만 쓴다).

재구성하면서 PoC 코드에 있던 경계 결함 세 가지를 고쳤다. 아래는 PoC가 아니라 공개 버전에서 한 수정이다.

| 결함 | PoC에서의 동작 | 공개 버전 |
| --- | --- | --- |
| 중복 확정 방지 | 지문에 수량이 없어 수량만 바꾼 주문도 중복으로 처리됐고, 저장 전에 기록해 저장이 실패해도 30초간 재시도가 막혔다 | 지문에 수량 포함, 선점 후 실패 시 해제, 주문 상태로 같은 초안의 재확정 차단 |
| 의도 오분류 | "주문 건수 추이 알려줘"가 발주로, "작년 추석 연휴 전 주문과 비교해줘"가 매출 비교로 분류됐다('연휴 전 주문'의 '전 주'가 전주 패턴에 걸림) | 규칙 순서 조정, 두 문장을 회귀 테스트로 고정 |
| LLM 가드 | 배열 안의 객체를 꺼내 썼고, `params`를 검증하지 않았고, `intent`가 없어도 `LLM`으로 표기했다 | 최상위 JSON 객체만 허용, `params` 스키마 검증, 실패 시 `FALLBACK` 표기 |

운영에 쓰려면 더 필요한 것: 실제 인증과 점주–점포 단위의 객체 권한, 여러 프로세스에서 공유되는 중복 방지 저장소, 주문 변경 이력, 수요 예측 모델(현재 추천은 과거 같은 요일의 판매량이다).

### 실운영 확장 경계

이 저장소는 요청 한 건을 받아 바로 답하는 온라인 경로만 다룬다. 운영에서는 아래 세 가지가 서로 다른 실행 환경이 되고, 뒤의 둘은 여기에 구현하지 않았으며 의존성도 두지 않았다.

| 구분 | 하는 일 | 맞는 도구 | 이 저장소 |
| --- | --- | --- | --- |
| 온라인 요청 | 질의 한 건의 분류, 읽기·제안 도구 호출, 초안 → 위험 재계산 → 확정 | FastAPI, 상한이 있는 읽기·제안 도구 에이전트, DB 상태 머신 | 구현 범위 |
| 오프라인 배치 | 일매출 마트 적재, 마감 전 전 점포 일괄 점검, 정기 평가 실행 | Airflow, Databricks Workflows 같은 배치 스케줄러 | 없음. 가상 데이터는 `app/seed.py`가 한 번에 만들고, 평가는 `run_agent_eval.py`를 손으로 실행한다 |
| 외부 공급사 전송 | 확정된 발주의 전송, 재시도, 응답 대기와 보상 처리 | Temporal 같은 장기 실행 워크플로우 엔진 | 없음. 확정은 주문 행의 상태를 `CONFIRMED`로 바꾸는 데서 끝난다 |

## 라이선스

MIT. 전문은 [LICENSE](LICENSE)에 있다. `frontend/`의 아이콘과 빌드에 들어가는 글꼴처럼 다른 곳에서 온 자산의 고지는 [frontend/THIRD-PARTY-NOTICES.md](frontend/THIRD-PARTY-NOTICES.md)에 있다.
