import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import {
  ApiError,
  createOrderDraft,
  formatApiError,
  getOrderDraft,
  patchOrderDraft,
  postChat,
} from "../../lib/api";
import { EXECUTION_MODE_LABEL, formatKRW, formatNum, shortId } from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type {
  ApplyDraftPatchAction,
  ChatAction,
  ChatResponse,
  CreateDraftAction,
  ToolAgentTrace,
  ToolCallTrace,
} from "../../types/api";

const PAGE_META: Record<string, { label: string; key: string }> = {
  "/": { label: "HQ 종합 현황", key: "dashboard" },
  "/dashboard": { label: "HQ 종합 현황", key: "dashboard" },
  "/store-ops": { label: "점포 운영 현황", key: "store-ops" },
  "/sales": { label: "매출 분석", key: "sales" },
  "/inventory": { label: "재고 관리", key: "inventory" },
  "/reports": { label: "리포트", key: "reports" },
  "/orders": { label: "발주 현황", key: "orders" },
  "/alerts": { label: "알림 현황", key: "alerts" },
};

const HQ_QUICK_CHIPS: string[] = [
  "전체 점포 매출 비교해줘",
  "주말 대비 추천해줘",
  "전주 대비 폐기량 알려줘",
  "재고 부족한 품목 알려줘",
  "전월 대비 배달 주문 건수 비교해줘",
];

interface ChatTurn {
  id: number;
  role: "user" | "assistant";
  text: string;
  storeId: string;
  error?: boolean;
  response?: ChatResponse;
}

interface AgentChatPanelProps {
  open: boolean;
  onClose: () => void;
}

function signedNum(n: number): string {
  return `${n > 0 ? "+" : ""}${formatNum(n)}`;
}

function riskColor(level: string): { bg: string; color: string } {
  if (level === "HIGH") return { bg: "#fef2f2", color: "#dc2626" };
  if (level === "MEDIUM") return { bg: "#fffbeb", color: "#d97706" };
  return { bg: "#f0fdf4", color: "#16a34a" };
}

