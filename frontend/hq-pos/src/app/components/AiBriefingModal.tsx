import { useNavigate } from "react-router";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import { formatKRW, formatNum, formatSignedPct } from "../../lib/format";

interface AiBriefingModalProps {
  onClose: () => void;
}

export function AiBriefingModal({ onClose }: AiBriefingModalProps) {
  const navigate = useNavigate();
  const { summary, stores, openAlerts, latestBizDate } = useStoreFilter();

  const sortedStores = [...stores].sort((a, b) => b.sales_amount - a.sales_amount);
  const topStore = sortedStores[0];
  const bottomStore = sortedStores[sortedStores.length - 1];
  const decliningStores = stores.filter(
    (s) => s.sales_change_vs_last_week_pct !== null && s.sales_change_vs_last_week_pct < 0,
  );

  const summaryLines: string[] = summary
    ? [
        `최근 영업일(${latestBizDate ?? "—"}) 기준 전체 ${summary.store_count}개 점포 매출 합계는 ${formatKRW(summary.sales_amount)}, 고객 주문은 ${formatNum(summary.customer_order_count)}건입니다.`,
        `발주는 진행 중 ${summary.orders_in_progress}건, 확정 완료 ${summary.orders_confirmed}건입니다.`,
        summary.open_alerts > 0
          ? `미확인 알림은 ${summary.stores_with_alerts}개 점포에서 총 ${summary.open_alerts}건 발생했습니다.`
          : "현재 미확인 알림은 없습니다.",
      ]
    : ["본사 요약 데이터를 불러오는 중입니다."];

  const items = [
    ...(topStore && bottomStore
      ? [
          {
            id: "sales-gap",
            badge: "매출 비교",
            badgeColor: "#2563eb",
            badgeBg: "#eff6ff",
            title: `최상위 ${topStore.store_name} · 최하위 ${bottomStore.store_name}`,
            summary: `${topStore.store_name} 매출 ${formatKRW(topStore.sales_amount)} (${formatSignedPct(topStore.sales_change_vs_last_week_pct)}), ${bottomStore.store_name} 매출 ${formatKRW(bottomStore.sales_amount)} (${formatSignedPct(bottomStore.sales_change_vs_last_week_pct)})입니다.`,
            action: "매출 분석 보기",
            to: "/sales",
          },
        ]
      : []),
    ...(decliningStores.length > 0
      ? [
          {
            id: "sales-decline",
            badge: "전주 대비 하락",
            badgeColor: "#d97706",
            badgeBg: "#fff7ed",
            title: `전주 같은 요일 대비 매출 하락 점포 ${decliningStores.length}곳`,
            summary: decliningStores
              .map(
                (s) =>
                  `${s.store_name}(${formatSignedPct(s.sales_change_vs_last_week_pct)})`,
              )
              .join(", "),
            action: "점포 운영 확인",
            to: "/store-ops",
          },
        ]
      : []),
    {
      id: "alerts",
      badge: openAlerts.length > 0 ? "미확인 알림" : "알림 안정",
      badgeColor: openAlerts.length > 0 ? "#dc2626" : "#16a34a",
      badgeBg: openAlerts.length > 0 ? "#fef2f2" : "#f0fdf4",
      title: `미확인 알림 ${summary?.open_alerts ?? openAlerts.length}건`,
      summary:
        openAlerts.length > 0
          ? openAlerts
              .slice(0, 3)
              .map((a) => `[${a.store_name}] ${a.title}`)
              .join(" / ")
          : "전 점포에 미확인 소진 위험 알림이 없습니다.",
      action: "알림 현황 보기",
      to: "/alerts",
    },
    {
      id: "orders",
      badge: "발주 현황",
      badgeColor: "#1e3a5f",
      badgeBg: "#f1f5f9",
      title: `발주 진행 ${summary?.orders_in_progress ?? 0}건 · 확정 ${summary?.orders_confirmed ?? 0}건`,
      summary:
        "본사 콘솔에서는 전 점포 발주 진행 및 확정 이력을 조회할 수 있으며, 초안 작성과 확정은 점주 콘솔에서 진행합니다.",
      action: "발주 현황 보기",
      to: "/orders",
    },
  ];

  const handleNav = (to: string) => {
    onClose();
    navigate(to);
  };

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 1000,
        background: "rgba(15,23,42,0.55)",
        backdropFilter: "blur(4px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          position: "relative",
          width: "100%",
          maxWidth: 560,
          background: "#fff",
          borderRadius: 24,
          boxShadow: "0 32px 80px rgba(15,23,42,0.22)",
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
          maxHeight: "90vh",
        }}
      >
        <div
          style={{
            background: "linear-gradient(135deg, #111827 0%, #1f2937 100%)",
            padding: "22px 24px 18px",
            color: "#fff",
            flexShrink: 0,
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "flex-start",
              justifyContent: "space-between",
              marginBottom: 14,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <div
                style={{
                  width: 40,
                  height: 40,
                  borderRadius: 14,
                  background: "linear-gradient(135deg, #ff6e00, #e91e8c)",
                  display: "grid",
                  placeItems: "center",
                  fontSize: 18,
                }}
              >
                ✦
              </div>
              <div>
                <div style={{ fontSize: 18, fontWeight: 800, lineHeight: 1.2 }}>
                  본사 운영 브리핑
                </div>
                <div style={{ fontSize: 12, color: "rgba(255,255,255,.65)", marginTop: 2 }}>
                  기준일 {latestBizDate ?? "—"} · 샘플 베이커리 본사 · 전체{" "}
                  {summary?.store_count ?? stores.length}개 점포
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="닫기"
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                border: "1px solid rgba(255,255,255,.2)",
                background: "rgba(255,255,255,.08)",
                color: "#fff",
                cursor: "pointer",
                fontSize: 18,
              }}
            >
              ×
            </button>
          </div>

          <div
            style={{
              background: "rgba(255,255,255,.07)",
              border: "1px solid rgba(255,255,255,.12)",
              borderRadius: 14,
              padding: "14px 16px",
            }}
          >
            <div
              style={{
                fontSize: 11,
                fontWeight: 800,
                letterSpacing: "0.08em",
                color: "rgba(255,255,255,.55)",
                marginBottom: 10,
              }}
            >
              최근 영업일 집계 요약
            </div>
            {summaryLines.map((line, i) => (
              <div
                key={i}
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: 8,
                  marginBottom: i < summaryLines.length - 1 ? 8 : 0,
                }}
              >
                <span
                  style={{
                    width: 18,
                    height: 18,
                    borderRadius: 6,
                    background: "linear-gradient(135deg, #ff6e00, #e91e8c)",
                    display: "grid",
                    placeItems: "center",
                    fontSize: 10,
                    fontWeight: 800,
                    flexShrink: 0,
                    marginTop: 1,
                    color: "#fff",
                  }}
                >
                  {i + 1}
                </span>
                <span style={{ fontSize: 13, color: "rgba(255,255,255,.88)", lineHeight: 1.55 }}>
                  {line}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div
          style={{
            padding: "18px 24px",
            overflowY: "auto",
            flex: 1,
            display: "flex",
            flexDirection: "column",
            gap: 12,
          }}
        >
          <div
            style={{
              fontSize: 11,
              fontWeight: 800,
              color: "#9ca3af",
              letterSpacing: "0.08em",
              textTransform: "uppercase",
            }}
          >
            주요 확인 항목 ({items.length}건)
          </div>

          {items.map((item) => (
            <div
              key={item.id}
              style={{
                border: "1px solid #e7ebf3",
                borderRadius: 16,
                padding: "14px 16px",
                background: "#fff",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                <span
                  style={{
                    padding: "3px 9px",
                    borderRadius: 999,
                    fontSize: 11,
                    fontWeight: 800,
                    background: item.badgeBg,
                    color: item.badgeColor,
                  }}
                >
                  {item.badge}
                </span>
                <span style={{ fontSize: 14, fontWeight: 700, color: "#111827" }}>
                  {item.title}
                </span>
              </div>
              <p style={{ margin: "0 0 10px", fontSize: 13, color: "#4b5563", lineHeight: 1.55 }}>
                {item.summary}
              </p>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button
                  type="button"
                  onClick={() => handleNav(item.to)}
                  style={{
                    height: 32,
                    padding: "0 14px",
                    borderRadius: 999,
                    border: 0,
                    background: "linear-gradient(135deg, #ff6e00, #e91e8c)",
                    color: "#fff",
                    fontWeight: 700,
                    cursor: "pointer",
                    fontSize: 12,
                  }}
                >
                  {item.action} →
                </button>
              </div>
            </div>
          ))}
        </div>

        <div
          style={{
            padding: "14px 24px",
            borderTop: "1px solid #e7ebf3",
            display: "flex",
            justifyContent: "flex-end",
            gap: 8,
            flexShrink: 0,
          }}
        >
          <button
            type="button"
            onClick={() => handleNav("/reports")}
            style={{
              height: 36,
              padding: "0 16px",
              borderRadius: 12,
              border: 0,
              background: "#111827",
              color: "#fff",
              fontWeight: 700,
              cursor: "pointer",
              fontSize: 13,
            }}
          >
            리포트 화면으로 이동
          </button>
        </div>
      </div>
    </div>
  );
}
