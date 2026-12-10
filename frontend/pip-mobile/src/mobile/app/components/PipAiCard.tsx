import { formatSignedPct, formatWon } from "@/mobile/lib/api";
import type { SalesSummary } from "@/mobile/types";

interface PipAiCardProps {
  summary: SalesSummary | null;
  atRiskCount: number;
  openAlertCount: number;
  loading?: boolean;
  onOpenChat?: () => void;
}

export default function PipAiCard({
  summary,
  atRiskCount,
  openAlertCount,
  loading,
  onOpenChat,
}: PipAiCardProps) {
  if (loading && !summary) {
    return <div className="h-[106px] bg-[#1f97d3]/70 rounded-[20px] animate-pulse" />;
  }

  const lines: string[] = [];
  if (summary) {
    const diff =
      summary.sales_change_vs_last_week_pct !== null
        ? ` (전주 같은 요일 대비 ${formatSignedPct(summary.sales_change_vs_last_week_pct)})`
        : "";
    lines.push(
      `기준일(${summary.biz_date}) 매출은 ${formatWon(summary.sales_amount)}, 주문 ${summary.order_count.toLocaleString("ko-KR")}건입니다.${diff}`,
    );
  } else {
    lines.push("매장 운영 현황을 불러오고 있습니다.");
  }

  if (atRiskCount > 0 || openAlertCount > 0) {
    const parts: string[] = [];
    if (atRiskCount > 0) parts.push(`소진 위험 품목 ${atRiskCount}종`);
    if (openAlertCount > 0) parts.push(`미확인 알림 ${openAlertCount}건`);
    lines.push(`${parts.join(" · ")} 확인이 필요합니다.`);
  } else {
    lines.push("현재 소진 위험 품목과 미확인 알림이 없습니다.");
  }

  return (
    <button
      type="button"
      onClick={onOpenChat}
      className="w-full text-left rounded-[20px] px-[16px] py-[15px] relative overflow-hidden"
      style={{
        background: "linear-gradient(89deg, #008EE0 1.2%, #38A6D3 105.18%)",
      }}
    >
      <div className="relative z-10">
        <div className="flex items-center justify-between mb-[6px]">
          <div className="flex items-center gap-[5px]">
            <svg width="14" height="12" viewBox="0 0 13.5 12" fill="none">
              <path
                d="M6.2 0.6C6.6 3.5 7.6 4.9 10.8 5.6C7.6 6.3 6.6 7.7 6.2 10.6C5.8 7.7 4.8 6.3 1.6 5.6C4.8 4.9 5.8 3.5 6.2 0.6ZM11.3 0.2L11.7 1.3L12.8 1.7L11.7 2.1L11.3 3.2L10.9 2.1L9.8 1.7L10.9 1.3Z"
                fill="white"
              />
            </svg>
            <span className="text-white text-[14px] font-bold leading-[20px]">PIP AI</span>
            <div className="w-[1px] h-[11px] bg-white/70 mx-[4px]" />
            <span className="text-white/90 text-[10px]">매장 운영 요약</span>
          </div>
          <span className="text-white/90 text-[10px] font-medium">채팅 열기 ›</span>
        </div>
        <p className="text-white text-[12px] font-normal leading-[19px] whitespace-pre-line break-words">
          {lines.join("\n")}
        </p>
      </div>
    </button>
  );
}
