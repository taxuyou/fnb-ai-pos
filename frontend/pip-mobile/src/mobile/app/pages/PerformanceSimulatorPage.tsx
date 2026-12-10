import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type {
  ChannelBreakdownOutput,
  ProductRankingOutput,
  RelativePeriod,
  SalesTrendOutput,
  WasteSummaryOutput,
} from "@/mobile/types";
import {
  formatApiError,
  formatKRW,
  formatShortDate,
  formatSignedPct,
  formatWon,
  getChannelReport,
  getProductRankingReport,
  getSalesTrendReport,
  getWasteReport,
} from "@/mobile/lib/api";
import { ProductImage } from "../components/ProductImage";
import { ErrorCard } from "../components/OutOfScopeNotice";

const PROGRESS_GRADIENT = "linear-gradient(92deg, #3FAF60 -50.65%, #3AAEDD 121.87%)";

const PERIODS: Array<{ value: RelativePeriod; label: string }> = [
  { value: "this_week", label: "이번 주" },
  { value: "last_week", label: "지난주" },
  { value: "this_month", label: "이번 달" },
  { value: "last_month", label: "지난달" },
];

const DIRECTION_LABEL: Record<SalesTrendOutput["direction"], { text: string; cls: string }> = {
  up: { text: "상승 추세", cls: "bg-[#eaf7ef] text-[#2d8f4e]" },
  down: { text: "하락 추세", cls: "bg-[#fff2ec] text-[#d94324]" },
  flat: { text: "보합", cls: "bg-[#f0f1f3] text-[#555]" },
  insufficient: { text: "표본 부족", cls: "bg-[#f0f1f3] text-[#777]" },
};

function TrendTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: Array<{ value: number; payload?: { label: string; orders: number } }>;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0];
  return (
    <div className="bg-white border border-[#E5E5EF] rounded-[8px] px-[8px] py-[4px] shadow-[0_2px_6px_rgba(31,151,211,0.12)] whitespace-nowrap">
      <div className="text-[#666] text-[9px]">{item.payload?.label}</div>
      <div className="text-[#1E1B39] text-[11px] font-bold">{formatKRW(item.value)}</div>
      <div className="text-[#787878] text-[9px]">{item.payload?.orders ?? 0}건</div>
    </div>
  );
}

interface AnalysisPageProps {
  storeId: string;
}

