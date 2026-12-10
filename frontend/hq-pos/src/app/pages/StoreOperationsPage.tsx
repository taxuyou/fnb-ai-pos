import { useCallback, useEffect, useState } from "react";
import {
  EmptyCard,
  ErrorBanner,
  LoadingCard,
  OutOfScopeNotice,
} from "../components/OutOfScopeNotice";
import {
  formatApiError,
  getStoreAlerts,
  getStoreInventory,
  getStoreOrders,
  getStoreSalesSummary,
} from "../../lib/api";
import {
  ALERT_STATUS_LABEL,
  ORDER_STATUS_LABEL,
  formatDateTime,
  formatKRW,
  formatNum,
  formatSignedPct,
  shortId,
} from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type {
  AlertItem,
  OrderView,
  StoreInventory,
  StoreSalesSummary,
} from "../../types/api";

function statusOfStore(openAlerts: number, changePct: number | null): "정상" | "주의" | "위험" {
  if (openAlerts >= 2) return "위험";
  if (openAlerts >= 1 || (changePct !== null && changePct <= -10)) return "주의";
  return "정상";
}

const STATUS_COLORS = {
  정상: { bg: "#f0fdf4", border: "#bbf7d0", text: "#16a34a", dot: "#22c55e" },
  주의: { bg: "#fffbeb", border: "#fde68a", text: "#d97706", dot: "#f59e0b" },
  위험: { bg: "#fef2f2", border: "#fecaca", text: "#dc2626", dot: "#ef4444" },
};

interface StoreDetailData {
  sales: StoreSalesSummary;
  inventory: StoreInventory;
  alerts: AlertItem[];
  orders: OrderView[];
}

