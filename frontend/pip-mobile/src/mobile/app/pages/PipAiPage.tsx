import { useEffect, useRef, useState } from "react";
import type {
  ApplyDraftPatchAction,
  ChatAction,
  ChatActionCardState,
  ChatMessageEntry,
  ChatTrace,
  CreateDraftAction,
  ExecutionMode,
  OrderDetail,
  RiskLevel,
  ScreenKey,
} from "@/mobile/types";
import {
  createOrderDraft,
  formatApiError,
  formatWon,
  getOrderDraft,
  isHttpError,
  patchOrderDraft,
  sendChat,
  shortOrderId,
} from "@/mobile/lib/api";
import { ForbiddenNotice } from "../components/OutOfScopeNotice";
import { Toast } from "../components/Toast";

const MODE_LABELS: Record<ExecutionMode, string> = {
  fast_path: "빠른 경로",
  tool_agent: "도구 에이전트",
  legacy_classifier: "LLM 분류",
  fallback: "폴백",
};

const BASE_SUGGESTIONS = [
  "오늘 매출 어때?",
  "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘",
  "주말 대비 추천해줘",
  "재고 부족한 품목 알려줘",
  "전주 대비 폐기량 알려줘",
];

function nowTimeLabel(): string {
  const d = new Date();
  const h = d.getHours();
  const m = String(d.getMinutes()).padStart(2, "0");
  const period = h < 12 ? "오전" : "오후";
  const hr12 = h % 12 === 0 ? 12 : h % 12;
  return `${period} ${String(hr12).padStart(2, "0")}:${m}`;
}

function signedNum(n: number): string {
  return `${n > 0 ? "+" : ""}${n.toLocaleString("ko-KR")}`;
}

function PipAiMark({ color = "#38a9d7" }: { color?: string }) {
  return (
    <svg width="20" height="18" viewBox="0 0 13.5 12" fill="none">
      <path
        d="M6.2 0.6C6.6 3.5 7.6 4.9 10.8 5.6C7.6 6.3 6.6 7.7 6.2 10.6C5.8 7.7 4.8 6.3 1.6 5.6C4.8 4.9 5.8 3.5 6.2 0.6ZM11.3 0.2L11.7 1.3L12.8 1.7L11.7 2.1L11.3 3.2L10.9 2.1L9.8 1.7L10.9 1.3Z"
        fill={color}
      />
    </svg>
  );
}

function AiAvatar() {
  return (
    <div
      className="rounded-[16px] shrink-0 size-[30px] flex items-center justify-center"
      style={{
        background:
          "linear-gradient(90deg, rgba(56,169,215,0.12) 0%, rgba(235,237,239,1) 100%)",
      }}
    >
      <PipAiMark />
    </div>
  );
}

function RiskLevelPill({ level }: { level: RiskLevel }) {
  const cls =
    level === "HIGH"
      ? "bg-[#ffece6] text-[#c6381b]"
      : level === "MEDIUM"
        ? "bg-[#fff4d6] text-[#9b6400]"
        : "bg-[#eaf7ef] text-[#237a43]";
  return (
    <span className={`px-[6px] py-[1px] rounded-full text-[10px] font-bold ${cls}`}>
      {level}
    </span>
  );
}

