import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  EmptyCard,
  ErrorBanner,
  LoadingCard,
  OutOfScopeNotice,
} from "../components/OutOfScopeNotice";
import {
  formatApiError,
  getHqStoreRanking,
  getStoreSalesOverview,
} from "../../lib/api";
import {
  formatKRW,
  formatNum,
  formatSignedPct,
  shortDate,
} from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type { HqRankingRow, StoreSalesOverview } from "../../types/api";

const COLORS = ["#ff6e00", "#e91e8c", "#2563eb", "#7c3aed", "#16a34a", "#d97706"];

export function SalesAnalysisPage() {
  const { filteredStores, filterLabel, loading: hqLoading, error: hqError, refresh: refreshHq } =
    useStoreFilter();

  const [days, setDays] = useState<7 | 14 | 28>(14);
  const [ranking, setRanking] = useState<HqRankingRow[]>([]);
  const [overviews, setOverviews] = useState<StoreSalesOverview[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const storeIdsKey = useMemo(
    () => filteredStores.map((s) => s.store_id).join(","),
    [filteredStores],
  );

  const loadData = useCallback(async () => {
    if (filteredStores.length === 0) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [rankingRes, overviewList] = await Promise.all([
        getHqStoreRanking({ metric: "sales_amount", order: "top", limit: 20 }),
        Promise.all(filteredStores.map((s) => getStoreSalesOverview(s.store_id, days))),
      ]);
      const idSet = new Set(filteredStores.map((s) => s.store_id));
      setRanking(rankingRes.data.rows.filter((r) => idSet.has(r.store_id)));
      setOverviews(overviewList);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [filteredStores, days]);

  useEffect(() => {
    if (!hqLoading) {
      void loadData();
    }
  }, [hqLoading, storeIdsKey, days, loadData]);

  // Aggregate daily sales across selected stores
  const dailySeries = useMemo(() => {
    const byDate = new Map<string, { date: string; sales_amount: number; order_count: number }>();
    for (const ov of overviews) {
      for (const pt of ov.series) {
        const curr = byDate.get(pt.date) ?? { date: pt.date, sales_amount: 0, order_count: 0 };
        curr.sales_amount += pt.sales_amount;
        curr.order_count += pt.order_count;
        byDate.set(pt.date, curr);
      }
    }
    return Array.from(byDate.values())
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((d) => ({
        ...d,
        label: shortDate(d.date),
      }));
  }, [overviews]);

  // Aggregate channels across selected stores
  const channelSummary = useMemo(() => {
    const byChannel = new Map<
      string,
      { channel: string; label: string; sales_amount: number; order_count: number }
    >();
    for (const ov of overviews) {
      for (const ch of ov.channels) {
        const curr = byChannel.get(ch.channel) ?? {
          channel: ch.channel,
          label: ch.label,
          sales_amount: 0,
          order_count: 0,
        };
        curr.sales_amount += ch.sales_amount;
        curr.order_count += ch.order_count;
        byChannel.set(ch.channel, curr);
      }
    }
    const list = Array.from(byChannel.values());
    const totalSales = list.reduce((acc, c) => acc + c.sales_amount, 0) || 1;
    const totalOrders = list.reduce((acc, c) => acc + c.order_count, 0) || 1;
    return list
      .map((c) => ({
        ...c,
        salesSharePct: (c.sales_amount / totalSales) * 100,
        orderSharePct: (c.order_count / totalOrders) * 100,
      }))
      .sort((a, b) => b.sales_amount - a.sales_amount);
  }, [overviews]);

  // Aggregate top products across selected stores
  const topProducts = useMemo(() => {
    const byName = new Map<string, { name: string; quantity: number; sales_amount: number }>();
    for (const ov of overviews) {
      for (const p of ov.top_products) {
        const curr = byName.get(p.name) ?? { name: p.name, quantity: 0, sales_amount: 0 };
        curr.quantity += p.quantity;
        curr.sales_amount += p.sales_amount;
        byName.set(p.name, curr);
      }
    }
    return Array.from(byName.values())
      .sort((a, b) => b.sales_amount - a.sales_amount)
      .slice(0, 8);
  }, [overviews]);

  const periodTotalSales = overviews.reduce((acc, ov) => acc + ov.sales_amount, 0);
  const periodTotalOrders = overviews.reduce((acc, ov) => acc + ov.order_count, 0);
  const avgSalesPerStore =
    ranking.length > 0
      ? ranking.reduce((acc, r) => acc + r.sales_amount, 0) / ranking.length
      : 0;
  const topStore = ranking[0];
  const bottomStore = ranking[ranking.length - 1];
  const maxStoreSales = Math.max(...ranking.map((r) => r.sales_amount), 1);
  const maxProductSales = Math.max(...topProducts.map((p) => p.sales_amount), 1);

  const dateRangeText =
    overviews[0] ? `${overviews[0].start_date} ~ ${overviews[0].end_date}` : "";

  return (
    <div data-screen="sales" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {hqError && <ErrorBanner message={hqError} onRetry={() => void refreshHq()} />}
      {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <div style={{ display: "flex", gap: 8 }}>
          {([7, 14, 28] as const).map((d) => (
            <button
              type="button"
              key={d}
              onClick={() => setDays(d)}
              style={{
                height: 36,
                padding: "0 18px",
                borderRadius: 999,
                border: days === d ? 0 : "1px solid #e7ebf3",
                background:
                  days === d ? "linear-gradient(135deg, #ff6e00, #e91e8c)" : "#fff",
                color: days === d ? "#fff" : "#374151",
                fontWeight: 700,
                cursor: "pointer",
                fontSize: 13,
              }}
            >
              최근 {d}일
            </button>
          ))}
        </div>
        {dateRangeText && (
          <span style={{ fontSize: 12, color: "#6b7280", fontWeight: 600 }}>
            조회 구간: {dateRangeText}
          </span>
        )}
      </div>

      {/* Top KPI Cards */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, 1fr)",
          gap: 12,
          background: "#fff",
          border: "1px solid #e7ebf3",
          borderRadius: 20,
          boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
          padding: 18,
        }}
      >
        <div style={{ padding: 14, borderRadius: 14, border: "1px solid #e7ebf3", background: "#fafafa" }}>
          <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600, marginBottom: 6 }}>
            최근 {days}일 누적 매출
          </div>
          <div style={{ fontSize: 19, fontWeight: 800, color: "#111827" }}>
            {loading ? "..." : formatKRW(periodTotalSales)}
          </div>
          <span style={{ fontSize: 11, color: "#6b7280" }}>
            누적 주문 {formatNum(periodTotalOrders)}건
          </span>
        </div>

        <div style={{ padding: 14, borderRadius: 14, border: "1px solid #e7ebf3", background: "#fafafa" }}>
          <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600, marginBottom: 6 }}>
            최근 영업일 점포 평균
          </div>
          <div style={{ fontSize: 19, fontWeight: 800, color: "#111827" }}>
            {loading ? "..." : formatKRW(avgSalesPerStore)}
          </div>
          <span style={{ fontSize: 11, color: "#6b7280" }}>{filterLabel} 기준</span>
        </div>

        <div style={{ padding: 14, borderRadius: 14, border: "1px solid #e7ebf3", background: "#fafafa" }}>
          <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600, marginBottom: 6 }}>
            최고 매출 점포
          </div>
          <div style={{ fontSize: 16, fontWeight: 800, color: "#111827" }}>
            {topStore ? topStore.store_name : "—"}
          </div>
          <span style={{ fontSize: 12, fontWeight: 700, color: "#ff6e00" }}>
            {topStore ? formatKRW(topStore.sales_amount) : "—"}
          </span>
        </div>

        <div style={{ padding: 14, borderRadius: 14, border: "1px solid #e7ebf3", background: "#fafafa" }}>
          <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600, marginBottom: 6 }}>
            최저 매출 점포
          </div>
          <div style={{ fontSize: 16, fontWeight: 800, color: "#111827" }}>
            {bottomStore ? bottomStore.store_name : "—"}
          </div>
          <span style={{ fontSize: 12, fontWeight: 700, color: "#dc2626" }}>
            {bottomStore ? formatKRW(bottomStore.sales_amount) : "—"}
          </span>
        </div>
      </div>

      {/* Daily Trend + Top Products */}
      <div style={{ display: "grid", gridTemplateColumns: "1.3fr 0.7fr", gap: 18 }}>
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
            최근 {days}일 일별 매출 추이
          </h3>
          <p style={{ margin: "0 0 12px", fontSize: 12, color: "#6b7280" }}>
            {filterLabel} 합산 일별 매출 (단위: 원)
          </p>

          {loading ? (
            <LoadingCard />
          ) : dailySeries.length === 0 ? (
            <EmptyCard label="표시할 일별 매출 데이터가 없습니다." />
          ) : (
            <ResponsiveContainer width="100%" height={270}>
              <BarChart data={dailySeries} margin={{ top: 4, right: 12, left: 6, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#eef2f7" vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#6b7280" }} tickLine={false} axisLine={false} />
                <YAxis
                  tick={{ fontSize: 11, fill: "#6b7280" }}
                  tickLine={false}
                  axisLine={false}
                  tickFormatter={(v: number) => `${Math.round(v / 10000)}만`}
                />
                <Tooltip
                  formatter={(value) => [formatKRW(Number(value ?? 0)), "매출"]}
                  labelFormatter={(label) => `날짜 ${String(label ?? "")}`}
                  contentStyle={{ borderRadius: 12, border: "1px solid #e7ebf3", fontSize: 12 }}
                />
                <Bar dataKey="sales_amount" name="매출" fill="#ff6e00" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
            상위 판매 상품
          </h3>
          <p style={{ margin: "0 0 14px", fontSize: 12, color: "#6b7280" }}>
            최근 {days}일 누적 매출 상위
          </p>
          {loading ? (
            <LoadingCard />
          ) : topProducts.length === 0 ? (
            <EmptyCard label="상품 판매 데이터가 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {topProducts.map((prod, i) => (
                <div key={prod.name}>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4, fontSize: 12 }}>
                    <span style={{ fontWeight: 700, color: "#111827" }}>{prod.name}</span>
                    <span style={{ color: "#4b5563" }}>
                      {formatKRW(prod.sales_amount)} ({formatNum(prod.quantity)}개)
                    </span>
                  </div>
                  <div style={{ height: 9, borderRadius: 999, background: "#eef2f7", overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        borderRadius: 999,
                        background: COLORS[i % COLORS.length],
                        width: `${Math.min(100, (prod.sales_amount / maxProductSales) * 100)}%`,
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Store Comparison */}
      <div
        style={{
          background: "#fff",
          border: "1px solid #e7ebf3",
          borderRadius: 20,
          boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
          padding: 20,
        }}
      >
        <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
          점포별 매출 비교
        </h3>
        <p style={{ margin: "0 0 12px", fontSize: 12, color: "#6b7280" }}>
          최근 영업일 매출 기준 순위 및 전주 같은 요일 대비 증감률
        </p>

        {loading ? (
          <LoadingCard />
        ) : ranking.length === 0 ? (
          <EmptyCard label="비교할 점포 매출 데이터가 없습니다." />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {ranking.map((s) => (
              <div
                key={s.store_id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  padding: "8px 10px",
                  borderRadius: 10,
                  background: s.rank % 2 === 1 ? "#fafafa" : "#fff",
                }}
              >
                <span style={{ fontSize: 12, fontWeight: 800, color: "#9ca3af", width: 20, textAlign: "right" }}>
                  {s.rank}
                </span>
                <div style={{ width: 120 }}>
                  <div style={{ fontSize: 13, fontWeight: 700, color: "#111827" }}>{s.store_name}</div>
                  <div style={{ fontSize: 11, color: "#6b7280" }}>
                    {s.region} · {formatNum(s.order_count)}건
                  </div>
                </div>
                <div style={{ flex: 1, height: 10, borderRadius: 999, background: "#eef2f7", overflow: "hidden" }}>
                  <div
                    style={{
                      height: "100%",
                      borderRadius: 999,
                      background:
                        s.rank <= 2
                          ? "linear-gradient(90deg, #ff6e00, #e91e8c)"
                          : "#2563eb",
                      width: `${Math.min(100, (s.sales_amount / maxStoreSales) * 100)}%`,
                    }}
                  />
                </div>
                <span style={{ fontSize: 12, fontWeight: 700, color: "#111827", width: 100, textAlign: "right" }}>
                  {formatKRW(s.sales_amount)}
                </span>
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    width: 60,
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

      {/* Bottom 2-column: Channel Mix (Real) + Payment Methods (Out of Scope) */}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 18 }}>
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
            채널별 매출 비중
          </h3>
          <p style={{ margin: "0 0 14px", fontSize: 12, color: "#6b7280" }}>
            최근 {days}일 매장·포장·배달 집계
          </p>
          {loading ? (
            <LoadingCard />
          ) : channelSummary.length === 0 ? (
            <EmptyCard label="채널 매출 데이터가 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {channelSummary.map((ch, idx) => (
                <div key={ch.channel}>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5, fontSize: 13 }}>
                    <span style={{ fontWeight: 700, color: "#374151" }}>{ch.label}</span>
                    <span style={{ color: "#4b5563", fontSize: 12 }}>
                      {formatKRW(ch.sales_amount)} · {ch.salesSharePct.toFixed(1)}% ({formatNum(ch.order_count)}건)
                    </span>
                  </div>
                  <div style={{ height: 14, borderRadius: 999, background: "#eef2f7", overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        borderRadius: 999,
                        background: COLORS[idx % COLORS.length],
                        width: `${Math.min(100, ch.salesSharePct)}%`,
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <OutOfScopeNotice
          title="결제수단별 비중 · 시간대별 매출"
          reason="결제수단별 및 시간대별 매출 데이터가 없어 이 위젯은 연결하지 않았습니다. 일별 추이와 채널별 비중은 위 실제 차트에서 확인할 수 있습니다."
        />
      </div>
    </div>
  );
}