function ToolTimeline({
  mode,
  toolAgent,
  toolCalls,
}: {
  mode: string;
  toolAgent?: ToolAgentTrace | null;
  toolCalls: ToolCallTrace[];
}) {
  const [expanded, setExpanded] = useState(false);
  const modeLabel = EXECUTION_MODE_LABEL[mode] ?? mode;

  return (
    <div style={{ width: "100%", marginTop: 4 }}>
      <button
        type="button"
        data-tool-timeline-toggle=""
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 6,
          padding: "4px 10px",
          borderRadius: 999,
          border: "1px solid #e2e8f0",
          background: "#f8fafc",
          color: "#334155",
          fontSize: 11,
          fontWeight: 700,
          cursor: "pointer",
        }}
      >
        <span>{expanded ? "▾" : "▸"}</span>
        <span>
          도구 {toolCalls.length}회 · {modeLabel}
        </span>
      </button>

      <section
        data-tool-timeline=""
        hidden={!expanded}
        style={{
          marginTop: 6,
          padding: "10px 12px",
          borderRadius: 12,
          border: "1px solid #e2e8f0",
          background: "#f8fafc",
          fontSize: 11,
          color: "#334155",
        }}
      >
        {toolAgent && (
          <div style={{ marginBottom: 8, paddingBottom: 6, borderBottom: "1px solid #e2e8f0" }}>
            <div style={{ fontWeight: 800, color: "#0f172a" }}>
              {toolAgent.planner === "mock"
                ? "고정 패턴 플래너(모델 호출 없음)"
                : "모델 function calling"}
            </div>
            <div style={{ color: "#64748b", marginTop: 2 }}>
              계획 {toolAgent.steps}/{toolAgent.max_steps} · 도구 {toolCalls.length}/
              {toolAgent.max_tool_calls} · {toolAgent.stop_reason}
            </div>
          </div>
        )}

        <ol style={{ margin: 0, padding: 0, listStyle: "none", display: "flex", flexDirection: "column", gap: 6 }}>
          {toolCalls.map((entry) => {
            const blocked = entry.status === "BLOCK";
            const argsJson = JSON.stringify(entry.arguments ?? {});
            const resultLine = blocked
              ? [entry.reason, entry.detail].filter(Boolean).join(" · ")
              : entry.summary ?? "";
            return (
              <li
                key={`${entry.step}-${entry.order}-${entry.tool}`}
                data-tool-call=""
                data-status={entry.status}
                style={{
                  padding: "6px 8px",
                  borderRadius: 8,
                  background: "#fff",
                  border: `1px solid ${blocked ? "#fecaca" : "#e2e8f0"}`,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  <span style={{ color: "#94a3b8", fontWeight: 700 }}>#{entry.order}</span>
                  <code
                    style={{
                      fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                      fontSize: 11,
                      fontWeight: 700,
                      color: "#0f172a",
                    }}
                  >
                    {entry.tool}
                  </code>
                  <span
                    style={{
                      padding: "1px 6px",
                      borderRadius: 999,
                      fontSize: 10,
                      fontWeight: 800,
                      background: blocked ? "#fef2f2" : "#f0fdf4",
                      color: blocked ? "#dc2626" : "#15803d",
                    }}
                  >
                    {entry.status}
                  </span>
                  <span style={{ marginLeft: "auto", color: "#94a3b8", fontSize: 10 }}>
                    {Number(entry.duration_ms).toFixed(1)}ms
                  </span>
                </div>
                <div
                  title={argsJson}
                  style={{
                    marginTop: 3,
                    fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                    fontSize: 10,
                    color: "#64748b",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {argsJson}
                </div>
                {resultLine && (
                  <div
                    style={{
                      marginTop: 3,
                      color: blocked ? "#b91c1c" : "#334155",
                      lineHeight: 1.4,
                    }}
                  >
                    {resultLine}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}

function ProposalActionCard({
  action,
  storeId,
}: {
  action: CreateDraftAction;
  storeId: string;
}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [forbiddenMsg, setForbiddenMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const noticeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (forbiddenMsg || errorMsg) {
      noticeRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [forbiddenMsg, errorMsg]);

  const handleCreate = async () => {
    if (busy || createdId) return;
    setBusy(true);
    setForbiddenMsg(null);
    setErrorMsg(null);
    try {
      const payload: {
        store_id: string;
        reference_date?: string | null;
        option_id?: string | null;
        quantities?: Record<string, number> | null;
      } = { store_id: storeId };
      if (action.reference_date) {
        payload.reference_date = action.reference_date;
      } else if (action.option_id) {
        payload.option_id = action.option_id;
      }
      if (action.quantities) {
        payload.quantities = action.quantities;
      }
      const order = await createOrderDraft(payload);
      setCreatedId(order.draft_order_id);
      navigate("/orders");
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setForbiddenMsg(
          `본사 권한으로는 발주 초안을 만들 수 없습니다(${err.status} ${err.code}). 점주 콘솔에서 진행합니다.`,
        );
      } else {
        setErrorMsg(formatApiError(err));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-proposal-card=""
      style={{
        width: "100%",
        padding: "10px 12px",
        borderRadius: 12,
        border: "1px solid #fed7aa",
        background: "#fffaf5",
        display: "flex",
        flexDirection: "column",
        gap: 8,
      }}
    >
      <div style={{ fontSize: 12, fontWeight: 800, color: "#111827" }}>
        {action.label || "발주 초안 제안"}
      </div>
      <div style={{ fontSize: 11, color: "#64748b" }}>
        누르기 전에는 주문이 만들어지지 않습니다.
      </div>
      <button
        type="button"
        data-action="create_draft"
        disabled={busy || Boolean(createdId)}
        onClick={() => void handleCreate()}
        style={{
          height: 34,
          padding: "0 12px",
          borderRadius: 10,
          border: 0,
          background:
            busy || createdId ? "#cbd5e1" : "linear-gradient(135deg, #ff6e00, #e91e8c)",
          color: "#fff",
          fontSize: 12,
          fontWeight: 800,
          cursor: busy || createdId ? "not-allowed" : "pointer",
          alignSelf: "flex-start",
        }}
      >
        {busy ? "요청 중..." : createdId ? `초안 생성됨 (${shortId(createdId)})` : "이 안으로 초안 만들기"}
      </button>

      {forbiddenMsg && (
        <div
          ref={noticeRef}
          data-forbidden-notice=""
          role="alert"
          style={{
            padding: "8px 10px",
            borderRadius: 10,
            background: "#fef2f2",
            border: "1px solid #fecaca",
            color: "#991b1b",
            fontSize: 11,
            lineHeight: 1.5,
          }}
        >
          <div>{forbiddenMsg}</div>
          <a
            href="/pos/"
            style={{
              display: "inline-block",
              marginTop: 4,
              color: "#b91c1c",
              fontWeight: 800,
              textDecoration: "underline",
            }}
          >
            점주 콘솔(/pos/)로 이동
          </a>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          style={{
            padding: "8px 10px",
            borderRadius: 10,
            background: "#fef2f2",
            border: "1px solid #fecaca",
            color: "#991b1b",
            fontSize: 11,
          }}
        >
          {errorMsg}
        </div>
      )}
    </div>
  );
}

function DraftDiffActionCard({ action }: { action: ApplyDraftPatchAction }) {
  const [status, setStatus] = useState<"ready" | "pending" | "applied" | "conflict">("ready");
  const [appliedVersion, setAppliedVersion] = useState<number | null>(null);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);
  const [forbiddenMsg, setForbiddenMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const noticeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (forbiddenMsg || conflictMsg || errorMsg) {
      noticeRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [forbiddenMsg, conflictMsg, errorMsg]);

  const handleApply = async () => {
    if (status !== "ready") return;
    setStatus("pending");
    setConflictMsg(null);
    setForbiddenMsg(null);
    setErrorMsg(null);
    try {
      const updated = await patchOrderDraft(action.draft_id, {
        quantities: action.quantities,
        expected_version: action.expected_version,
      });
      setAppliedVersion(updated.version);
      setStatus("applied");
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setForbiddenMsg(
          `본사 권한으로는 초안을 수정할 수 없습니다(${err.status} ${err.code}). 점주 콘솔에서 진행합니다.`,
        );
        setStatus("ready");
      } else if (err instanceof ApiError && err.status === 409 && err.code === "version_conflict") {
        let msg = `초안이 그 사이 바뀌었습니다(현재 v${err.currentVersion ?? "?"}).`;
        try {
          await getOrderDraft(action.draft_id);
          msg += " 최신 초안을 다시 불러왔습니다. 변경을 다시 요청해 주세요.";
        } catch {
          msg += " 최신 초안을 다시 확인해 주세요.";
        }
        setConflictMsg(msg);
        setStatus("conflict");
      } else {
        setErrorMsg(formatApiError(err));
        setStatus("ready");
      }
    }
  };

  const beforeRiskStyle = riskColor(action.risk_before.level);
  const afterRiskStyle = riskColor(action.risk_after.level);

  return (
    <div
      data-diff-card=""
      data-draft-id={action.draft_id}
      data-expected-version={String(action.expected_version)}
      style={{
        width: "100%",
        padding: "10px 12px",
        borderRadius: 12,
        border: "1px solid #cbd5e1",
        background: "#fff",
        display: "flex",
        flexDirection: "column",
        gap: 8,
        fontSize: 11,
      }}
    >
      <div>
        <div style={{ fontSize: 12, fontWeight: 800, color: "#111827" }}>초안 변경 제안</div>
        <div style={{ color: "#64748b", marginTop: 2 }}>
          초안 {shortId(action.draft_id)} · v{action.expected_version} 기준
        </div>
      </div>

      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11 }}>
        <thead>
          <tr style={{ background: "#f8fafc", color: "#64748b" }}>
            <th style={{ textAlign: "left", padding: "4px 6px" }}>품목</th>
            <th style={{ textAlign: "right", padding: "4px 6px" }}>이전</th>
            <th style={{ textAlign: "right", padding: "4px 6px" }}>변경</th>
            <th style={{ textAlign: "right", padding: "4px 6px" }}>증감</th>
          </tr>
        </thead>
        <tbody>
          {action.changes.map((item) => (
            <tr key={item.product_id} style={{ borderTop: "1px solid #f1f5f9" }}>
              <td style={{ padding: "4px 6px", fontWeight: 600 }}>{item.name}</td>
              <td style={{ padding: "4px 6px", textAlign: "right" }}>{formatNum(item.before)}</td>
              <td style={{ padding: "4px 6px", textAlign: "right" }}>
                {formatNum(item.after)}
                {item.after === 0 ? " (제외)" : ""}
              </td>
              <td
                style={{
                  padding: "4px 6px",
                  textAlign: "right",
                  fontWeight: 700,
                  color: item.delta > 0 ? "#16a34a" : "#dc2626",
                }}
              >
                {signedNum(item.delta)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div style={{ background: "#f8fafc", borderRadius: 8, padding: "6px 8px", color: "#334155" }}>
        <div>
          수량: {formatNum(action.before_total_quantity)} → {formatNum(action.after_total_quantity)}{" "}
          ({signedNum(action.quantity_delta)})
        </div>
        <div>
          금액: {formatKRW(action.before_total_amount)} → {formatKRW(action.after_total_amount)} (
          {signedNum(action.amount_delta)}원)
        </div>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span style={{ fontWeight: 700, color: "#475569" }}>예상 위험</span>
          <span
            style={{
              padding: "1px 6px",
              borderRadius: 999,
              fontWeight: 800,
              background: beforeRiskStyle.bg,
              color: beforeRiskStyle.color,
            }}
          >
            {action.risk_before.level}
          </span>
          <span>→</span>
          <span
            style={{
              padding: "1px 6px",
              borderRadius: 999,
              fontWeight: 800,
              background: afterRiskStyle.bg,
              color: afterRiskStyle.color,
            }}
          >
            {action.risk_after.level}
          </span>
        </div>
        <div style={{ color: "#475569" }}>{action.risk_after.summary}</div>
        {action.risk_after.items && action.risk_after.items.length > 0 && (
          <ul style={{ margin: "2px 0 0", paddingLeft: 16, color: "#64748b" }}>
            {action.risk_after.items.map((it) => (
              <li key={it.product_id}>
                {it.name}: {it.message}
              </li>
            ))}
          </ul>
        )}
      </div>

      <button
        type="button"
        data-action="apply_draft_patch"
        disabled={status !== "ready"}
        onClick={() => void handleApply()}
        style={{
          height: 32,
          padding: "0 12px",
          borderRadius: 10,
          border: 0,
          background:
            status === "ready" ? "linear-gradient(135deg, #ff6e00, #e91e8c)" : "#cbd5e1",
          color: "#fff",
          fontSize: 12,
          fontWeight: 800,
          cursor: status === "ready" ? "pointer" : "not-allowed",
          alignSelf: "flex-start",
        }}
      >
        {status === "pending"
          ? "적용 중..."
          : status === "applied" && appliedVersion !== null
            ? `적용됨 · v${appliedVersion}`
            : "이 변경 적용"}
      </button>

      {conflictMsg && (
        <div
          data-version-conflict=""
          role="alert"
          style={{
            padding: "8px 10px",
            borderRadius: 10,
            background: "#fffbeb",
            border: "1px solid #fde68a",
            color: "#92400e",
          }}
        >
          {conflictMsg}
        </div>
      )}

      {forbiddenMsg && (
        <div
          ref={noticeRef}
          data-forbidden-notice=""
          role="alert"
          style={{
            padding: "8px 10px",
            borderRadius: 10,
            background: "#fef2f2",
            border: "1px solid #fecaca",
            color: "#991b1b",
          }}
        >
          <div>{forbiddenMsg}</div>
          <a
            href="/pos/"
            style={{
              display: "inline-block",
              marginTop: 4,
              color: "#b91c1c",
              fontWeight: 800,
              textDecoration: "underline",
            }}
          >
            점주 콘솔(/pos/)로 이동
          </a>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          style={{
            padding: "8px 10px",
            borderRadius: 10,
            background: "#fef2f2",
            border: "1px solid #fecaca",
            color: "#991b1b",
          }}
        >
          {errorMsg}
        </div>
      )}
    </div>
  );
}

export function AgentChatPanel({ open, onClose }: AgentChatPanelProps) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { stores, selectedStoreId } = useStoreFilter();

  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const nextIdRef = useRef(1);

  const pageInfo = PAGE_META[pathname] ?? PAGE_META["/"];
  const activeStore = stores.find((s) => s.store_id === selectedStoreId) ?? stores[0];
  const effectiveStoreId = activeStore?.store_id ?? selectedStoreId;

  useEffect(() => {
    document.body.dataset.chatPending = pending ? "true" : "false";
  }, [pending]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, pending]);

  useEffect(() => {
    if (open) {
      const timer = window.setTimeout(() => inputRef.current?.focus(), 180);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [open]);

  const handleReset = () => {
    setMessages([]);
    setSessionId(null);
  };

  const sendMessage = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || pending) return;
    if (!effectiveStoreId) return;

    const userTurnId = nextIdRef.current++;
    setMessages((prev) => [
      ...prev,
      { id: userTurnId, role: "user", text, storeId: effectiveStoreId },
    ]);
    setInput("");
    setPending(true);
    document.body.dataset.chatPending = "true";

    try {
      const res = await postChat({
        store_id: effectiveStoreId,
        message: text,
        session_id: sessionId,
        context: {
          current_page: pageInfo.key,
          active_draft_id: null,
        },
      });
      setSessionId(res.session_id);
      const assistantTurnId = nextIdRef.current++;
      setMessages((prev) => [
        ...prev,
        {
          id: assistantTurnId,
          role: "assistant",
          text: res.answer,
          storeId: effectiveStoreId,
          response: res,
        },
      ]);
    } catch (err) {
      const errTurnId = nextIdRef.current++;
      setMessages((prev) => [
        ...prev,
        {
          id: errTurnId,
          role: "assistant",
          text: formatApiError(err),
          storeId: effectiveStoreId,
          error: true,
        },
      ]);
    } finally {
      setPending(false);
      document.body.dataset.chatPending = "false";
    }
  };

  const renderAction = (action: ChatAction, storeId: string, idx: number) => {
    if (action.type === "create_draft") {
      return <ProposalActionCard key={`create-${idx}`} action={action} storeId={storeId} />;
    }
    if (action.type === "apply_draft_patch") {
      return <DraftDiffActionCard key={`patch-${idx}`} action={action} />;
    }
    if (action.type === "open_order_options" || action.type === "open_order_draft") {
      return (
        <button
          key={`nav-${idx}`}
          type="button"
          data-action={action.type}
          onClick={() => navigate("/orders")}
          style={{
            padding: "8px 12px",
            borderRadius: 10,
            border: "1px solid #e7ebf3",
            background: "#fff",
            color: "#111827",
            fontSize: 12,
            fontWeight: 700,
            cursor: "pointer",
            textAlign: "left",
          }}
        >
          {action.label} →
        </button>
      );
    }
    return null;
  };

  return (
    <div
      style={{
        gridArea: "chatpanel",
        display: "flex",
        flexDirection: "row",
        height: "100%",
        overflow: "hidden",
        position: "relative",
      }}
    >
      <button
        type="button"
        onClick={onClose}
        title={open ? "HQ AI 닫기" : "HQ AI 열기"}
        style={{
          position: "absolute",
          left: -20,
          top: "50%",
          transform: "translateY(-50%)",
          zIndex: 10,
          width: 20,
          height: 48,
          background: "linear-gradient(135deg, #ff6e00, #e91e8c)",
          border: 0,
          borderRadius: "8px 0 0 8px",
          color: "#fff",
          cursor: "pointer",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontSize: 11,
          fontWeight: 800,
        }}
      >
        {open ? "›" : "‹"}
      </button>

      <div
        style={{
          display: "flex",
          flexDirection: "column",
          height: "100%",
          width: "100%",
          background: "#fff",
          borderLeft: "1px solid #e7ebf3",
          overflow: "hidden",
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: "14px 16px",
            background: "linear-gradient(135deg, #111827, #1f2937)",
            color: "#fff",
            flexShrink: 0,
            display: "flex",
            alignItems: "center",
            gap: 10,
          }}
        >
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 11,
              background: "linear-gradient(135deg, #ff6e00, #e91e8c)",
              display: "grid",
              placeItems: "center",
              fontSize: 15,
              flexShrink: 0,
            }}
          >
            ✦
          </div>
          <div style={{ minWidth: 0, flex: 1 }}>
            <p style={{ margin: 0, fontSize: 14, fontWeight: 800 }}>HQ AI</p>
            <p
              style={{
                margin: "2px 0 0",
                fontSize: 11,
                color: "rgba(255,255,255,.65)",
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {pageInfo.label} · {activeStore ? activeStore.store_name : "점포 불러오는 중"}
            </p>
          </div>
          <button
            type="button"
            onClick={handleReset}
            style={{
              padding: "4px 9px",
              borderRadius: 8,
              border: "1px solid rgba(255,255,255,0.22)",
              background: "rgba(255,255,255,0.08)",
              color: "#fff",
              fontSize: 11,
              fontWeight: 700,
              cursor: "pointer",
              flexShrink: 0,
            }}
          >
            새 대화
          </button>
        </div>

        {/* Messages */}
        <div
          style={{
            flex: 1,
            overflowY: "auto",
            padding: 14,
            display: "flex",
            flexDirection: "column",
            gap: 14,
          }}
        >
          {messages.length === 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div
                style={{
                  padding: "12px 14px",
                  borderRadius: 14,
                  background: "linear-gradient(135deg, rgba(255,110,0,.06), rgba(233,30,140,.04))",
                  border: "1px solid rgba(255,110,0,.15)",
                  fontSize: 12,
                  color: "#374151",
                  lineHeight: 1.65,
                }}
              >
                <strong style={{ color: "#ff6e00" }}>HQ AI</strong>가 본사 권한(hq_admin)으로{" "}
                {stores.length > 0 ? `${stores.length}개 점포` : "전 점포"} 데이터를 조회합니다.
                발주 초안 작성·확정은 점주 권한 전용이며, 버튼을 누르면 서버의 권한 경계를 확인할 수
                있습니다.
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <p
                  style={{
                    margin: "0 0 2px",
                    fontSize: 10,
                    color: "#9ca3af",
                    fontWeight: 700,
                    letterSpacing: "0.06em",
                  }}
                >
                  빠른 질문
                </p>
                {HQ_QUICK_CHIPS.map((text) => (
                  <button
                    type="button"
                    key={text}
                    disabled={pending || !effectiveStoreId}
                    onClick={() => void sendMessage(text)}
                    style={{
                      padding: "9px 12px",
                      borderRadius: 10,
                      border: "1px solid #e7ebf3",
                      background: "#fff",
                      fontSize: 12,
                      fontWeight: 600,
                      color: "#374151",
                      cursor: pending || !effectiveStoreId ? "not-allowed" : "pointer",
                      textAlign: "left",
                    }}
                  >
                    {text}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg) => {
            const res = msg.response;
            const mode = res?.execution_mode ?? res?.trace?.mode ?? "";
            const modeLabel = EXECUTION_MODE_LABEL[mode] ?? mode;
            const toolCalls = res?.trace?.tool_calls ?? [];
            const actions = res?.actions ?? [];

            return (
              <div
                key={msg.id}
                data-chat-message={msg.role}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: msg.role === "user" ? "flex-end" : "flex-start",
                  gap: 6,
                }}
              >
                {msg.role === "assistant" && (
                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    <span
                      style={{
                        fontSize: 10,
                        color: "#6b7280",
                        fontWeight: 800,
                        letterSpacing: "0.04em",
                      }}
                    >
                      HQ AI
                    </span>
                    {mode && (
                      <span
                        data-execution-mode={mode}
                        style={{
                          padding: "2px 7px",
                          borderRadius: 999,
                          fontSize: 10,
                          fontWeight: 800,
                          background: mode === "tool_agent" ? "#fff3e8" : "#eff6ff",
                          color: mode === "tool_agent" ? "#c2410c" : "#1d4ed8",
                          border: `1px solid ${mode === "tool_agent" ? "#fdba74" : "#bfdbfe"}`,
                        }}
                      >
                        {modeLabel}
                      </span>
                    )}
                  </div>
                )}

                <div
                  style={{
                    maxWidth: "94%",
                    padding: "10px 13px",
                    borderRadius:
                      msg.role === "user" ? "16px 16px 4px 16px" : "16px 16px 16px 4px",
                    background:
                      msg.role === "user"
                        ? "linear-gradient(135deg,#ff6e00,#e91e8c)"
                        : msg.error
                          ? "#fef2f2"
                          : "#f3f4f6",
                    color: msg.role === "user" ? "#fff" : msg.error ? "#991b1b" : "#111827",
                    fontSize: 12,
                    lineHeight: 1.65,
                    fontWeight: 500,
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                  }}
                >
                  {msg.text}
                </div>

                {msg.role === "assistant" && actions.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, width: "100%" }}>
                    {actions.map((action, idx) => renderAction(action, msg.storeId, idx))}
                  </div>
                )}

                {msg.role === "assistant" && toolCalls.length > 0 && (
                  <ToolTimeline
                    mode={mode || "tool_agent"}
                    toolAgent={res?.trace?.tool_agent}
                    toolCalls={toolCalls}
                  />
                )}
              </div>
            );
          })}

          {pending && (
            <div style={{ display: "flex", alignItems: "flex-start" }}>
              <div
                style={{
                  padding: "9px 14px",
                  borderRadius: "16px 16px 16px 4px",
                  background: "#f3f4f6",
                  fontSize: 12,
                  color: "#6b7280",
                  fontWeight: 600,
                }}
              >
                응답을 생성하는 중입니다...
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* Input */}
        <div
          style={{
            padding: "12px 14px",
            borderTop: "1px solid #e7ebf3",
            display: "flex",
            gap: 8,
            flexShrink: 0,
            background: "#fff",
          }}
        >
          <input
            ref={inputRef}
            data-chat-input=""
            type="text"
            value={input}
            disabled={pending || !effectiveStoreId}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                void sendMessage(input);
              }
            }}
            placeholder="HQ AI에게 질문하세요..."
            style={{
              flex: 1,
              height: 40,
              borderRadius: 12,
              border: "1px solid #e7ebf3",
              background: "#f8fafc",
              padding: "0 12px",
              outline: 0,
              fontSize: 13,
              color: "#111827",
            }}
          />
          <button
            type="button"
            data-chat-send=""
            disabled={pending || !input.trim() || !effectiveStoreId}
            onClick={() => void sendMessage(input)}
            style={{
              width: 40,
              height: 40,
              borderRadius: 12,
              border: 0,
              background:
                pending || !input.trim() || !effectiveStoreId
                  ? "#cbd5e1"
                  : "linear-gradient(135deg,#ff6e00,#e91e8c)",
              color: "#fff",
              fontWeight: 800,
              cursor: pending || !input.trim() || !effectiveStoreId ? "not-allowed" : "pointer",
              fontSize: 17,
              display: "grid",
              placeItems: "center",
            }}
          >
            ↑
          </button>
        </div>
      </div>
    </div>
  );
}
