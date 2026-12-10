import { useCallback, useEffect, useMemo, useState } from "react";
import { HeroPanel } from "../components/HeroPanel";
import { EmptyCard, ErrorBanner, LoadingCard } from "../components/OutOfScopeNotice";
import { formatApiError, getHqStoreRanking } from "../../lib/api";
import {
  formatDateTime,
  formatKRW,
  formatNum,
  formatSignedPct,
} from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type { HqRankingRow } from "../../types/api";

function storeStatusLabel(openAlerts: number, changePct: number | null): "정상" | "주의" | "위험" {
  if (openAlerts >= 2) return "위험";
  if (openAlerts >= 1 || (changePct !== null && changePct <= -10)) return "주의";
  return "정상";
}

export function DashboardPage() {
  const {
    filter,
    stores,
    filteredStores,
    summary,
    latestBizDate,
    filterLabel,
    loading: hqLoading,
    error: hqError,
    refresh: refreshHq,
  } = useStoreFilter();

  const [rankingRows, setRankingRows] = useState<HqRankingRow[]>([]);
  const [rankingLoading, setRankingLoading] = useState(true);
  const [rankingError, setRankingError] = useState<string | null>(null);

  const loadRanking = useCallback(async () => {
    setRankingLoading(true);
    setRankingError(null);
    try {
      const res = await getHqStoreRanking({ metric: "sales_amount", order: "top", limit: 20 });
      setRankingRows(res.data.rows);
    } catch (err) {
      setRankingError(formatApiError(err));
    } finally {
      setRankingLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRanking();
  }, [loadRanking]);

  const filteredIds = useMemo(
    () => new Set(filteredStores.map((s) => s.store_id)),
    [filteredStores],
  );

  const visibleRanking = useMemo(
    () => rankingRows.filter((row) => filteredIds.has(row.store_id)),
    [rankingRows, filteredIds],
  );

  const isAll = filter === "all";
  const totalSales = isAll && summary
    ? summary.sales_amount
    : filteredStores.reduce((acc, s) => acc + s.sales_amount, 0);
  const totalOrders = isAll && summary
    ? summary.customer_order_count
    : filteredStores.reduce((acc, s) => acc + s.order_count, 0);
  const ordersInProgress = isAll && summary
    ? summary.orders_in_progress
    : filteredStores.reduce((acc, s) => acc + s.orders_in_progress, 0);
  const ordersConfirmed = isAll && summary
    ? summary.orders_confirmed
    : filteredStores.reduce((acc, s) => acc + s.orders_confirmed, 0);
  const openAlerts = isAll && summary
    ? summary.open_alerts
    : filteredStores.reduce((acc, s) => acc + s.open_alerts, 0);
  const storesWithAlerts = isAll && summary
    ? summary.stores_with_alerts
    : filteredStores.filter((s) => s.open_alerts > 0).length;

  const normalStores = filteredStores.filter(
    (s) => storeStatusLabel(s.open_alerts, s.sales_change_vs_last_week_pct) === "정상",
  );
  const cautionStores = filteredStores.filter(
    (s) => storeStatusLabel(s.open_alerts, s.sales_change_vs_last_week_pct) === "주의",
  );
  const dangerStores = filteredStores.filter(
    (s) => storeStatusLabel(s.open_alerts, s.sales_change_vs_last_week_pct) === "위험",
  );

  const maxRankingSales = Math.max(...visibleRanking.map((r) => r.sales_amount), 1);

  const regionSummary = useMemo(() => {
    const map = new Map<string, { count: number; totalSales: number }>();
    for (const s of filteredStores) {
      const prev = map.get(s.region) ?? { count: 0, totalSales: 0 };
      prev.count += 1;
      prev.totalSales += s.sales_amount;
      map.set(s.region, prev);
    }
    return Array.from(map.entries()).sort((a, b) => b[1].totalSales - a[1].totalSales);
  }, [filteredStores]);

  const maxRegionSales = Math.max(...regionSummary.map(([, d]) => d.totalSales), 1);

  const salesBars = (visibleRanking.length > 0 ? visibleRanking : filteredStores).map((s) =>
    Math.round((s.sales_amount / Math.max(maxRankingSales, 1)) * 100),
  );
  const orderBars = filteredStores.map((s) => {
    const total = s.orders_in_progress + s.orders_confirmed;
    const maxO = Math.max(
      ...filteredStores.map((x) => x.orders_in_progress + x.orders_confirmed),
      1,
    );
    return Math.round((total / maxO) * 100);
  });
  const alertBars = filteredStores.map((s) => {
    const maxA = Math.max(...filteredStores.map((x) => x.open_alerts), 1);
    return Math.round((s.open_alerts / maxA) * 100);
  });

  const kpiCards = [
    {
      label: isAll ? "전 점포 매출 합계" : "선택 점포 매출 합계",
      value: hqLoading ? "..." : formatKRW(totalSales),
      valueFontSize: 18,
      changeDir: "neutral" as const,
      change: `주문 ${formatNum(totalOrders)}건`,
      meta: latestBizDate ? `기준일 ${latestBizDate}` : "",
    },
    {
      label: "운영 점포",
      value: hqLoading ? "..." : `${filteredStores.length} / ${summary?.store_count ?? stores.length}개`,
      valueFontSize: 18,
      changeDir: "neutral" as const,
      change: filterLabel,
      meta: summary?.top_store ? `최상위 ${summary.top_store}` : "",
    },
    {
      label: "발주 진행 / 확정",
      value: hqLoading ? "..." : `${ordersInProgress} / ${ordersConfirmed}건`,
      valueFontSize: 18,
      changeDir: ordersInProgress > 0 ? ("up" as const) : ("neutral" as const),
      change: `진행 중 ${ordersInProgress}건`,
      meta: `확정 ${ordersConfirmed}건`,
    },
    {
      label: "미확인 알림",
      value: hqLoading ? "..." : `${openAlerts}건`,
      valueFontSize: 20,
      changeDir: openAlerts > 0 ? ("down" as const) : ("up" as const),
      change: openAlerts > 0 ? `${storesWithAlerts}개 점포 발생` : "이상 없음",
      meta: "소진 위험 기준",
    },
  ];

  const tiles = [
    {
      name: "매출",
      role: "전 점포 매출 비교",
      color: "#ff6e00",
      metricText: `${filteredStores.length}개 점포`,
      action: summary?.top_store ? `최상위 점포: ${summary.top_store}` : "점포별 매출 순위 확인",
      bars: salesBars.length > 0 ? salesBars : [20],
      to: "/sales",
    },
    {
      name: "발주",
      role: "발주 진행·확정 현황",
      color: "#2563eb",
      metricText: `진행 ${ordersInProgress}건`,
      action: `확정 ${ordersConfirmed}건 · 점주 콘솔에서 승인`,
      bars: orderBars.length > 0 ? orderBars : [20],
      to: "/orders",
    },
    {
      name: "알림",
      role: "재고·소진 알림 모니터링",
      color: "#dc2626",
      metricText: `미확인 ${openAlerts}건`,
      action:
        storesWithAlerts > 0
          ? `${storesWithAlerts}개 점포에서 알림 발생`
          : "현재 미확인 알림이 없습니다.",
      bars: alertBars.length > 0 ? alertBars : [20],
      to: "/alerts",
    },
  ];

  const briefingText = hqLoading
    ? "본사 데이터를 불러오는 중입니다..."
    : `기준일 ${latestBizDate ?? "—"} · ${filterLabel} 매출 ${formatKRW(totalSales)} · 발주 진행 ${ordersInProgress}건 · 미확인 알림 ${openAlerts}건`;

  const statusTone =
    dangerStores.length > 0 ? "danger" : cautionStores.length > 0 || openAlerts > 0 ? "warning" : "normal";

  const statusLabel =
    statusTone === "danger"
      ? `주의 필요 · 위험 점포 ${dangerStores.length}곳`
      : statusTone === "warning"
        ? `모니터링 · 미확인 알림 ${openAlerts}건`
        : "전 점포 정상 운영 중";

  return (
    <div
      data-screen="dashboard"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 14,
        maxWidth: "100%",
        margin: "0 auto",
        padding: "0 2px",
      }}
    >
      {hqError && <ErrorBanner message={hqError} onRetry={() => void refreshHq()} />}
      {rankingError && <ErrorBanner message={rankingError} onRetry={() => void loadRanking()} />}

      <HeroPanel
        statusLabel={statusLabel}
        statusTone={statusTone}
        briefingText={briefingText}
        subNote="본사 콘솔은 전 점포 매출·재고·발주·알림을 통합 조회합니다. 발주 초안 작성과 알림 확인 처리는 점주 콘솔(/pos/)에서 진행합니다."
        kpiCards={kpiCards}
        tiles={tiles}
      />

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        {/* 점포별 매출 순위 */}
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 16, fontWeight: 800, color: "#111827" }}>
              점포별 매출 순위
            </h3>
            <span style={{ fontSize: 11, color: "#6b7280" }}>최근 영업일 · 전주 같은 요일 대비</span>
          </div>

          {hqLoading || rankingLoading ? (
            <LoadingCard />
          ) : visibleRanking.length === 0 ? (
            <EmptyCard label="표시할 점포 매출 데이터가 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {visibleRanking.map((s) => (
                <div
                  key={s.store_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    padding: "8px 10px",
                    borderRadius: 10,
                    background: s.rank % 2 === 1 ? "#fafafa" : "#fff",
                    border: "1px solid #f1f5f9",
                  }}
                >
                  <span style={{ fontSize: 12, fontWeight: 800, color: "#9ca3af", width: 20, textAlign: "right" }}>
                    {s.rank}
                  </span>
                  <div style={{ width: 122, flexShrink: 0 }}>
                    <div style={{ fontSize: 12, fontWeight: 700, color: "#111827", whiteSpace: "nowrap" }}>
                      {s.store_name}
                    </div>
                    <div style={{ fontSize: 11, color: "#6b7280", whiteSpace: "nowrap" }}>
                      {s.region} · {formatNum(s.order_count)}건
                    </div>
                  </div>
                  <div style={{ flex: 1, minWidth: 32, height: 8, borderRadius: 999, background: "#eef2f7", overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        borderRadius: 999,
                        background:
                          s.rank <= 2
                            ? "linear-gradient(90deg, #ff6e00, #e91e8c)"
                            : "#2563eb",
                        width: `${Math.min(100, (s.sales_amount / maxRankingSales) * 100)}%`,
                      }}
                    />
                  </div>
                  <span style={{ fontSize: 12, fontWeight: 700, color: "#111827", whiteSpace: "nowrap", textAlign: "right" }}>
                    {formatKRW(s.sales_amount)}
                  </span>
                  <span
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      width: 46,
                      flexShrink: 0,
                      whiteSpace: "nowrap",
                      textAlign: "right",
                      color:
                        s.sales_change_vs_last_week_pct === null
                          ? "#9ca3af"
                          : s.sales_change_vs_last_week_pct >= 0
                            ? "#16a34a"
                            : "#dc2626",
                    }}
                  >
                    {formatSignedPct(s.sales_change_vs_last_week_pct)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 점포 운영 상태 */}
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <div style={{ display: "flex", flexDirection: "column", gap: 4, marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 16, fontWeight: 800, color: "#111827" }}>
              점포 운영 상태
            </h3>
            <span style={{ fontSize: 11, color: "#6b7280" }}>미확인 알림 2건 이상 위험 · 1건 또는 전주 대비 -10% 이하 주의</span>
          </div>

          {hqLoading ? (
            <LoadingCard />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", gap: 10, marginBottom: 4 }}>
                <div style={{ padding: "8px 12px", borderRadius: 12, background: "#f0fdf4", border: "1px solid #bbf7d0", flex: 1, textAlign: "center" }}>
                  <div style={{ fontSize: 20, fontWeight: 800, color: "#16a34a" }}>{normalStores.length}</div>
                  <div style={{ fontSize: 11, color: "#6b7280" }}>정상</div>
                </div>
                <div style={{ padding: "8px 12px", borderRadius: 12, background: "#fffbeb", border: "1px solid #fde68a", flex: 1, textAlign: "center" }}>
                  <div style={{ fontSize: 20, fontWeight: 800, color: "#d97706" }}>{cautionStores.length}</div>
                  <div style={{ fontSize: 11, color: "#6b7280" }}>주의</div>
                </div>
                <div style={{ padding: "8px 12px", borderRadius: 12, background: "#fef2f2", border: "1px solid #fecaca", flex: 1, textAlign: "center" }}>
                  <div style={{ fontSize: 20, fontWeight: 800, color: "#dc2626" }}>{dangerStores.length}</div>
                  <div style={{ fontSize: 11, color: "#6b7280" }}>위험</div>
                </div>
              </div>

              {filteredStores.map((s) => {
                const st = storeStatusLabel(s.open_alerts, s.sales_change_vs_last_week_pct);
                const bg = st === "위험" ? "#fef2f2" : st === "주의" ? "#fffbeb" : "#f8fafc";
                const border = st === "위험" ? "#fecaca" : st === "주의" ? "#fde68a" : "#e2e8f0";
                const color = st === "위험" ? "#dc2626" : st === "주의" ? "#d97706" : "#16a34a";
                return (
                  <div
                    key={s.store_id}
                    style={{
                      padding: "8px 12px",
                      borderRadius: 10,
                      background: bg,
                      border: `1px solid ${border}`,
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 12, fontWeight: 700, color: "#111827", whiteSpace: "nowrap" }}>
                        {s.store_name}
                      </div>
                      <div style={{ fontSize: 11, color: "#6b7280", whiteSpace: "nowrap" }}>
                        {s.region}
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 11, flexShrink: 0, whiteSpace: "nowrap" }}>
                      <span style={{ color: "#475569" }}>알림 {s.open_alerts}건</span>
                      <span style={{ color: "#475569" }}>발주 {s.orders_in_progress}건</span>
                      <span style={{ fontWeight: 800, color }}>{st}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        {/* 지역별 매출 분포 */}
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 12px", fontSize: 16, fontWeight: 800, color: "#111827" }}>
            지역별 매출 분포
          </h3>
          {regionSummary.length === 0 ? (
            <EmptyCard label="표시할 지역 매출 데이터가 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {regionSummary.map(([region, data]) => (
                <div key={region} style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span style={{ fontSize: 12, fontWeight: 700, color: "#374151", width: 72 }}>
                    {region}
                  </span>
                  <div style={{ flex: 1, height: 10, borderRadius: 999, background: "#eef2f7", overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        borderRadius: 999,
                        background: "linear-gradient(90deg, #2563eb, #7c3aed)",
                        width: `${Math.min(100, (data.totalSales / maxRegionSales) * 100)}%`,
                      }}
                    />
                  </div>
                  <span style={{ fontSize: 12, fontWeight: 700, color: "#111827", width: 92, textAlign: "right" }}>
                    {formatKRW(data.totalSales)}
                  </span>
                  <span style={{ fontSize: 11, color: "#6b7280", width: 38, textAlign: "right" }}>
                    {data.count}곳
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 점포별 발주 진행 현황 */}
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 12px", fontSize: 16, fontWeight: 800, color: "#111827" }}>
            점포별 발주 진행·확정 현황
          </h3>
          {filteredStores.length === 0 ? (
            <EmptyCard label="표시할 점포 발주 현황이 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {filteredStores.map((s) => (
                <div
                  key={s.store_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 10,
                    padding: "8px 10px",
                    borderRadius: 10,
                    background: "#f8fafc",
                    border: "1px solid #e2e8f0",
                    fontSize: 12,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, color: "#111827" }}>{s.store_name}</div>
                    <div style={{ fontSize: 11, color: "#6b7280" }}>
                      최근 확정: {formatDateTime(s.last_confirmed_at)}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <span
                      style={{
                        padding: "2px 8px",
                        borderRadius: 999,
                        background: "#eff6ff",
                        color: "#2563eb",
                        fontWeight: 700,
                        fontSize: 11,
                      }}
                    >
                      진행 {s.orders_in_progress}건
                    </span>
                    <span
                      style={{
                        padding: "2px 8px",
                        borderRadius: 999,
                        background: "#f0fdf4",
                        color: "#16a34a",
                        fontWeight: 700,
                        fontSize: 11,
                      }}
                    >
                      확정 {s.orders_confirmed}건
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
