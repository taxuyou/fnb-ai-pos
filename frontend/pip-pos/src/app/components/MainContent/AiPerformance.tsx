import { useState } from "react";
import { api } from "../../../lib/api";
import { useResource } from "../../../lib/useResource";
import { useConsole } from "../../ConsoleContext";
import {
  Card,
  Empty,
  Metric,
  num,
  pct,
  ProductName,
  Result,
  won,
} from "../Common";
import SalesAreaChart from "../SalesAreaChart";
const periods = {
  today: "최근 영업일",
  yesterday: "전일",
  this_week: "이번 주",
  last_week: "지난주",
  this_month: "이번 달",
  last_month: "지난달",
};
export default function AiPerformance() {
  const { store } = useConsole();
  const [period, setPeriod] = useState("this_week");
  const report = useResource(store.id + period, async () => {
    const p = { relative_period: period };
    const [comparison, trend, top, bottom, channels, waste] = await Promise.all(
      [
        api.report(store.id, "sales-comparison", p),
        api.report(store.id, "sales-trend", p),
        api.report(store.id, "product-ranking", { ...p, order: "top" }),
        api.report(store.id, "product-ranking", { ...p, order: "bottom" }),
        api.report(store.id, "channels", p),
        api.report(store.id, "waste", p),
      ],
    );
    return { comparison, trend, top, bottom, channels, waste };
  });
  return (
    <div className="stack">
      <div className="section-heading">
        <h2>매출·상품 성과</h2>
        <select
          aria-label="분석 기간"
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
        >
          {Object.entries(periods).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <Result state={report}>
        {({ comparison, trend, top, bottom, channels, waste }) => (
          <>
            {comparison.current ? (
              <div className="metric-grid">
                <Metric
                  label="매출"
                  value={won(comparison.current.sales_amount)}
                  note={
                    (comparison.previous_period?.label ?? "비교 기간") +
                    " 대비 " +
                    pct(comparison.change_pct)
                  }
                />
                <Metric
                  label="고객 주문"
                  value={num(comparison.current.order_count) + "건"}
                />
                <Metric
                  label="평균 주문 금액"
                  value={won(comparison.current.avg_ticket)}
                />
              </div>
            ) : (
              <Empty>기간에 해당하는 매출이 없습니다.</Empty>
            )}
            <Card
              title="일별 매출 추이"
              extra={
                <small>
                  {comparison.period?.start} ~ {comparison.period?.end} · 만원
                </small>
              }
            >
              <SalesAreaChart
                data={trend.days.map((d) => ({
                  date: d.biz_date,
                  sales_amount: d.sales_amount,
                }))}
              />
            </Card>
            <div className="split">
              {[
                { title: "판매 상위", list: top },
                { title: "판매 하위", list: bottom },
              ].map(({ title, list }) => {
                return (
                  <Card key={title} title={title}>
                    {list.items.length ? (
                      list.items.map((item) => (
                        <div className="line" key={item.name}>
                          <small>{item.rank}</small>
                          <ProductName name={item.name} />
                          <b>{num(item.sold_qty)}개</b>
                        </div>
                      ))
                    ) : (
                      <Empty>판매 기록이 없습니다.</Empty>
                    )}
                  </Card>
                );
              })}
            </div>
            <Card title="채널별 매출">
              {channels.channels.length ? (
                <table>
                  <thead>
                    <tr>
                      <th>채널</th>
                      <th>주문</th>
                      <th>매출</th>
                      <th>매출 비중</th>
                    </tr>
                  </thead>
                  <tbody>
                    {channels.channels.map((c) => (
                      <tr key={c.label}>
                        <td>{c.label}</td>
                        <td>{num(c.order_count)}건</td>
                        <td>{won(c.sales_amount)}</td>
                        <td>{num(c.sales_share_pct)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty>채널별 집계가 없습니다.</Empty>
              )}
            </Card>
            <Card
              title="폐기 현황"
              extra={
                waste.status === "ok" && (
                  <small>
                    합계 {num(waste.waste_qty)}개 · 폐기율{" "}
                    {num(waste.waste_rate_pct)}%
                  </small>
                )
              }
            >
              {waste.items.length ? (
                waste.items.map((i) => (
                  <div className="line" key={i.name}>
                    <ProductName name={i.name} />
                    <b>{num(i.waste_qty)}개</b>
                  </div>
                ))
              ) : (
                <Empty>폐기 기록이 없습니다.</Empty>
              )}
            </Card>
          </>
        )}
      </Result>
    </div>
  );
}
