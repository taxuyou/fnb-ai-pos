# 화면 세 가지

| 폴더 | 패키지 이름 | 서버 경로 | 개발 서버 | 보내는 역할 |
| --- | --- | --- | --- | --- |
| `pip-pos/` | `fnb-pos-store` | `/pos/` | `http://127.0.0.1:5301/pos/` | `store_owner` |
| `hq-pos/` | `fnb-pos-hq` | `/hq/` | `http://127.0.0.1:5302/hq/` | `hq_admin` |
| `pip-mobile/` | `fnb-pos-mobile` | `/mobile/` | `http://127.0.0.1:5303/mobile/` | `store_owner` |

세 앱 모두 React 18, Vite, Tailwind, TypeScript(strict)로 되어 있고 서로 코드를 공유하지 않는다.

## 실행

```bash
cd frontend/pip-pos        # 또는 hq-pos, pip-mobile
npm ci
npm run dev                # 개발 서버. /api 요청은 VITE_PROXY_TARGET 으로 넘어간다 (기본값은 127.0.0.1 의 8000 포트)
npm run typecheck
npm run build              # dist/ 생성. API 서버가 이 폴더를 위 서버 경로로 내보낸다
```

저장소 루트에서 `docker compose up -d --build --wait`를 실행하면 세 앱이 이미지 안에서 빌드되어 API와 함께 뜬다.

## 어디서 왔나

디자인과 컴포넌트 구조는 PoC를 함께 한 동료들이 Figma Make로 만든 프로토타입에서 왔다. 공개해도 된다는 확인을 받은 뒤 이 저장소로 옮겼고, 옮기면서 한 일은 다음과 같다.

- **비식별화.** 고객사 이름, 로고, 상품 사진, 상품·점포 이름과 코드, 화면에 들어 있던 예시 수치를 모두 뺐다. 이름과 데이터는 `app/seed.py`의 가상 베이커리(점포 5곳, 품목 14종)를 쓴다. 상품 사진 자리에는 분류별 SVG 타일을 새로 그려 넣었다.
- **API 연결.** 화면에 나오는 값은 전부 이 저장소의 API 응답이다. 호출은 각 앱의 `src/lib/api.ts`(모바일은 `src/mobile/lib/api.ts`)에 모여 있다.
- **범위 밖 표시.** 공개 스키마에 원천 데이터가 없는 기능은 지웠다. 자리를 남긴 곳에는 `공개 데모 스키마 범위 밖(미연결)`이라고 적었다.
- **대화 패널.** 실행 방식 배지, 도구 호출 타임라인, 발주안 제안 카드, 초안 변경 카드는 이 저장소의 응답 형식에 맞춰 새로 만들었다. 대화 응답은 화면에서 텍스트로만 그린다.

레이아웃, 정보 밀도, 색과 화면 톤은 되도록 프로토타입 그대로 두었다.

## 화면이 지키는 것

- 대화(`POST /api/v1/chat`)는 조회하거나 제안할 뿐이다. 초안 생성, 수량 수정, 위험 점검, 확정, 알림 확인은 버튼이 따로 보내는 요청이다.
- 수량 수정은 `expected_version`을 붙여 보내고, 409 `version_conflict`를 받으면 최신 초안을 다시 불러온다.
- 본사 콘솔에서 점주만 할 수 있는 동작을 누르면 서버가 돌려준 403을 그대로 보여 준다. 화면에서 미리 숨겨 권한 검사를 대신하지 않는다.
- 역할 헤더는 시연용 고정값이다. 인증이 아니다.

## 자산

- **아이콘.** `pip-pos/src/assets/`와 `pip-mobile/src/mobile/assets/`의 메뉴·기능 아이콘과 장식용 별 모양은 프로토타입의 디자인 산출물에 들어 있던 것을 SVGO로 다시 최적화한 파일이다. 아이콘은 렌더링한 모양을 대조해 보면 대부분 Phosphor Icons(MIT)의 글리프이거나 그 색·조합을 바꾼 변형이다. 고지는 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)에 있다.
- **새로 그린 것.** 상품 분류 타일(`products/*.svg`), 파비콘, 모바일 머리의 빵 모양 로고(`mb_logo.svg`), 모바일 대화 탭의 반짝임 아이콘.
- **글꼴.** 점주 콘솔과 모바일은 Spoqa Han Sans Neo(SIL OFL 1.1)를 쓴다. 글꼴 파일은 저장소에 없고, 빌드할 때 npm 패키지 `spoqa-han-sans`에서 가져와 결과물에 들어간다. 본사 콘솔은 시스템 글꼴을 쓴다.
- 외부 주소에서 불러오는 이미지나 글꼴은 없다.
