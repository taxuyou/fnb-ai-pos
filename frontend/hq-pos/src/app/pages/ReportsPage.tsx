import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { jsPDF } from "jspdf";
import html2canvas from "html2canvas";
import {
  EmptyCard,
  ErrorBanner,
  LoadingCard,
  OutOfScopeNotice,
} from "../components/OutOfScopeNotice";
import {
  formatApiError,
  getEvents,
  getHqStoreRanking,
  getStoreInventory,
  getStoreSalesOverview,
} from "../../lib/api";
import { formatKRW, formatNum, formatSignedPct } from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type {
  HqRankingRow,
  SalesEventItem,
  StoreSalesOverview,
} from "../../types/api";

export function ReportsPage() {
  const {
    filteredStores,
    filterLabel,
    latestBizDate,
    loading: hqLoading,
    error: hqError,
    refresh: refreshHq,
    showToast,
  } = useStoreFilter();

  const [ranking, setRanking] = useState<HqRankingRow[]>([]);
  const [overviews, setOverviews] = useState<StoreSalesOverview[]>([]);
  const [riskCountByStore, setRiskCountByStore] = useState<Record<string, number>>({});
  const [events, setEvents] = useState<SalesEventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"pdf" | "png" | null>(null);

  const reportAreaRef = useRef<HTMLDivElement>(null);

  const storeIdsKey = useMemo(
    () => filteredStores.map((s) => s.store_id).join(","),
    [filteredStores],
  );

  const loadReportData = useCallback(async () => {
    if (filteredStores.length === 0) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [rankingRes, overviewList, inventoryList, eventsRes] = await Promise.all([
        getHqStoreRanking({ metric: "sales_amount", order: "top", limit: 20 }),
        Promise.all(filteredStores.map((s) => getStoreSalesOverview(s.store_id, 14))),
        Promise.all(filteredStores.map((s) => getStoreInventory(s.store_id))),
        getEvents(),
      ]);
      const idSet = new Set(filteredStores.map((s) => s.store_id));
      setRanking(rankingRes.data.rows.filter((r) => idSet.has(r.store_id)));
      setOverviews(overviewList);
      const riskMap: Record<string, number> = {};
      for (const inv of inventoryList) {
        riskMap[inv.store_id] = inv.items.filter((i) => i.at_risk).length;
      }
      setRiskCountByStore(riskMap);
      setEvents(eventsRes.events);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [filteredStores]);

  useEffect(() => {
    if (!hqLoading) {
      void loadReportData();
    }
  }, [hqLoading, storeIdsKey, loadReportData]);

  const totalSales = ranking.reduce((acc, r) => acc + r.sales_amount, 0);
  const avgSales = ranking.length > 0 ? totalSales / ranking.length : 0;
  const totalInProgress = ranking.reduce((acc, r) => acc + r.orders_in_progress, 0);
  const totalConfirmed = ranking.reduce((acc, r) => acc + r.orders_confirmed, 0);
  const totalAlerts = ranking.reduce((acc, r) => acc + r.open_alerts, 0);
  const topStore = ranking[0];
  const bottomStore = ranking[ranking.length - 1];

  const channelSummary = useMemo(() => {
    const map = new Map<string, { label: string; sales: number; orders: number }>();
    for (const ov of overviews) {
      for (const ch of ov.channels) {
        const curr = map.get(ch.channel) ?? { label: ch.label, sales: 0, orders: 0 };
        curr.sales += ch.sales_amount;
        curr.orders += ch.order_count;
        map.set(ch.channel, curr);
      }
    }
    const list = Array.from(map.entries()).map(([channel, d]) => ({ channel, ...d }));
    const total = list.reduce((acc, x) => acc + x.sales, 0) || 1;
    return list
      .map((x) => ({ ...x, sharePct: (x.sales / total) * 100 }))
      .sort((a, b) => b.sales - a.sales);
  }, [overviews]);

  const handleExportPdf = async () => {
    if (!reportAreaRef.current || exporting) return;
    setExporting("pdf");
    try {
      const canvas = await html2canvas(reportAreaRef.current, {
        scale: 2,
        useCORS: true,
        logging: false,
        backgroundColor: "#ffffff",
      });
      const imgData = canvas.toDataURL("image/png");
      const pdf = new jsPDF("p", "mm", "a4");
      const pdfWidth = pdf.internal.pageSize.getWidth();
      const pdfHeight = (canvas.height * pdfWidth) / canvas.width;
      pdf.addImage(imgData, "PNG", 0, 0, pdfWidth, pdfHeight);
      pdf.save(`HQ_Store_Comparison_${latestBizDate ?? "latest"}.pdf`);
      showToast("점포 비교 요약 PDF를 저장했습니다.", "success");
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "PDF 저장 중 오류가 발생했습니다.",
        "error",
      );
    } finally {
      setExporting(null);
    }
  };

  const handleExportPng = async () => {
    if (!reportAreaRef.current || exporting) return;
    setExporting("png");
    try {
      const canvas = await html2canvas(reportAreaRef.current, {
        scale: 2,
        useCORS: true,
        logging: false,
        backgroundColor: "#ffffff",
      });
      const link = document.createElement("a");
      link.download = `HQ_Store_Comparison_${latestBizDate ?? "latest"}.png`;
      link.href = canvas.toDataURL("image/png");
      link.click();
      showToast("점포 비교 요약 이미지를 저장했습니다.", "success");
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : "이미지 저장 중 오류가 발생했습니다.",
        "error",
      );
    } finally {
      setExporting(null);
    }
  };

  return (
    <div data-screen="reports" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {hqError && <ErrorBanner message={hqError} onRetry={() => void refreshHq()} />}
      {error && <ErrorBanner message={error} onRetry={() => void loadReportData()} />}

      {/* Export action banner */}
      <div
        style={{
          padding: 22,
          background: "linear-gradient(135deg, #111827 0%, #1f2937 100%)",
          color: "#fff",
          borderRadius: 20,
          boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
          flexWrap: "wrap",
        }}
      >
        <div>
          <h3 style={{ margin: "0 0 6px", fontSize: 19, fontWeight: 800 }}>
            점포 비교 요약 리포트
          </h3>
          <p style={{ margin: 0, color: "rgba(255,255,255,.72)", fontSize: 13, lineHeight: 1.55 }}>
            기준일 {latestBizDate ?? "—"} · {filterLabel} 실제 조회 데이터를 바탕으로 요약 표를
            구성합니다. 아래 보고서 영역을 PDF 또는 이미지로 내보낼 수 있습니다.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            type="button"
            disabled={loading || exporting !== null || ranking.length === 0}
            onClick={() => void handleExportPdf()}
            style={{
              height: 40,
              padding: "0 18px",
              borderRadius: 999,
              border: 0,
              background:
                loading || exporting !== null
                  ? "rgba(255,255,255,0.2)"
                  : "linear-gradient(135deg, #ff6e00, #e91e8c)",
              color: "#fff",
              fontWeight: 800,
              cursor: loading || exporting !== null ? "not-allowed" : "pointer",
              fontSize: 13,
            }}
          >
            {exporting === "pdf" ? "PDF 생성 중..." : "PDF 내보내기"}
          </button>
          <button
            type="button"
            disabled={loading || exporting !== null || ranking.length === 0}
            onClick={() => void handleExportPng()}
            style={{
              height: 40,
              padding: "0 18px",
              borderRadius: 999,
              border: "1px solid rgba(255,255,255,0.28)",
              background: "rgba(255,255,255,0.08)",
              color: "#fff",
              fontWeight: 700,
              cursor: loading || exporting !== null ? "not-allowed" : "pointer",
              fontSize: 13,
            }}
          >
            {exporting === "png" ? "이미지 생성 중..." : "이미지 저장"}
          </button>
        </div>
      </div>

      {/* Capturable report body */}
      <div
        ref={reportAreaRef}
        style={{ display: "flex", flexDirection: "column", gap: 16 }}
      >
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
          {[
            {
              label: "최근 영업일 총 매출",
              value: loading ? "..." : formatKRW(totalSales),
              sub: `기준일 ${latestBizDate ?? "—"}`,
              color: "#ff6e00",
            },
            {
              label: "점포 평균 매출",
              value: loading ? "..." : formatKRW(avgSales),
              sub: `${ranking.length}개 점포 평균`,
              color: "#2563eb",
            },
            {
              label: "발주 진행 / 확정",
              value: loading ? "..." : `${totalInProgress} / ${totalConfirmed}건`,
              sub: "전 점포 발주 합계",
              color: "#1e3a5f",
            },
            {
              label: "미확인 알림",
              value: loading ? "..." : `${totalAlerts}건`,
              sub: "소진 위험 기준",
              color: totalAlerts > 0 ? "#dc2626" : "#16a34a",
            },
          ].map((card) => (
            <div
              key={card.label}
              style={{
                padding: 16,
                borderRadius: 16,
                background: "#fff",
                border: "1px solid #e7ebf3",
                boxShadow: "0 4px 12px rgba(0,0,0,0.04)",
              }}
            >
              <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600, marginBottom: 6 }}>
                {card.label}
              </div>
              <div style={{ fontSize: 20, fontWeight: 800, color: card.color }}>{card.value}</div>
              <div style={{ fontSize: 11, color: "#6b7280", marginTop: 4 }}>{card.sub}</div>
            </div>
          ))}
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1.65fr 0.35fr", gap: 16 }}>
          {/* Store comparison table */}
          <div
            style={{
              background: "#fff",
              border: "1px solid #e7ebf3",
              borderRadius: 20,
              boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
              padding: 20,
              minWidth: 0,
            }}
          >
            <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
              점포 비교 요약표
            </h3>
            <p style={{ margin: "0 0 14px", fontSize: 12, color: "#6b7280" }}>
              매출 순위, 전주 대비 증감, 발주 진행, 미확인 알림, 소진 위험 품목 수
            </p>
            {loading ? (
              <LoadingCard />
            ) : ranking.length === 0 ? (
              <EmptyCard label="비교할 점포 데이터가 없습니다." />
            ) : (
              <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, whiteSpace: "nowrap" }}>
                <thead>
                  <tr style={{ background: "#f8fafc", color: "#64748b", textAlign: "left" }}>
                    <th style={{ padding: "8px 6px" }}>순위</th>
                    <th style={{ padding: "8px 6px" }}>점포</th>
                    <th style={{ padding: "8px 6px" }}>지역</th>
                    <th style={{ padding: "8px 6px", textAlign: "right" }}>매출</th>
                    <th style={{ padding: "8px 6px", textAlign: "right" }}>전주대비</th>
                    <th style={{ padding: "8px 6px", textAlign: "right" }}>발주</th>
                    <th style={{ padding: "8px 6px", textAlign: "right" }}>알림</th>
                    <th style={{ padding: "8px 6px", textAlign: "right" }}>위험</th>
                  </tr>
                </thead>
                <tbody>
                  {ranking.map((row) => (
                    <tr key={row.store_id} style={{ borderTop: "1px solid #f1f5f9" }}>
                      <td style={{ padding: "9px 6px", fontWeight: 700, color: "#9ca3af" }}>
                        {row.rank}
                      </td>
                      <td style={{ padding: "9px 6px", fontWeight: 800, color: "#111827" }}>
                        {row.store_name}
                      </td>
                      <td style={{ padding: "9px 6px", color: "#64748b" }}>{row.region}</td>
                      <td style={{ padding: "9px 6px", textAlign: "right", fontWeight: 700 }}>
                        {formatKRW(row.sales_amount)}
                      </td>
                      <td
                        style={{
                          padding: "9px 6px",
                          textAlign: "right",
                          fontWeight: 700,
                          color:
                            row.sales_change_vs_last_week_pct === null
                              ? "#9ca3af"
                              : row.sales_change_vs_last_week_pct >= 0
                                ? "#16a34a"
                                : "#dc2626",
                        }}
                      >
                        {formatSignedPct(row.sales_change_vs_last_week_pct)}
                      </td>
                      <td style={{ padding: "9px 6px", textAlign: "right", color: "#334155" }}>
                        {row.orders_in_progress}/{row.orders_confirmed}
                      </td>
                      <td
                        style={{
                          padding: "9px 6px",
                          textAlign: "right",
                          fontWeight: 700,
                          color: row.open_alerts > 0 ? "#dc2626" : "#16a34a",
                        }}
                      >
                        {row.open_alerts}건
                      </td>
                      <td
                        style={{
                          padding: "9px 6px",
                          textAlign: "right",
                          fontWeight: 700,
                          color: (riskCountByStore[row.store_id] ?? 0) > 0 ? "#d97706" : "#16a34a",
                        }}
                      >
                        {riskCountByStore[row.store_id] ?? 0}개
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </div>

          {/* Right side: Channel mix + Events */}
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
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
                최근 14일 채널별 매출
              </h3>
              {channelSummary.length === 0 ? (
                <div style={{ fontSize: 12, color: "#6b7280" }}>채널 데이터가 없습니다.</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {channelSummary.map((ch) => (
                    <div
                      key={ch.channel}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        padding: "6px 0",
                        borderBottom: "1px solid #f3f4f6",
                      }}
                    >
                      <div>
                        <span style={{ fontSize: 13, fontWeight: 700, color: "#374151" }}>
                          {ch.label}
                        </span>
                        <span style={{ display: "block", fontSize: 11, color: "#6b7280" }}>
                          {formatNum(ch.orders)}건
                        </span>
                      </div>
                      <div style={{ textAlign: "right" }}>
                        <div style={{ fontSize: 14, fontWeight: 800, color: "#111827" }}>
                          {ch.sharePct.toFixed(1)}%
                        </div>
                        <div style={{ fontSize: 11, color: "#6b7280" }}>{formatKRW(ch.sales)}</div>
                      </div>
                    </div>
                  ))}
                </div>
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
              <h3 style={{ margin: "0 0 10px", fontSize: 16, fontWeight: 800, color: "#111827" }}>
                등록된 프로모션·명절 일정
              </h3>
              {events.length === 0 ? (
                <div style={{ fontSize: 12, color: "#6b7280" }}>등록된 일정이 없습니다.</div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {events.slice(0, 6).map((ev) => (
                    <div
                      key={ev.id}
                      style={{
                        padding: "8px 10px",
                        borderRadius: 10,
                        background: "#f8fafc",
                        border: "1px solid #e2e8f0",
                        fontSize: 12,
                      }}
                    >
                      <div style={{ fontWeight: 700, color: "#111827" }}>{ev.name}</div>
                      <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>
                        {ev.kind === "holiday" ? "명절" : "프로모션"} · {ev.start_date} ~{" "}
                        {ev.end_date}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Bottom 3-column comparison */}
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
            상·하위 점포 요약
          </h3>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 14 }}>
            <div style={{ padding: 16, borderRadius: 14, background: "#f0fdf4", border: "1px solid #bbf7d0" }}>
              <div style={{ fontSize: 11, color: "#6b7280", marginBottom: 4 }}>최고 매출 점포</div>
              <div style={{ fontSize: 16, fontWeight: 800, color: "#111827" }}>
                {topStore?.store_name ?? "—"}
              </div>
              <div style={{ fontSize: 12, color: "#16a34a", fontWeight: 700, marginTop: 4 }}>
                {topStore ? formatKRW(topStore.sales_amount) : "—"}
              </div>
            </div>
            <div style={{ padding: 16, borderRadius: 14, background: "#eff6ff", border: "1px solid #bfdbfe" }}>
              <div style={{ fontSize: 11, color: "#6b7280", marginBottom: 4 }}>점포 평균 매출</div>
              <div style={{ fontSize: 16, fontWeight: 800, color: "#111827" }}>
                {formatKRW(avgSales)}
              </div>
              <div style={{ fontSize: 12, color: "#2563eb", fontWeight: 700, marginTop: 4 }}>
                {ranking.length}개 점포 기준
              </div>
            </div>
            <div style={{ padding: 16, borderRadius: 14, background: "#fef2f2", border: "1px solid #fecaca" }}>
              <div style={{ fontSize: 11, color: "#6b7280", marginBottom: 4 }}>최저 매출 점포</div>
              <div style={{ fontSize: 16, fontWeight: 800, color: "#111827" }}>
                {bottomStore?.store_name ?? "—"}
              </div>
              <div style={{ fontSize: 12, color: "#dc2626", fontWeight: 700, marginTop: 4 }}>
                {bottomStore ? formatKRW(bottomStore.sales_amount) : "—"}
              </div>
            </div>
          </div>
        </div>
      </div>

      <OutOfScopeNotice
        title="캠페인 참여율 · 결제수단별 보고서"
        reason="캠페인 참여 여부, 쿠폰 사용률 및 결제수단별 매출 데이터가 없어 해당 분석 항목은 연결하지 않았습니다."
      />
    </div>
  );
}
