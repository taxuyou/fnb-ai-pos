import { useState, useMemo } from "react";
import {
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Area,
  AreaChart,
} from "recharts";
import type { SalesOverview, SalesSummary } from "@/mobile/types";
import { formatKRW, formatShortDate, formatSignedPct } from "@/mobile/lib/api";
import { ErrorCard } from "./OutOfScopeNotice";

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ value: number; payload?: { label: string; orderCount: number } }>;
}

function CustomTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const entry = payload[0];
  return (
    <div className="bg-white border border-[#E5E5EF] rounded-[8px] px-[8px] py-[4px] shadow-[0_2px_6px_rgba(31,151,211,0.12)] whitespace-nowrap">
      <div className="text-[#666] text-[9px]">{entry.payload?.label}</div>
      <div className="text-[#1E1B39] text-[11px] font-bold">
        {formatKRW(entry.value)}
      </div>
    </div>
  );
}

interface DailySalesCardProps {
  summary: SalesSummary | null;
  overview: SalesOverview | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

export default function DailySalesCard({
  summary,
  overview,
  loading,
  error,
  onRetry,
}: DailySalesCardProps) {
  const [collapsed, setCollapsed] = useState(false);

  const chartData = useMemo(
    () =>
      (overview?.series ?? []).map((pt) => ({
        date: pt.date,
        label: formatShortDate(pt.date),
        salesAmount: pt.sales_amount,
        orderCount: pt.order_count,
      })),
    [overview],
  );

  if (loading && !summary && !overview) {
    return <div className="bg-white rounded-[20px] h-[290px] animate-pulse" />;
  }

  if (error && !summary && !overview) {
    return <ErrorCard message={`매출 정보를 불러오지 못했습니다: ${error}`} onRetry={onRetry} />;
  }

  if (!summary && !overview) {
    return (
      <div className="bg-white border border-[#ebebeb] rounded-[20px] px-[20px] py-[24px] text-center text-[#787878] text-[12px]">
        표시할 매출 데이터가 없습니다.
      </div>
    );
  }

  const salesPct = summary?.sales_change_vs_last_week_pct;
  const orderPct = summary?.order_count_change_vs_last_week_pct;

  return (
    <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
      {/* 헤더 */}
      <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[10px]">
        <div className="flex items-center gap-[7px]">
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <path
              d="M4.38394 5.33158C4.45411 5.29107 4.51237 5.2328 4.55287 5.16263C4.59337 5.09246 4.61469 5.01286 4.61467 4.93184V0.778711C4.61426 0.70514 4.59626 0.632734 4.56218 0.567531C4.5281 0.502329 4.47892 0.446221 4.41875 0.403886C4.35858 0.361551 4.28916 0.334217 4.21627 0.324164C4.14339 0.314111 4.06916 0.32163 3.99978 0.346094C2.65288 0.822789 1.5202 1.7643 0.805339 3.00137C0.0904821 4.23844 -0.159662 5.68993 0.0998748 7.09492C0.113328 7.16758 0.14403 7.23594 0.189401 7.29426C0.234772 7.35258 0.293484 7.39915 0.360599 7.43006C0.421082 7.45834 0.487065 7.47292 0.553835 7.47274C0.634828 7.47278 0.714403 7.45149 0.784564 7.41102L4.38394 5.33158ZM3.69175 1.47782V4.66535L0.929923 6.25911C0.923001 6.17201 0.923001 6.08433 0.923001 5.99896C0.92382 5.06356 1.18274 4.14653 1.67125 3.34883C2.15977 2.55113 2.85892 1.9037 3.69175 1.47782ZM11.998 5.99896C11.9985 7.31592 11.5655 8.59644 10.766 9.64294C9.96651 10.6894 8.84484 11.4438 7.57409 11.7895C6.30333 12.1353 4.9541 12.0533 3.73457 11.5562C2.51504 11.0591 1.49298 10.1744 0.826095 9.03882C0.795007 8.98636 0.774623 8.92827 0.766121 8.86789C0.757618 8.80751 0.761166 8.74604 0.77656 8.68705C0.791954 8.62805 0.818887 8.57268 0.855805 8.52415C0.892722 8.47562 0.938891 8.43489 0.991643 8.40431L5.53759 5.75843V0.461459C5.53759 0.339072 5.5862 0.221698 5.67274 0.135158C5.75928 0.0486178 5.87666 0 5.99904 0C7.0459 0.000534146 8.07442 0.274876 8.98247 0.795789C9.89053 1.3167 10.6465 2.06607 11.1755 2.96949C11.1818 2.97871 11.1876 2.98794 11.1933 2.99775C11.1991 3.00756 11.2049 3.01909 11.2101 3.02947C11.7277 3.93345 11.9993 4.95729 11.998 5.99896Z"
              fill="#555555"
            />
          </svg>
          <span className="text-[#555] text-[14px] font-bold leading-[20px]">
            일별 매출
          </span>
          <span className="text-[#787878] text-[9px] leading-[20px]">
            RECENT 7 DAYS
          </span>
        </div>
        {salesPct !== null && salesPct !== undefined && (
          <span
            className={`text-[11px] font-bold px-[8px] py-[2px] rounded-full ${
              salesPct >= 0
                ? "bg-[#eaf7ef] text-[#2d8f4e]"
                : "bg-[#fff2ec] text-[#d94324]"
            }`}
          >
            전주 대비 {formatSignedPct(salesPct)}
          </span>
        )}
      </div>

      {/* 최근 7일 일별 매출 차트 */}
      <div className="bg-white mx-[20px] rounded-[20px] pt-[4px] pb-[6px]">
        {chartData.length > 0 ? (
          <div className="px-[4px]">
            <ResponsiveContainer width="100%" height={124}>
              <AreaChart data={chartData} margin={{ top: 10, right: 8, left: 8, bottom: 0 }}>
                <defs>
                  <linearGradient id="myStoreGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#3aaedd" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#3aaedd" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5e5e5" />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 10, fill: "#615e83" }}
                  tickLine={false}
                  axisLine={false}
                />
                <YAxis hide />
                <Tooltip
                  content={<CustomTooltip />}
                  cursor={{ stroke: "#CFCFE0", strokeWidth: 1, strokeDasharray: "2 2" }}
                />
                <Area
                  type="monotone"
                  dataKey="salesAmount"
                  name="일 매출"
                  stroke="#3aaedd"
                  strokeWidth={2}
                  fill="url(#myStoreGrad)"
                  isAnimationActive={false}
                  dot={{ r: 2.5, fill: "#3aaedd" }}
                  activeDot={{ r: 4, fill: "#1F97D3", stroke: "#fff", strokeWidth: 1.5 }}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="h-[100px] flex items-center justify-center text-[12px] text-[#888]">
            최근 7일 추이 데이터가 없습니다.
          </div>
        )}
      </div>

      {/* 기준일 표시 */}
      <div className="mx-[20px] bg-[#f0f1f3] rounded-[20px] h-[32px] flex items-center justify-center px-[16px] mt-[6px]">
        <span className="text-[#333] text-[12px] font-bold">
          최근 영업일 {summary?.biz_date ?? overview?.end_date ?? "-"}
          {overview ? ` (${formatShortDate(overview.start_date)} ~ ${formatShortDate(overview.end_date)})` : ""}
        </span>
      </div>

      {/* 매출 요약 테이블 */}
      <div className="bg-[#f6f7f9] mx-[20px] rounded-[20px] mt-[10px] px-[20px] pt-[12px] pb-[10px]">
        {!collapsed && (
          <>
            <div className="flex justify-between text-[10px] text-[#333] mb-[8px]">
              <span>항목</span>
              <span>실적</span>
            </div>
            <div className="h-[1px] bg-[#e5e5e5] mb-[8px]" />
            {summary && (
              <>
                <div className="flex justify-between items-center mb-[8px]">
                  <span className="text-[#333] text-[12px]">기준일 주문 건수</span>
                  <span className="text-[#333] text-[13px] font-bold">
                    {summary.order_count.toLocaleString("ko-KR")}건
                    {orderPct !== null && orderPct !== undefined && (
                      <span className="text-[11px] font-normal text-[#666] ml-[6px]">
                        ({formatSignedPct(orderPct)})
                      </span>
                    )}
                  </span>
                </div>
                {overview && (
                  <div className="flex justify-between items-center mb-[8px]">
                    <span className="text-[#333] text-[12px]">최근 7일 합계</span>
                    <span className="text-[#333] text-[13px] font-bold">
                      {formatKRW(overview.sales_amount)} · {overview.order_count.toLocaleString("ko-KR")}건
                    </span>
                  </div>
                )}
              </>
            )}
            <div className="h-[1px] bg-[#e5e5e5] mb-[8px]" />
          </>
        )}
        <div className="flex justify-between items-center">
          <span className="text-black text-[14px] font-bold">기준일 매출</span>
          <span className="text-[#1f97d3] text-[18px] font-bold">
            {summary ? formatKRW(summary.sales_amount) : "-"}
          </span>
        </div>
      </div>

      {/* 접기/펼치기 버튼 */}
      <button
        type="button"
        onClick={() => setCollapsed((v) => !v)}
        className="mt-[10px] mx-[20px] w-[calc(100%-40px)] h-[32px] cursor-pointer border border-dashed border-[#1f97d3] rounded-[20px] flex items-center justify-center gap-[8px]"
      >
        <svg
          width="8"
          height="8"
          viewBox="0 0 8 8"
          fill="none"
          className={`transition-transform ${collapsed ? "rotate-180" : ""}`}
        >
          <path
            d="M1 6L4 2L7 6"
            stroke="#1f97d3"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span className="text-[#1f97d3] text-[11px] font-bold">
          {collapsed ? "펼치기" : "접기"}
        </span>
      </button>
    </div>
  );
}