export default function PerformanceSimulatorPage({ storeId }: AnalysisPageProps) {
  const [period, setPeriod] = useState<RelativePeriod>("this_week");
  const [rankOrder, setRankOrder] = useState<"top" | "bottom">("top");

  const [trend, setTrend] = useState<SalesTrendOutput | null>(null);
  const [channels, setChannels] = useState<ChannelBreakdownOutput | null>(null);
  const [ranking, setRanking] = useState<ProductRankingOutput | null>(null);
  const [waste, setWaste] = useState<WasteSummaryOutput | null>(null);

  const [loading, setLoading] = useState(true);
  const [rankingLoading, setRankingLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadReports = useCallback(async () => {
    if (!storeId) return;
    setLoading(true);
    setError(null);
    try {
      const [trendRes, chanRes, rankRes, wasteRes] = await Promise.all([
        getSalesTrendReport(storeId, period),
        getChannelReport(storeId, period),
        getProductRankingReport(storeId, period, rankOrder, 5),
        getWasteReport(storeId, period, 5),
      ]);
      setTrend(trendRes);
      setChannels(chanRes);
      setRanking(rankRes);
      setWaste(wasteRes);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [storeId, period, rankOrder]);

  useEffect(() => {
    loadReports();
  }, [loadReports]);

  async function handleOrderToggle(nextOrder: "top" | "bottom") {
    if (nextOrder === rankOrder) return;
    setRankOrder(nextOrder);
    if (!storeId) return;
    setRankingLoading(true);
    try {
      const rankRes = await getProductRankingReport(storeId, period, nextOrder, 5);
      setRanking(rankRes);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setRankingLoading(false);
    }
  }

  const chartData = useMemo(
    () =>
      (trend?.days ?? []).map((d) => ({
        date: d.biz_date,
        label: formatShortDate(d.biz_date),
        sales: d.sales_amount,
        orders: d.order_count,
      })),
    [trend],
  );

  const totalSales = useMemo(
    () => (trend?.days ?? []).reduce((sum, d) => sum + d.sales_amount, 0),
    [trend],
  );
  const totalOrders = useMemo(
    () => (trend?.days ?? []).reduce((sum, d) => sum + d.order_count, 0),
    [trend],
  );

  return (
    <div
      data-screen="analysis"
      className="px-[15px] pt-[12px] pb-[28px] flex flex-col gap-[12px]"
    >
      {/* 상단 제목 + 기간 선택 */}
      <div className="bg-white border border-[#ebebeb] rounded-[20px] px-[16px] py-[14px] flex flex-col gap-[10px]">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-[#222] text-[15px] font-bold leading-[20px]">매출 · 운영 분석</h2>
            <p className="text-[#787878] text-[11px] mt-[2px]">
              {trend?.period?.label ? `조회 기간 ${trend.period.label}` : "실제 매장 실적 리포트"}
            </p>
          </div>
          <button
            type="button"
            onClick={loadReports}
            className="text-[11px] font-bold text-[#1f97d3] border border-[#d6eaf5] bg-[#f4fafe] rounded-[14px] px-[10px] py-[4px]"
          >
            새로고침
          </button>
        </div>

        <div className="grid grid-cols-4 gap-[6px]">
          {PERIODS.map((p) => {
            const active = p.value === period;
            return (
              <button
                key={p.value}
                type="button"
                onClick={() => setPeriod(p.value)}
                className={`h-[30px] rounded-[15px] text-[11px] font-bold transition-colors ${
                  active
                    ? "bg-[#38a9d7] text-white"
                    : "bg-[#f6f7f9] text-[#555] border border-[#e6e8eb]"
                }`}
              >
                {p.label}
              </button>
            );
          })}
        </div>
      </div>

      {error && (
        <ErrorCard message={`분석 데이터를 불러오지 못했습니다: ${error}`} onRetry={loadReports} />
      )}

      {loading && !trend ? (
        <>
          <div className="bg-white rounded-[20px] h-[230px] animate-pulse" />
          <div className="bg-white rounded-[20px] h-[190px] animate-pulse" />
          <div className="bg-white rounded-[20px] h-[220px] animate-pulse" />
        </>
      ) : (
        <>
          {/* 1. 매출 추이 카드 */}
          <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
            <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[10px]">
              <span className="text-[#555] text-[14px] font-bold">매출 추이</span>
              {trend && (
                <span
                  className={`text-[11px] font-bold px-[8px] py-[2px] rounded-full ${DIRECTION_LABEL[trend.direction].cls}`}
                >
                  {DIRECTION_LABEL[trend.direction].text}
                  {trend.change_pct !== null ? ` (${formatSignedPct(trend.change_pct)})` : ""}
                </span>
              )}
            </div>

            {chartData.length > 0 ? (
              <div className="px-[14px]">
                <ResponsiveContainer width="100%" height={145}>
                  <AreaChart data={chartData} margin={{ top: 10, right: 8, left: 8, bottom: 0 }}>
                    <defs>
                      <linearGradient id="analysisTrendGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#3aaedd" stopOpacity={0.35} />
                        <stop offset="95%" stopColor="#3aaedd" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#ececec" />
                    <XAxis
                      dataKey="label"
                      tick={{ fontSize: 10, fill: "#615e83" }}
                      tickLine={false}
                      axisLine={false}
                    />
                    <YAxis hide />
                    <Tooltip content={<TrendTooltip />} />
                    <Area
                      type="monotone"
                      dataKey="sales"
                      stroke="#3aaedd"
                      strokeWidth={2}
                      fill="url(#analysisTrendGrad)"
                      isAnimationActive={false}
                      dot={{ r: 2.5, fill: "#3aaedd" }}
                      activeDot={{ r: 4, fill: "#008EE0", stroke: "#fff", strokeWidth: 1.5 }}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="px-[20px] py-[24px] text-center text-[12px] text-[#888]">
                선택한 기간의 매출 추이 데이터가 없습니다.
              </div>
            )}

            <div className="mx-[16px] mt-[10px] bg-[#f6f7f9] rounded-[16px] grid grid-cols-3 py-[10px] px-[4px]">
              <div className="flex flex-col items-center gap-[2px]">
                <span className="text-[#787878] text-[10px]">기간 매출</span>
                <span className="text-[#222] text-[12px] font-bold">
                  {formatKRW(totalSales)}
                </span>
              </div>
              <div className="flex flex-col items-center gap-[2px] border-l border-r border-[#e5e7ea]">
                <span className="text-[#787878] text-[10px]">주문 건수</span>
                <span className="text-[#008EE0] text-[12px] font-bold">
                  {totalOrders.toLocaleString("ko-KR")}건
                </span>
              </div>
              <div className="flex flex-col items-center gap-[2px]">
                <span className="text-[#787878] text-[10px]">집계 일수</span>
                <span className="text-[#222] text-[12px] font-bold">
                  {trend ? `${trend.data_days}/${trend.expected_days}일` : "-"}
                </span>
              </div>
            </div>
          </div>

          {/* 2. 채널 비중 카드 */}
          <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
            <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[10px]">
              <span className="text-[#555] text-[14px] font-bold">채널 비중</span>
              <span className="text-[#787878] text-[11px]">
                총 {channels ? formatWon(channels.total_sales_amount) : "-"}
              </span>
            </div>

            <div className="px-[20px] flex flex-col gap-[12px]">
              {!channels || channels.status === "no_data" || channels.channels.length === 0 ? (
                <div className="py-[18px] text-center text-[12px] text-[#888]">
                  채널 매출 데이터가 없습니다.
                </div>
              ) : (
                channels.channels.map((ch) => {
                  const pct = Math.max(0, Math.min(100, ch.sales_share_pct ?? 0));
                  return (
                    <div key={ch.channel} className="flex flex-col gap-[5px]">
                      <div className="flex items-center justify-between text-[12px]">
                        <div className="flex items-center gap-[6px]">
                          <span className="font-bold text-[#222]">{ch.label}</span>
                          <span className="text-[#787878] text-[11px]">
                            {ch.order_count.toLocaleString("ko-KR")}건
                          </span>
                        </div>
                        <div className="flex items-center gap-[6px]">
                          <span className="font-bold text-[#222]">{formatWon(ch.sales_amount)}</span>
                          <span className="text-[#008EE0] font-bold text-[11px]">
                            {ch.sales_share_pct !== null ? `${ch.sales_share_pct.toFixed(1)}%` : "-"}
                          </span>
                        </div>
                      </div>
                      <div className="w-full h-[8px] rounded-full bg-[#ebedef] overflow-hidden">
                        <div
                          className="h-full rounded-full"
                          style={{ width: `${pct}%`, background: PROGRESS_GRADIENT }}
                        />
                      </div>
                      {ch.sales_change_pct !== null && (
                        <div className="text-right text-[10px] text-[#787878]">
                          직전 기간 대비{" "}
                          <span
                            className={
                              ch.sales_change_pct >= 0
                                ? "text-[#2d8f4e] font-bold"
                                : "text-[#d94324] font-bold"
                            }
                          >
                            {formatSignedPct(ch.sales_change_pct)}
                          </span>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* 3. 상품 판매 순위 카드 (상위/하위) */}
          <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
            <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[10px]">
              <span className="text-[#555] text-[14px] font-bold">상품 판매 순위</span>
              <div className="flex items-center gap-[4px] bg-[#f0f1f3] p-[3px] rounded-full">
                {(["top", "bottom"] as const).map((ord) => (
                  <button
                    key={ord}
                    type="button"
                    onClick={() => handleOrderToggle(ord)}
                    className={`px-[10px] py-[3px] rounded-full text-[11px] font-bold transition-colors ${
                      rankOrder === ord ? "bg-white text-[#008EE0] shadow-xs" : "text-[#666]"
                    }`}
                  >
                    {ord === "top" ? "상위" : "하위"}
                  </button>
                ))}
              </div>
            </div>

            <div className="px-[16px] flex flex-col gap-[8px]">
              {rankingLoading ? (
                <div className="h-[140px] bg-[#f6f7f9] rounded-[16px] animate-pulse" />
              ) : !ranking || ranking.status !== "ok" || ranking.items.length === 0 ? (
                <div className="py-[20px] text-center text-[12px] text-[#888]">
                  상품 판매 순위 데이터가 없습니다.
                </div>
              ) : (
                ranking.items.map((item) => (
                  <div
                    key={`${ranking.order}-${item.product_id}`}
                    className="flex items-center gap-[10px] bg-[#f6f7f9] rounded-[14px] px-[12px] py-[9px]"
                  >
                    <span
                      className={`w-[22px] h-[22px] rounded-full text-[11px] font-bold flex items-center justify-center shrink-0 ${
                        item.rank === 1
                          ? "bg-[#38a9d7] text-white"
                          : "bg-white text-[#555] border border-[#e2e5e8]"
                      }`}
                    >
                      {item.rank}
                    </span>
                    <ProductImage
                      name={item.name}
                      className="w-[34px] h-[34px] rounded-[10px] object-cover bg-white shrink-0"
                    />
                    <div className="flex-1 min-w-0">
                      <p className="text-[12px] font-bold text-[#222] truncate">{item.name}</p>
                      <p className="text-[10px] text-[#787878]">{item.category}</p>
                    </div>
                    <div className="text-right shrink-0">
                      <p className="text-[12px] font-bold text-[#222]">
                        {item.sold_qty.toLocaleString("ko-KR")}개
                      </p>
                      <p className="text-[10px] text-[#008EE0] font-medium">
                        {formatWon(item.sales_amount)}
                      </p>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* 4. 폐기 현황 카드 */}
          <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
            <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[10px]">
              <span className="text-[#555] text-[14px] font-bold">폐기 현황</span>
              {waste && waste.status === "ok" && waste.waste_rate_pct !== null && (
                <span className="text-[11px] font-bold px-[8px] py-[2px] rounded-full bg-[#fff2ec] text-[#d94324]">
                  폐기율 {waste.waste_rate_pct.toFixed(1)}%
                </span>
              )}
            </div>

            {!waste || waste.status === "no_data" ? (
              <div className="px-[20px] py-[18px] text-center text-[12px] text-[#888]">
                폐기 데이터가 없습니다.
              </div>
            ) : (
              <>
                <div className="mx-[16px] mb-[10px] bg-[#f6f7f9] rounded-[16px] grid grid-cols-3 py-[10px]">
                  <div className="flex flex-col items-center gap-[2px]">
                    <span className="text-[#787878] text-[10px]">총 폐기</span>
                    <span className="text-[#d94324] text-[13px] font-bold">
                      {waste.waste_qty.toLocaleString("ko-KR")}개
                    </span>
                  </div>
                  <div className="flex flex-col items-center gap-[2px] border-l border-r border-[#e5e7ea]">
                    <span className="text-[#787878] text-[10px]">기간 대비</span>
                    <span className="text-[#222] text-[13px] font-bold">
                      {formatSignedPct(waste.change_pct)}
                    </span>
                  </div>
                  <div className="flex flex-col items-center gap-[2px]">
                    <span className="text-[#787878] text-[10px]">총 판매</span>
                    <span className="text-[#222] text-[13px] font-bold">
                      {waste.sold_qty.toLocaleString("ko-KR")}개
                    </span>
                  </div>
                </div>

                <div className="px-[16px] flex flex-col gap-[8px]">
                  {waste.items.length === 0 ? (
                    <div className="py-[12px] text-center text-[12px] text-[#888]">
                      폐기 발생 품목이 없습니다.
                    </div>
                  ) : (
                    waste.items.map((row) => (
                      <div
                        key={row.product_id}
                        className="flex items-center justify-between gap-[10px] bg-[#fafafa] border border-[#efefef] rounded-[14px] px-[12px] py-[9px]"
                      >
                        <div className="flex items-center gap-[8px] min-w-0">
                          <ProductImage
                            name={row.name}
                            className="w-[32px] h-[32px] rounded-[10px] object-cover bg-white shrink-0"
                          />
                          <div className="min-w-0">
                            <p className="text-[12px] font-bold text-[#222] truncate">{row.name}</p>
                            <p className="text-[10px] text-[#787878]">
                              판매 {row.sold_qty}개 · {row.category}
                            </p>
                          </div>
                        </div>
                        <div className="text-right shrink-0">
                          <p className="text-[12px] font-bold text-[#d94324]">
                            폐기 {row.waste_qty}개
                          </p>
                          <p className="text-[10px] text-[#888]">
                            {row.waste_rate_pct !== null ? `${row.waste_rate_pct.toFixed(1)}%` : "-"}
                          </p>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}
