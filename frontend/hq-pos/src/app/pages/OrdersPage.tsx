import { useCallback, useEffect, useMemo, useState } from "react";
import { EmptyCard, ErrorBanner, LoadingCard } from "../components/OutOfScopeNotice";
import { formatApiError, getHqOrders } from "../../lib/api";
import {
  ORDER_STATUS_LABEL,
  formatDateTime,
  formatKRW,
  formatNum,
  shortId,
} from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type { HqOrderView } from "../../types/api";

type OrderStatusFilter = "ALL" | "DRAFT" | "RISK_CHECKED" | "CONFIRMED";

const STATUS_STYLE: Record<string, { color: string; bg: string }> = {
  DRAFT: { color: "#475569", bg: "#f1f5f9" },
  RISK_CHECKED: { color: "#2563eb", bg: "#eff6ff" },
  CONFIRMED: { color: "#16a34a", bg: "#f0fdf4" },
};

const RISK_STYLE: Record<string, { color: string; bg: string }> = {
  HIGH: { color: "#dc2626", bg: "#fef2f2" },
  MEDIUM: { color: "#d97706", bg: "#fffbeb" },
  LOW: { color: "#16a34a", bg: "#f0fdf4" },
};

export function OrdersPage() {
  const { filteredStores, filterLabel } = useStoreFilter();
  const [statusFilter, setStatusFilter] = useState<OrderStatusFilter>("ALL");
  const [orders, setOrders] = useState<HqOrderView[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const loadOrders = useCallback(async (nextStatus: OrderStatusFilter) => {
    setLoading(true);
    setError(null);
    try {
      const res = await getHqOrders({
        status: nextStatus === "ALL" ? undefined : nextStatus,
        limit: 100,
      });
      setOrders(res.orders);
    } catch (err) {
      setOrders([]);
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOrders(statusFilter);
  }, [statusFilter, loadOrders]);

  const allowedStoreIds = useMemo(
    () => new Set(filteredStores.map((s) => s.store_id)),
    [filteredStores],
  );

  const visibleOrders = useMemo(
    () =>
      allowedStoreIds.size > 0
        ? orders.filter((o) => allowedStoreIds.has(o.store_id))
        : orders,
    [orders, allowedStoreIds],
  );

  const summary = useMemo(
    () => ({
      total: visibleOrders.length,
      draft: visibleOrders.filter((o) => o.status === "DRAFT").length,
      riskChecked: visibleOrders.filter((o) => o.status === "RISK_CHECKED").length,
      confirmed: visibleOrders.filter((o) => o.status === "CONFIRMED").length,
    }),
    [visibleOrders],
  );

  return (
    <div data-screen="orders" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Header summary */}
      <div
        style={{
          background: "#fff",
          border: "1px solid #e7ebf3",
          borderRadius: 16,
          boxShadow: "0 8px 24px rgba(15,23,42,0.06)",
          padding: "18px 20px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexWrap: "wrap",
        }}
      >
        <div>
          <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 700 }}>
            전 점포 발주 조회 · {filterLabel}
          </div>
          <div style={{ marginTop: 4, fontSize: 20, color: "#111827", fontWeight: 800 }}>
            최근 발주 {summary.total}건
          </div>
          <div style={{ marginTop: 6, fontSize: 12, color: "#6b7280" }}>
            초안 {summary.draft}건 · 위험점검 {summary.riskChecked}건 · 확정 {summary.confirmed}건
          </div>
          <div style={{ marginTop: 4, fontSize: 11, color: "#64748b" }}>
            본사 콘솔은 읽기 전용입니다. 발주 초안 작성과 확정은{" "}
            <a href="/pos/" style={{ color: "#2563eb", fontWeight: 700, textDecoration: "underline" }}>
              점주 콘솔(/pos/)
            </a>
            에서 진행합니다.
          </div>
        </div>
        <button
          type="button"
          onClick={() => void loadOrders(statusFilter)}
          disabled={loading}
          style={{
            height: 36,
            padding: "0 16px",
            borderRadius: 999,
            border: "1px solid #e7ebf3",
            background: loading ? "#f3f4f6" : "#fff",
            color: loading ? "#9ca3af" : "#374151",
            cursor: loading ? "wait" : "pointer",
            fontWeight: 700,
            fontSize: 12,
          }}
        >
          새로고침
        </button>
      </div>

      {/* Status filters */}
      <div
        style={{
          background: "#fff",
          border: "1px solid #e7ebf3",
          borderRadius: 14,
          padding: "12px 14px",
          display: "flex",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        {(
          [
            { key: "ALL", label: "전체" },
            { key: "DRAFT", label: "초안 (DRAFT)" },
            { key: "RISK_CHECKED", label: "위험점검 (RISK_CHECKED)" },
            { key: "CONFIRMED", label: "확정 (CONFIRMED)" },
          ] as const
        ).map((item) => {
          const selected = statusFilter === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setStatusFilter(item.key)}
              style={{
                height: 34,
                padding: "0 14px",
                borderRadius: 999,
                border: selected ? 0 : "1px solid #e7ebf3",
                background: selected
                  ? "linear-gradient(135deg, #ff6e00, #e91e8c)"
                  : "#fff",
                color: selected ? "#fff" : "#374151",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: 12,
              }}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadOrders(statusFilter)} />}

      {loading ? (
        <LoadingCard label="전 점포 발주 현황을 불러오는 중입니다..." />
      ) : visibleOrders.length === 0 ? (
        <EmptyCard label="표시할 발주 내역이 없습니다." />
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {visibleOrders.map((order) => {
            const st = STATUS_STYLE[order.status] ?? { color: "#475569", bg: "#f1f5f9" };
            const rk = order.risk
              ? RISK_STYLE[order.risk.level] ?? { color: "#475569", bg: "#f1f5f9" }
              : null;
            const isExpanded = expandedId === order.draft_order_id;

            return (
              <div
                key={order.draft_order_id}
                style={{
                  background: "#fff",
                  border: "1px solid #e7ebf3",
                  borderRadius: 16,
                  boxShadow: "0 6px 20px rgba(15,23,42,0.05)",
                  padding: "16px 18px",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 12,
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ flex: 1, minWidth: 220 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
                      <span style={{ fontSize: 14, fontWeight: 800, color: "#111827" }}>
                        {order.store_name}
                      </span>
                      <span style={{ fontSize: 11, color: "#6b7280", fontWeight: 700 }}>
                        #{shortId(order.draft_order_id)} · v{order.version}
                      </span>
                      <span
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          fontSize: 11,
                          fontWeight: 800,
                          background: st.bg,
                          color: st.color,
                        }}
                      >
                        {ORDER_STATUS_LABEL[order.status] ?? order.status}
                      </span>
                      {rk && order.risk ? (
                        <span
                          style={{
                            padding: "2px 8px",
                            borderRadius: 999,
                            fontSize: 11,
                            fontWeight: 800,
                            background: rk.bg,
                            color: rk.color,
                          }}
                        >
                          위험 {order.risk.level}
                        </span>
                      ) : (
                        <span
                          style={{
                            padding: "2px 8px",
                            borderRadius: 999,
                            fontSize: 11,
                            fontWeight: 700,
                            background: "#f8fafc",
                            color: "#94a3b8",
                          }}
                        >
                          위험 미점검
                        </span>
                      )}
                    </div>

                    <div style={{ fontSize: 12, color: "#4b5563" }}>
                      {order.option_label ? `기준: ${order.option_label}` : "직접 입력 발주안"} ·
                      생성 {formatDateTime(order.created_at)}
                      {order.confirmed_at ? ` · 확정 ${formatDateTime(order.confirmed_at)}` : ""}
                    </div>
                  </div>

                  <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
                    <div style={{ textAlign: "right" }}>
                      <div style={{ fontSize: 15, fontWeight: 800, color: "#111827" }}>
                        {formatKRW(order.total_amount)}
                      </div>
                      <div style={{ fontSize: 12, color: "#6b7280" }}>
                        총 {formatNum(order.total_quantity)}개 ({order.items.length}품목)
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() =>
                        setExpandedId(isExpanded ? null : order.draft_order_id)
                      }
                      style={{
                        height: 32,
                        padding: "0 12px",
                        borderRadius: 999,
                        border: "1px solid #e7ebf3",
                        background: "#f8fafc",
                        color: "#334155",
                        fontWeight: 700,
                        fontSize: 12,
                        cursor: "pointer",
                      }}
                    >
                      {isExpanded ? "접기" : "품목 보기"}
                    </button>
                  </div>
                </div>

                {isExpanded && (
                  <div
                    style={{
                      marginTop: 12,
                      paddingTop: 12,
                      borderTop: "1px solid #f1f5f9",
                    }}
                  >
                    {order.risk && (
                      <div style={{ fontSize: 12, color: "#475569", marginBottom: 8 }}>
                        위험 판정 요약: {order.risk.summary}
                      </div>
                    )}
                    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
                      <thead>
                        <tr style={{ background: "#f8fafc", color: "#64748b", textAlign: "left" }}>
                          <th style={{ padding: "6px 8px" }}>품목</th>
                          <th style={{ padding: "6px 8px", textAlign: "right" }}>기준 수량</th>
                          <th style={{ padding: "6px 8px", textAlign: "right" }}>발주 수량</th>
                          <th style={{ padding: "6px 8px", textAlign: "right" }}>단가</th>
                          <th style={{ padding: "6px 8px", textAlign: "right" }}>금액</th>
                        </tr>
                      </thead>
                      <tbody>
                        {order.items.map((it) => (
                          <tr key={it.product_id} style={{ borderTop: "1px solid #f1f5f9" }}>
                            <td style={{ padding: "6px 8px", fontWeight: 700 }}>{it.product_name}</td>
                            <td style={{ padding: "6px 8px", textAlign: "right", color: "#64748b" }}>
                              {formatNum(it.baseline_quantity)}
                            </td>
                            <td style={{ padding: "6px 8px", textAlign: "right", fontWeight: 700 }}>
                              {formatNum(it.quantity)}
                            </td>
                            <td style={{ padding: "6px 8px", textAlign: "right", color: "#64748b" }}>
                              {formatKRW(it.unit_price)}
                            </td>
                            <td style={{ padding: "6px 8px", textAlign: "right", fontWeight: 700 }}>
                              {formatKRW(it.quantity * it.unit_price)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