function ToolTimeline({
  trace,
  modeLabel,
}: {
  trace: ChatTrace;
  modeLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const calls = trace.tool_calls ?? [];
  if (calls.length === 0) return null;

  const agent = trace.tool_agent;
  const plannerText =
    agent?.planner === "mock"
      ? "고정 패턴 플래너(모델 호출 없음)"
      : agent?.planner === "live"
        ? "모델 function calling"
        : agent?.planner ?? "";

  return (
    <div className="w-full max-w-full min-w-0">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between gap-[6px] px-[10px] py-[6px] rounded-[10px] bg-[#eef5f9] border border-[#d6e8f3] text-[#1c6282] text-[11px] font-bold"
      >
        <span className="truncate">
          도구 {calls.length}회 · {modeLabel}
        </span>
        <span className="shrink-0 text-[10px]">{open ? "접기 ▲" : "펼치기 ▼"}</span>
      </button>

      {open && (
        <section
          data-tool-timeline=""
          className="mt-[6px] bg-white border border-[#dfe6ec] rounded-[12px] p-[10px] flex flex-col gap-[8px] max-w-full overflow-hidden"
        >
          {agent && (
            <div className="text-[10px] text-[#555] border-b border-[#eceff2] pb-[6px] break-words">
              <p className="font-bold text-[#222]">{plannerText}</p>
              <p className="text-[#666] mt-[2px]">
                계획 {agent.steps}/{agent.max_steps} · 도구 {calls.length}/{agent.max_tool_calls} ·{" "}
                {agent.stop_reason}
              </p>
            </div>
          )}

          <ol className="flex flex-col gap-[6px]">
            {calls.map((entry) => {
              const isBlock = entry.status === "BLOCK";
              const argsText = JSON.stringify(entry.arguments ?? {});
              const resultText = isBlock
                ? [entry.reason, entry.detail].filter(Boolean).join(" · ")
                : entry.summary ?? "";

              return (
                <li
                  key={`${entry.order}-${entry.tool}`}
                  data-tool-call=""
                  data-status={entry.status}
                  className="bg-[#f8fafb] border border-[#e7edf1] rounded-[10px] p-[8px] flex flex-col gap-[4px] min-w-0 overflow-hidden"
                >
                  <div className="flex items-center flex-wrap gap-[5px] min-w-0">
                    <span className="text-[10px] text-[#777] shrink-0">#{entry.order}</span>
                    <code className="font-mono text-[11px] font-bold text-[#111] break-all">
                      {entry.tool}
                    </code>
                    <span
                      className={`text-[9px] font-bold px-[6px] py-[1px] rounded-full shrink-0 ${
                        isBlock
                          ? "bg-[#ffece6] text-[#c6381b]"
                          : "bg-[#eaf7ef] text-[#237a43]"
                      }`}
                    >
                      {entry.status}
                    </span>
                    <span className="text-[10px] text-[#888] ml-auto shrink-0">
                      {Math.round(entry.duration_ms)}ms
                    </span>
                  </div>
                  <code
                    title={argsText}
                    className="block font-mono text-[10px] text-[#555] bg-white border border-[#eceff2] rounded-[6px] px-[6px] py-[2px] truncate max-w-full"
                  >
                    {argsText}
                  </code>
                  {resultText && (
                    <p className="text-[10px] text-[#333] leading-[15px] break-words">
                      {resultText}
                    </p>
                  )}
                </li>
              );
            })}
          </ol>
        </section>
      )}
    </div>
  );
}

function ProposalCard({
  action,
  storeId,
  cardState,
  onCardStateChange,
  onCreated,
  onForbidden,
  onError,
}: {
  action: CreateDraftAction;
  storeId: string;
  cardState: ChatActionCardState;
  onCardStateChange: (next: ChatActionCardState) => void;
  onCreated: (draft: OrderDetail) => void;
  onForbidden: (code: string, message: string) => void;
  onError: (msg: string) => void;
}) {
  const status = cardState.status;

  async function handleCreate() {
    if (status !== "ready") return;
    onCardStateChange({ status: "pending" });
    try {
      const draft = await createOrderDraft({
        store_id: storeId,
        reference_date: action.reference_date,
        option_id: action.option_id,
        quantities: action.quantities,
      });
      onCardStateChange({ status: "created" });
      onCreated(draft);
    } catch (err) {
      onCardStateChange({ status: "ready" });
      if (isHttpError(err) && err.status === 403) {
        onForbidden(err.code, err.message);
      } else {
        onError(formatApiError(err));
      }
    }
  }

  const itemCount = action.quantities ? Object.keys(action.quantities).length : null;

  return (
    <div
      data-proposal-card=""
      className="w-full bg-white border border-[#cfe5f3] rounded-[14px] p-[12px] flex flex-col gap-[8px]"
    >
      <div className="flex items-center justify-between gap-[6px]">
        <span className="text-[12px] font-bold text-[#111]">발주안 제안</span>
        {itemCount !== null && (
          <span className="text-[10px] font-bold text-[#0f87c8] bg-[#eaf6ff] px-[7px] py-[1px] rounded-full">
            {itemCount}품목
          </span>
        )}
      </div>
      {action.label && (
        <p className="text-[11px] text-[#555] leading-[16px] break-words">{action.label}</p>
      )}
      <p className="text-[10px] text-[#787878]">누르기 전에는 주문이 만들어지지 않습니다</p>
      <button
        type="button"
        data-action="create_draft"
        disabled={status !== "ready"}
        onClick={handleCreate}
        className="w-full h-[36px] rounded-[12px] bg-[#0f87c8] text-white text-[12px] font-bold disabled:opacity-50"
      >
        {status === "pending"
          ? "초안 만드는 중..."
          : status === "created"
            ? "초안 생성 완료"
            : "이 안으로 초안 만들기"}
      </button>
    </div>
  );
}

function DiffCard({
  action,
  activeDraftId,
  persistedState,
  onStateChange,
  onApplied,
  onOpenOrders,
  onForbidden,
  onError,
}: {
  action: ApplyDraftPatchAction;
  activeDraftId: string | null;
  persistedState: ChatActionCardState;
  onStateChange: (next: ChatActionCardState) => void;
  onApplied: (draft: OrderDetail) => void;
  onOpenOrders: () => void;
  onForbidden: (code: string, message: string) => void;
  onError: (msg: string) => void;
}) {
  const cardState = persistedState.status;
  const appliedVersion = persistedState.appliedVersion ?? null;
  const conflictText = persistedState.conflictText ?? null;
  const [mismatchText, setMismatchText] = useState<string | null>(null);

  async function handleApply() {
    if (cardState !== "ready") return;
    setMismatchText(null);
    if (!activeDraftId || action.draft_id !== activeDraftId) {
      setMismatchText("이 제안은 다른 초안에 대한 것입니다");
      return;
    }
    onStateChange({ status: "pending" });
    try {
      const updated = await patchOrderDraft(
        action.draft_id,
        action.quantities,
        action.expected_version,
      );
      onStateChange({ status: "applied", appliedVersion: updated.version });
      onApplied(updated);
    } catch (err) {
      if (isHttpError(err) && err.status === 409 && err.code === "version_conflict") {
        const currentVer = err.detail.current_version ?? "?";
        let msg = `초안이 그 사이 바뀌었습니다(현재 v${currentVer}).`;
        try {
          const latest = await getOrderDraft(action.draft_id);
          onApplied(latest);
          msg += " 최신 초안을 다시 불러왔습니다. 변경을 다시 요청해 주세요.";
        } catch {
          msg += " 최신 초안을 불러오지 못했습니다.";
        }
        onStateChange({ status: "conflict", conflictText: msg });
      } else if (isHttpError(err) && err.status === 403) {
        onStateChange({ status: "ready" });
        onForbidden(err.code, err.message);
      } else {
        onStateChange({ status: "ready" });
        onError(formatApiError(err));
      }
    }
  }

  return (
    <div
      data-diff-card=""
      data-draft-id={action.draft_id}
      data-expected-version={String(action.expected_version)}
      className="w-full bg-white border border-[#cfe5f3] rounded-[14px] p-[12px] flex flex-col gap-[8px] overflow-hidden"
    >
      <div className="flex items-center justify-between gap-[6px]">
        <span className="text-[12px] font-bold text-[#111]">초안 변경 제안</span>
        <span className="text-[10px] text-[#666] font-mono shrink-0">
          #{shortOrderId(action.draft_id)} · v{action.expected_version}
        </span>
      </div>

      {/* 품목별 변경 표 */}
      <table className="w-full table-fixed border-collapse text-[11px]" aria-label="품목별 수량 변경">
        <thead>
          <tr className="border-b border-[#e5e8ec] text-[#777] text-[10px]">
            <th className="text-left py-[4px] font-medium w-[42%]">품목</th>
            <th className="text-right py-[4px] font-medium w-[18%]">이전</th>
            <th className="text-right py-[4px] font-medium w-[22%]">변경</th>
            <th className="text-right py-[4px] font-medium w-[18%]">증감</th>
          </tr>
        </thead>
        <tbody>
          {action.changes.map((c) => (
            <tr key={c.product_id} className="border-b border-[#f2f4f7] last:border-b-0">
              <td className="py-[5px] pr-[4px] text-[#222] font-medium truncate">{c.name}</td>
              <td className="py-[5px] text-right text-[#666]">{c.before}</td>
              <td className="py-[5px] text-right font-bold text-[#111]">
                {c.after === 0 ? "제외" : c.after}
              </td>
              <td
                className={`py-[5px] text-right font-bold ${
                  c.delta > 0 ? "text-[#0f87c8]" : "text-[#d94324]"
                }`}
              >
                {signedNum(c.delta)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* 합계 변화 */}
      <div className="bg-[#f6f7f9] rounded-[10px] px-[10px] py-[7px] text-[11px] flex flex-col gap-[3px]">
        <div className="flex items-center justify-between gap-[6px]">
          <span className="text-[#666]">수량</span>
          <span className="font-bold text-[#222]">
            {action.before_total_quantity.toLocaleString("ko-KR")} →{" "}
            {action.after_total_quantity.toLocaleString("ko-KR")} ({signedNum(action.quantity_delta)})
          </span>
        </div>
        <div className="flex items-center justify-between gap-[6px]">
          <span className="text-[#666]">금액</span>
          <span className="font-bold text-[#222] text-right">
            {formatWon(action.before_total_amount)} → {formatWon(action.after_total_amount)} (
            {signedNum(action.amount_delta)}원)
          </span>
        </div>
      </div>

      {/* 예상 위험 */}
      <div className="bg-[#fafbfd] border border-[#eceff3] rounded-[10px] px-[10px] py-[7px] text-[11px] flex flex-col gap-[4px]">
        <div className="flex items-center gap-[5px] flex-wrap">
          <span className="text-[#666] font-bold">예상 위험</span>
          <RiskLevelPill level={action.risk_before.level} />
          <span className="text-[#888]">→</span>
          <RiskLevelPill level={action.risk_after.level} />
        </div>
        <p className="text-[#444] leading-[16px] break-words">{action.risk_after.summary}</p>
        {action.risk_after.items && action.risk_after.items.length > 0 && (
          <ul className="text-[10px] text-[#666] flex flex-col gap-[2px]">
            {action.risk_after.items.map((item) => (
              <li key={item.product_id} className="break-words">
                • {item.name}: {item.message}
              </li>
            ))}
          </ul>
        )}
      </div>

      {mismatchText && (
        <div
          role="alert"
          className="rounded-[10px] bg-[#fff2ec] border border-[#ffd4cc] px-[10px] py-[7px] text-[11px] text-[#b42c12]"
        >
          {mismatchText}
        </div>
      )}

      {conflictText && (
        <div
          data-version-conflict=""
          role="alert"
          className="rounded-[10px] bg-[#fff2ec] border border-[#ffd4cc] px-[10px] py-[7px] text-[11px] text-[#b42c12] break-words"
        >
          {conflictText}
        </div>
      )}

      <div className="flex flex-col gap-[5px]">
        <button
          type="button"
          data-action="apply_draft_patch"
          disabled={cardState !== "ready"}
          onClick={handleApply}
          className="w-full h-[36px] rounded-[12px] bg-[#0f87c8] text-white text-[12px] font-bold disabled:opacity-50"
        >
          {cardState === "pending"
            ? "적용 중..."
            : cardState === "applied"
              ? `적용됨 · v${appliedVersion ?? ""}`
              : cardState === "conflict"
                ? "기준 버전 만료"
                : "이 변경 적용"}
        </button>

        {cardState === "applied" ? (
          <button
            type="button"
            onClick={onOpenOrders}
            className="w-full h-[32px] rounded-[10px] bg-[#f0f6fa] text-[#0f87c8] text-[11px] font-bold"
          >
            발주 탭에서 확인하기
          </button>
        ) : (
          <p className="text-[10px] text-[#787878]">
            {cardState === "conflict"
              ? "최신 초안 기준으로 다시 요청해 주세요."
              : "누르기 전에는 초안이 바뀌지 않습니다"}
          </p>
        )}
      </div>
    </div>
  );
}

interface PipAiPageProps {
  storeId: string;
  storeName: string;
  activeDraft: OrderDetail | null;
  messages: ChatMessageEntry[];
  sessionId: string | null;
  cardStates: Record<string, ChatActionCardState>;
  initialQuery?: string;
  onConsumeInitialQuery?: () => void;
  onMessagesChange: (updater: (prev: ChatMessageEntry[]) => ChatMessageEntry[]) => void;
  onSessionIdChange: (sid: string | null) => void;
  onCardStateChange: (key: string, next: ChatActionCardState) => void;
  onResetCardStates: () => void;
  onDraftChange: (draft: OrderDetail) => void;
  onNavigate: (tab: ScreenKey) => void;
  onRefreshRecentOrders: () => void;
}

export default function PipAiPage({
  storeId,
  storeName,
  activeDraft,
  messages,
  sessionId,
  cardStates,
  initialQuery,
  onConsumeInitialQuery,
  onMessagesChange,
  onSessionIdChange,
  onCardStateChange,
  onResetCardStates,
  onDraftChange,
  onNavigate,
  onRefreshRecentOrders,
}: PipAiPageProps) {
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [forbidden, setForbidden] = useState<{ code: string; message: string } | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const editableDraftId =
    activeDraft && activeDraft.store_id === storeId && activeDraft.status !== "CONFIRMED"
      ? activeDraft.draft_order_id
      : null;

  useEffect(() => {
    document.body.dataset.chatPending = pending ? "true" : "false";
    return () => {
      document.body.dataset.chatPending = "false";
    };
  }, [pending]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages.length, pending]);

  async function submitMessage(rawText: string) {
    const text = rawText.trim();
    if (!text || !storeId || pending) return;
    setInput("");
    setForbidden(null);
    setPending(true);
    document.body.dataset.chatPending = "true";

    const userMsg: ChatMessageEntry = {
      id: `u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      role: "user",
      text,
      time: nowTimeLabel(),
    };
    onMessagesChange((prev) => [...prev, userMsg]);

    try {
      const res = await sendChat({
        store_id: storeId,
        message: text,
        session_id: sessionId,
        context: {
          current_page: "chat",
          ...(editableDraftId ? { active_draft_id: editableDraftId } : {}),
        },
      });
      onSessionIdChange(res.session_id);
      const mode: ExecutionMode | undefined = res.execution_mode ?? res.trace?.mode;
      const assistantMsg: ChatMessageEntry = {
        id: `a-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        role: "assistant",
        text: res.answer,
        time: nowTimeLabel(),
        executionMode: mode,
        actions: res.actions ?? [],
        trace: res.trace,
      };
      onMessagesChange((prev) => [...prev, assistantMsg]);
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      }
      const errMsg: ChatMessageEntry = {
        id: `e-${Date.now()}`,
        role: "assistant",
        text: formatApiError(err),
        time: nowTimeLabel(),
        errorStatus: isHttpError(err) ? err.status : undefined,
        errorCode: isHttpError(err) ? err.code : undefined,
      };
      onMessagesChange((prev) => [...prev, errMsg]);
    } finally {
      setPending(false);
      document.body.dataset.chatPending = "false";
    }
  }

  useEffect(() => {
    const q = initialQuery?.trim();
    if (!q || !storeId) return;
    onConsumeInitialQuery?.();
    submitMessage(q);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialQuery, storeId]);

  function handleResetChat() {
    onSessionIdChange(null);
    onMessagesChange(() => []);
    onResetCardStates();
    setForbidden(null);
  }

  async function handleActionNavigation(action: ChatAction) {
    if (action.type === "open_order_options") {
      onNavigate("orders");
    } else if (action.type === "open_order_draft") {
      if (action.draft_order_id) {
        try {
          const fresh = await getOrderDraft(action.draft_order_id);
          onDraftChange(fresh);
        } catch (err) {
          setToast(formatApiError(err));
        }
      }
      onNavigate("orders");
    }
  }

  const suggestions = editableDraftId
    ? ["브라우니만 10개 줄여줘", ...BASE_SUGGESTIONS]
    : BASE_SUGGESTIONS;

  return (
    <div
      data-screen="chat"
      className="flex flex-col bg-white h-[calc(100dvh-134px)] min-h-[480px] max-w-full overflow-hidden"
    >
      {/* 상단 채팅 헤더 */}
      <div className="bg-white border-b border-[#ebebeb] flex items-center justify-between px-[16px] py-[10px] shrink-0 gap-[8px]">
        <div className="flex items-center gap-[8px] min-w-0">
          <div
            className="rounded-[14px] shrink-0 size-[34px] flex items-center justify-center"
            style={{
              background:
                "linear-gradient(90deg, rgba(56,169,215,0.14) 0%, rgba(235,237,239,1) 100%)",
            }}
          >
            <PipAiMark />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-[5px]">
              <p className="text-[#111] text-[14px] font-bold leading-[18px]">PIP AI</p>
              {editableDraftId && activeDraft && (
                <span className="text-[10px] font-bold px-[6px] py-[1px] rounded-full bg-[#eaf6ff] text-[#0f87c8] shrink-0">
                  초안 #{shortOrderId(editableDraftId)} v{activeDraft.version}
                </span>
              )}
            </div>
            <p className="text-[#777] text-[10px] leading-[14px] truncate">{storeName}</p>
          </div>
        </div>

        <button
          type="button"
          onClick={handleResetChat}
          className="flex items-center justify-center gap-[3px] bg-[#f5f6f8] border border-[#dadada] rounded-[16px] h-[28px] px-[10px] text-[#222] text-[11px] font-bold shrink-0"
        >
          <span>+</span>
          <span>새 채팅</span>
        </button>
      </div>

      {/* 메시지 영역 */}
      <div
        ref={scrollRef}
        className="flex-1 overflow-y-auto overflow-x-hidden px-[14px] pt-[14px] pb-[16px] flex flex-col gap-[12px]"
      >
        {forbidden && <ForbiddenNotice code={forbidden.code} message={forbidden.message} />}

        {/* 초기 안내 + 빠른 질문 */}
        <div className="flex items-start gap-[8px]">
          <AiAvatar />
          <div className="flex-1 min-w-0 flex flex-col gap-[8px]">
            <div className="bg-[#f5f5f5] rounded-[12px] rounded-tl-none p-[11px] text-[#111] text-[12px] leading-[18px]">
              <p className="font-bold">안녕하세요. PIP AI입니다.</p>
              <p className="text-[#555] mt-[2px]">
                매출, 재고, 발주 제안을 질문하시면 근거와 함께 안내해 드립니다.
              </p>
            </div>
            <div className="flex flex-wrap gap-[6px]">
              {suggestions.map((q) => (
                <button
                  key={q}
                  type="button"
                  disabled={pending}
                  onClick={() => submitMessage(q)}
                  className="text-left bg-white border border-[#d6e4ee] hover:bg-[#f4fafe] rounded-[14px] px-[10px] py-[6px] text-[11px] font-medium text-[#2c5d78] leading-[15px] max-w-full break-words disabled:opacity-50"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* 대화 내역 */}
        {messages.map((msg) => {
          if (msg.role === "user") {
            return (
              <div
                key={msg.id}
                data-chat-message="user"
                className="flex flex-col gap-[3px] items-end self-end max-w-[82%]"
              >
                <div className="bg-[#38a9d7] rounded-[12px] rounded-br-[2px] px-[12px] py-[8px] text-white text-[12px] font-medium leading-[18px] whitespace-pre-wrap break-words max-w-full">
                  {msg.text}
                </div>
                <span className="text-[#888] text-[9px]">{msg.time}</span>
              </div>
            );
          }

          const modeLabel = msg.executionMode
            ? MODE_LABELS[msg.executionMode] ?? msg.executionMode
            : null;
          const hasTools = (msg.trace?.tool_calls?.length ?? 0) > 0;

          return (
            <div
              key={msg.id}
              data-chat-message="assistant"
              className="flex items-start gap-[8px] max-w-full min-w-0"
            >
              <AiAvatar />
              <div className="flex-1 min-w-0 flex flex-col gap-[6px] max-w-[calc(100%-38px)]">
                {msg.errorStatus === 403 && msg.errorCode ? (
                  <ForbiddenNotice code={msg.errorCode} message={msg.text} />
                ) : (
                  <div className="bg-[#f5f5f5] rounded-[12px] rounded-tl-none px-[12px] py-[9px] text-[#111] text-[12px] leading-[18px] whitespace-pre-line break-words">
                    {msg.text}
                  </div>
                )}

                {msg.executionMode && modeLabel && (
                  <div className="flex items-center gap-[6px] flex-wrap">
                    <span
                      data-execution-mode={msg.executionMode}
                      className="inline-flex items-center px-[8px] py-[2px] rounded-full bg-[#eaf6ff] text-[#0f87c8] text-[10px] font-bold"
                    >
                      {modeLabel}
                    </span>
                    <span className="text-[#999] text-[9px]">{msg.time}</span>
                  </div>
                )}

                {!msg.executionMode && (
                  <span className="text-[#999] text-[9px]">{msg.time}</span>
                )}

                {hasTools && msg.trace && (
                  <ToolTimeline trace={msg.trace} modeLabel={modeLabel ?? "도구 에이전트"} />
                )}

                {(msg.actions ?? []).map((action, idx) => {
                  const cardKey = `${msg.id}-${idx}`;
                  const persisted = cardStates[cardKey] ?? { status: "ready" };
                  if (action.type === "create_draft") {
                    return (
                      <ProposalCard
                        key={`${msg.id}-create-${idx}`}
                        action={action}
                        storeId={storeId}
                        cardState={persisted}
                        onCardStateChange={(next) => onCardStateChange(cardKey, next)}
                        onCreated={(draft) => {
                          onDraftChange(draft);
                          onRefreshRecentOrders();
                          onNavigate("orders");
                        }}
                        onForbidden={(code, message) => setForbidden({ code, message })}
                        onError={(m) => setToast(m)}
                      />
                    );
                  }
                  if (action.type === "apply_draft_patch") {
                    return (
                      <DiffCard
                        key={`${msg.id}-patch-${idx}`}
                        action={action}
                        activeDraftId={editableDraftId}
                        persistedState={persisted}
                        onStateChange={(next) => onCardStateChange(cardKey, next)}
                        onApplied={(draft) => {
                          onDraftChange(draft);
                          onRefreshRecentOrders();
                        }}
                        onOpenOrders={() => onNavigate("orders")}
                        onForbidden={(code, message) => setForbidden({ code, message })}
                        onError={(m) => setToast(m)}
                      />
                    );
                  }
                  if (action.type === "open_order_options" || action.type === "open_order_draft") {
                    return (
                      <button
                        key={`${msg.id}-nav-${idx}`}
                        type="button"
                        data-action={action.type}
                        onClick={() => handleActionNavigation(action)}
                        className="self-start px-[12px] py-[7px] rounded-[12px] bg-[#eaf6ff] border border-[#c6e3f5] text-[#0f87c8] text-[11px] font-bold"
                      >
                        {action.label}
                      </button>
                    );
                  }
                  return null;
                })}
              </div>
            </div>
          );
        })}

        {pending && (
          <div className="flex items-start gap-[8px]">
            <AiAvatar />
            <div className="bg-[#f5f5f5] rounded-[12px] rounded-tl-none px-[12px] py-[8px] text-[#666] text-[12px]">
              답변을 준비하고 있습니다...
            </div>
          </div>
        )}
      </div>

      {/* 입력 폼 */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          submitMessage(input);
        }}
        className="border-t border-[#ebebeb] bg-white px-[12px] py-[9px] flex items-center gap-[8px] shrink-0"
      >
        <input
          type="text"
          data-chat-input=""
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={pending}
          maxLength={500}
          placeholder="질문을 입력하세요 (예: 오늘 매출 어때?)"
          className="flex-1 min-w-0 h-[38px] px-[12px] rounded-[19px] bg-[#f5f6f8] border border-[#e2e5e9] text-[12px] text-[#111] placeholder:text-[#888]"
        />
        <button
          type="submit"
          data-chat-send=""
          disabled={pending || !input.trim()}
          className="h-[38px] px-[15px] rounded-[19px] bg-[#38a9d7] text-white text-[12px] font-bold shrink-0 disabled:opacity-45"
        >
          전송
        </button>
      </form>

      <Toast message={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