export function StoreOperationsPage() {
  const {
    filteredStores,
    selectedStoreId,
    loading: hqLoading,
    error: hqError,
    refresh: refreshHq,
  } = useStoreFilter();

  const [statusFilter, setStatusFilter] = useState<"all" | "위험" | "주의" | "정상">("all");
  const [activeStoreId, setActiveStoreId] = useState<string>(selectedStoreId);
  const [detail, setDetail] = useState<StoreDetailData | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedStoreId && filteredStores.some((s) => s.store_id === selectedStoreId)) {
      setActiveStoreId(selectedStoreId);
    } else if (filteredStores[0]) {
      setActiveStoreId(filteredStores[0].store_id);
    }
  }, [selectedStoreId, filteredStores]);

  const loadStoreDetail = useCallback(async (storeId: string) => {
    if (!storeId) return;
    setDetailLoading(true);
    setDetailError(null);
    try {
      const [sales, inventory, alertsRes, ordersRes] = await Promise.all([
        getStoreSalesSummary(storeId),
        getStoreInventory(storeId),
        getStoreAlerts(storeId),
        getStoreOrders(storeId),
      ]);
      setDetail({
        sales,
        inventory,
        alerts: alertsRes.alerts,
        orders: ordersRes.orders,
      });
    } catch (err) {
      setDetail(null);
      setDetailError(formatApiError(err));
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeStoreId) {
      void loadStoreDetail(activeStoreId);
    }
  }, [activeStoreId, loadStoreDetail]);

  const enriched = filteredStores.map((s) => ({
    ...s,
    status: statusOfStore(s.open_alerts, s.sales_change_vs_last_week_pct),
  }));

  const visibleStores =
    statusFilter === "all" ? enriched : enriched.filter((s) => s.status === statusFilter);

  const normalCount = enriched.filter((s) => s.status === "정상").length;
  const cautionCount = enriched.filter((s) => s.status === "주의").length;
  const dangerCount = enriched.filter((s) => s.status === "위험").length;

  const activeStore = filteredStores.find((s) => s.store_id === activeStoreId);
  const atRiskItems = detail?.inventory.items.filter((i) => i.at_risk) ?? [];

  return (
    <div data-screen="store-ops" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {hqError && <ErrorBanner message={hqError} onRetry={() => void refreshHq()} />}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
        {[
          { label: "조회 점포", value: `${enriched.length}`, color: "#2563eb", bg: "#eff6ff" },
          { label: "정상 운영", value: `${normalCount}`, color: "#16a34a", bg: "#f0fdf4" },
          { label: "주의 필요", value: `${cautionCount}`, color: "#d97706", bg: "#fffbeb" },
          { label: "위험 상태", value: `${dangerCount}`, color: "#dc2626", bg: "#fef2f2" },
        ].map((card) => (
          <div
            key={card.label}
            style={{
              padding: 16,
              borderRadius: 16,
              background: card.bg,
              border: `1px solid ${card.color}20`,
            }}
          >
            <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600 }}>{card.label}</div>
            <div style={{ fontSize: 28, fontWeight: 800, color: card.color, letterSpacing: "-0.03em" }}>
              {card.value}
            </div>
          </div>
        ))}
      </div>

      {/* Store overview list */}
      <div
        style={{
          background: "#fff",
          border: "1px solid #e7ebf3",
          borderRadius: 20,
          boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
          padding: 20,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: 14,
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <div>
            <h3 style={{ margin: 0, fontSize: 17, fontWeight: 800, color: "#111827" }}>
              점포별 운영 현황
            </h3>
            <p style={{ margin: "3px 0 0", fontSize: 12, color: "#6b7280" }}>
              점포를 클릭하면 아래에 매출·재고·알림·발주 상세가 표시됩니다.
            </p>
          </div>
          <div style={{ display: "flex", gap: 6 }}>
            {(["all", "위험", "주의", "정상"] as const).map((f) => (
              <button
                type="button"
                key={f}
                onClick={() => setStatusFilter(f)}
                style={{
                  height: 28,
                  padding: "0 12px",
                  borderRadius: 999,
                  border: statusFilter === f ? 0 : "1px solid #e7ebf3",
                  background:
                    statusFilter === f
                      ? "linear-gradient(135deg, #ff6e00, #e91e8c)"
                      : "#fff",
                  color: statusFilter === f ? "#fff" : "#374151",
                  fontWeight: 700,
                  cursor: "pointer",
                  fontSize: 11,
                }}
              >
                {f === "all" ? "전체" : f}
              </button>
            ))}
          </div>
        </div>

        <div style={{ overflowX: "auto" }}>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "48px minmax(130px, 1.5fr) minmax(92px, 1fr) 82px 92px 60px 68px 44px 56px",
            gap: 8,
            padding: "8px 12px",
            background: "#f9fafb",
            borderRadius: 10,
            marginBottom: 8,
            fontSize: 11,
            fontWeight: 700,
            color: "#6b7280",
            whiteSpace: "nowrap",
            minWidth: 680,
          }}
        >
          <div>코드</div>
          <div>점포명</div>
          <div>지역</div>
          <div>기준일</div>
          <div style={{ textAlign: "right" }}>매출</div>
          <div style={{ textAlign: "right" }}>전주대비</div>
          <div style={{ textAlign: "right" }}>발주</div>
          <div style={{ textAlign: "right" }}>알림</div>
          <div style={{ textAlign: "center" }}>상태</div>
        </div>

        {hqLoading ? (
          <LoadingCard />
        ) : visibleStores.length === 0 ? (
          <EmptyCard label="조건에 맞는 점포가 없습니다." />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 680 }}>
            {visibleStores.map((store) => {
              const sc = STATUS_COLORS[store.status];
              const isSelected = store.store_id === activeStoreId;
              return (
                <button
                  type="button"
                  key={store.store_id}
                  onClick={() => setActiveStoreId(store.store_id)}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "48px minmax(130px, 1.5fr) minmax(92px, 1fr) 82px 92px 60px 68px 44px 56px",
                    gap: 8,
                    padding: "10px 12px",
                    borderRadius: 12,
                    background: isSelected ? "#fff7ed" : `${sc.bg}45`,
                    border: isSelected ? "1.5px solid #ff6e00" : `1px solid ${sc.border}80`,
                    alignItems: "center",
                    fontSize: 12,
                    cursor: "pointer",
                    textAlign: "left",
                    width: "100%",
                    whiteSpace: "nowrap",
                  }}
                >
                  <div style={{ color: "#6b7280", fontWeight: 700 }}>{store.store_id}</div>
                  <div style={{ fontWeight: 800, color: "#111827" }}>{store.store_name}</div>
                  <div style={{ color: "#6b7280" }}>{store.region}</div>
                  <div style={{ color: "#6b7280" }}>{store.biz_date ?? "—"}</div>
                  <div style={{ fontWeight: 700, color: "#111827", textAlign: "right" }}>
                    {formatKRW(store.sales_amount)}
                  </div>
                  <div
                    style={{
                      fontWeight: 700,
                      textAlign: "right",
                      color:
                        store.sales_change_vs_last_week_pct === null
                          ? "#9ca3af"
                          : store.sales_change_vs_last_week_pct >= 0
                            ? "#16a34a"
                            : "#dc2626",
                    }}
                  >
                    {formatSignedPct(store.sales_change_vs_last_week_pct)}
                  </div>
                  <div style={{ textAlign: "right", color: "#334155", fontWeight: 600 }}>
                    {store.orders_in_progress} / {store.orders_confirmed}
                  </div>
                  <div
                    style={{
                      textAlign: "right",
                      fontWeight: 700,
                      color: store.open_alerts > 0 ? "#dc2626" : "#16a34a",
                    }}
                  >
                    {store.open_alerts}건
                  </div>
                  <div style={{ textAlign: "center" }}>
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: "50%",
                        background: sc.dot,
                        display: "inline-block",
                        marginRight: 4,
                      }}
                    />
                    <span style={{ fontWeight: 700, color: sc.text }}>{store.status}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
        </div>
      </div>

      {/* Selected store detail */}
      {detailError && (
        <ErrorBanner
          message={detailError}
          onRetry={() => activeStoreId && void loadStoreDetail(activeStoreId)}
        />
      )}

      {detailLoading ? (
        <LoadingCard label="선택한 점포의 상세 데이터를 불러오는 중입니다..." />
      ) : (
        detail && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
            {/* Left: Sales & Inventory Risk */}
            <div
              style={{
                background: "#fff",
                border: "1px solid #e7ebf3",
                borderRadius: 20,
                boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
                padding: 20,
                display: "flex",
                flexDirection: "column",
                gap: 14,
              }}
            >
              <div>
                <h3 style={{ margin: 0, fontSize: 16, fontWeight: 800, color: "#111827" }}>
                  {activeStore?.store_name ?? activeStoreId} · 매출 및 재고 현황
                </h3>
                <p style={{ margin: "4px 0 0", fontSize: 12, color: "#6b7280" }}>
                  최근 영업일 {detail.sales.biz_date} · 리드타임 {detail.inventory.lead_time_hours}시간 기준
                </p>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <div style={{ padding: 12, borderRadius: 12, background: "#f8fafc", border: "1px solid #e2e8f0" }}>
                  <div style={{ fontSize: 11, color: "#64748b", fontWeight: 700 }}>최근 영업일 매출</div>
                  <div style={{ fontSize: 18, fontWeight: 800, color: "#111827", marginTop: 4 }}>
                    {formatKRW(detail.sales.sales_amount)}
                  </div>
                  <div
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      marginTop: 2,
                      color:
                        (detail.sales.sales_change_vs_last_week_pct ?? 0) >= 0
                          ? "#16a34a"
                          : "#dc2626",
                    }}
                  >
                    전주 대비 {formatSignedPct(detail.sales.sales_change_vs_last_week_pct)}
                  </div>
                </div>
                <div style={{ padding: 12, borderRadius: 12, background: "#f8fafc", border: "1px solid #e2e8f0" }}>
                  <div style={{ fontSize: 11, color: "#64748b", fontWeight: 700 }}>고객 주문 건수</div>
                  <div style={{ fontSize: 18, fontWeight: 800, color: "#111827", marginTop: 4 }}>
                    {formatNum(detail.sales.order_count)}건
                  </div>
                  <div
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      marginTop: 2,
                      color:
                        (detail.sales.order_count_change_vs_last_week_pct ?? 0) >= 0
                          ? "#16a34a"
                          : "#dc2626",
                    }}
                  >
                    전주 대비 {formatSignedPct(detail.sales.order_count_change_vs_last_week_pct)}
                  </div>
                </div>
              </div>

              <div>
                <div style={{ fontSize: 13, fontWeight: 800, color: "#111827", marginBottom: 8 }}>
                  소진 위험 품목 ({atRiskItems.length} / {detail.inventory.items.length}개)
                </div>
                {atRiskItems.length === 0 ? (
                  <div style={{ fontSize: 12, color: "#16a34a", padding: "10px 12px", borderRadius: 10, background: "#f0fdf4" }}>
                    소진 위험 품목이 없습니다.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {atRiskItems.map((item) => (
                      <div
                        key={item.product_id}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          padding: "8px 12px",
                          borderRadius: 10,
                          background: "#fef2f2",
                          border: "1px solid #fecaca",
                          fontSize: 12,
                        }}
                      >
                        <div>
                          <strong style={{ color: "#111827" }}>{item.product_name}</strong>
                          <span style={{ color: "#6b7280", marginLeft: 6 }}>({item.category})</span>
                        </div>
                        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                          <span style={{ color: "#dc2626", fontWeight: 800 }}>
                            재고 {formatNum(item.on_hand_qty)}개
                          </span>
                          <span style={{ color: "#64748b" }}>
                            커버 {item.hours_of_cover !== null ? `${item.hours_of_cover}시간` : "—"}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Right: Alerts & Recent Orders */}
            <div
              style={{
                background: "#fff",
                border: "1px solid #e7ebf3",
                borderRadius: 20,
                boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
                padding: 20,
                display: "flex",
                flexDirection: "column",
                gap: 14,
              }}
            >
              <div>
                <h3 style={{ margin: 0, fontSize: 16, fontWeight: 800, color: "#111827" }}>
                  {activeStore?.store_name ?? activeStoreId} · 알림 및 최근 발주
                </h3>
                <p style={{ margin: "4px 0 0", fontSize: 12, color: "#6b7280" }}>
                  알림 {detail.alerts.length}건 · 최근 발주 {detail.orders.length}건
                </p>
              </div>

              <div>
                <div style={{ fontSize: 13, fontWeight: 800, color: "#111827", marginBottom: 8 }}>
                  점포 알림
                </div>
                {detail.alerts.length === 0 ? (
                  <div style={{ fontSize: 12, color: "#6b7280", padding: "10px 12px", borderRadius: 10, background: "#f8fafc" }}>
                    등록된 알림이 없습니다.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 170, overflowY: "auto" }}>
                    {detail.alerts.slice(0, 6).map((al) => (
                      <div
                        key={al.id}
                        style={{
                          padding: "8px 10px",
                          borderRadius: 10,
                          border: `1px solid ${al.status === "OPEN" ? "#fecaca" : "#e2e8f0"}`,
                          background: al.status === "OPEN" ? "#fef2f2" : "#f8fafc",
                          fontSize: 12,
                        }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                          <strong style={{ color: "#111827" }}>{al.title}</strong>
                          <span
                            style={{
                              fontSize: 11,
                              fontWeight: 700,
                              color: al.status === "OPEN" ? "#dc2626" : "#64748b",
                            }}
                          >
                            {ALERT_STATUS_LABEL[al.status] ?? al.status}
                          </span>
                        </div>
                        <div style={{ fontSize: 11, color: "#4b5563", marginTop: 2 }}>{al.message}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <div style={{ fontSize: 13, fontWeight: 800, color: "#111827", marginBottom: 8 }}>
                  최근 발주 내역
                </div>
                {detail.orders.length === 0 ? (
                  <div style={{ fontSize: 12, color: "#6b7280", padding: "10px 12px", borderRadius: 10, background: "#f8fafc" }}>
                    최근 발주 내역이 없습니다.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 170, overflowY: "auto" }}>
                    {detail.orders.slice(0, 6).map((order) => (
                      <div
                        key={order.draft_order_id}
                        style={{
                          padding: "8px 10px",
                          borderRadius: 10,
                          border: "1px solid #e2e8f0",
                          background: "#f8fafc",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 8,
                          fontSize: 12,
                        }}
                      >
                        <div>
                          <strong style={{ color: "#111827" }}>
                            #{shortId(order.draft_order_id)}
                          </strong>{" "}
                          <span style={{ color: "#6b7280" }}>
                            ({ORDER_STATUS_LABEL[order.status] ?? order.status})
                          </span>
                          <div style={{ fontSize: 11, color: "#64748b" }}>
                            {formatDateTime(order.created_at)}
                          </div>
                        </div>
                        <div style={{ textAlign: "right" }}>
                          <div style={{ fontWeight: 700, color: "#111827" }}>
                            {formatNum(order.total_quantity)}개 · {formatKRW(order.total_amount)}
                          </div>
                          <div style={{ fontSize: 11, color: "#64748b" }}>
                            위험: {order.risk?.level ?? "미점검"}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )
      )}

      <OutOfScopeNotice
        title="시간대별 혼잡도 추정"
        reason="시간대별 매출 및 좌석 점유 데이터가 없어 혼잡도 추정 위젯은 연결하지 않았습니다."
      />
    </div>
  );
}
