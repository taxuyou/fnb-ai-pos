import { useId } from "react";
import {
  AreaChart,
  Area,
  ResponsiveContainer,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from "recharts";
import { Empty, won } from "./Common";
export default function SalesAreaChart({
  data,
}: {
  data: { date: string; sales_amount: number }[];
}) {
  const id = useId().replace(/:/g, "");
  if (!data.length) return <Empty>조회 기간의 매출이 없습니다.</Empty>;
  return (
    <div style={{ height: 124, minWidth: 0 }} aria-label="일별 매출 차트">
      <ResponsiveContainer
        width="100%"
        height="100%"
        minWidth={0}
        initialDimension={{ width: 260, height: 124 }}
      >
        <AreaChart
          data={data}
          margin={{ top: 9, right: 12, left: 2, bottom: 0 }}
        >
          <defs>
            <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#3bb1e1" stopOpacity={0.35} />
              <stop offset="100%" stopColor="#3bb1e1" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="#eaeef2" />
          <XAxis
            dataKey="date"
            tickFormatter={(s) => String(s).slice(5)}
            tick={{ fontSize: 9 }}
            axisLine={false}
            tickLine={false}
            minTickGap={14}
          />
          <YAxis
            tickFormatter={(v) => String(v / 10000)}
            tick={{ fontSize: 9 }}
            width={30}
            axisLine={false}
            tickLine={false}
          />
          <Tooltip
            formatter={(v) => [won(Number(v)), "매출"]}
            contentStyle={{ fontSize: 11, borderRadius: 9 }}
          />
          <Area
            type="monotone"
            dataKey="sales_amount"
            fill={`url(#${id})`}
            stroke="#3bb1e1"
            strokeWidth={2}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
