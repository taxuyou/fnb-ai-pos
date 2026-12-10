import { useConsole } from "../ConsoleContext";
import {
  Card,
  Empty,
  Metric,
  num,
  pct,
  ProductName,
  statusLabel,
  won,
  useAction,
  Problem,
} from "./Common";
import SalesAreaChart from "./SalesAreaChart";
import taskIcon from "../../assets/ico-action-title.svg";
import eventIcon from "../../assets/ico-event-title.svg";
import orderIcon from "../../assets/ico-order-title.svg";
import salesIcon from "../../assets/ico-sales-title.svg";
import star from "../../assets/top_star.svg";
export default function OverviewStats({
  onBriefing,
}: {
  onBriefing: () => void;
}) {
  const { data, navigate, openDraft } = useConsole();
  const action = useAction();
  const { summary, overview } = data;
  const risk = data.inventory.items.filter((i) => i.at_risk);
  const alerts = data.alerts.filter((a) => a.status === "OPEN");
  const drafts = data.orders.filter((o) => o.status !== "CONFIRMED");
  return (
    <div className="stack">
      <button className="insight" onClick={onBriefing}>
        <img src={star} alt="" />
        <b>
          PIP AI <span>매장 운영 브리핑</span>
        </b>
        <p>
          최근 영업일 매출은 <strong>{won(summary.sales_amount)}</strong>입니다.
          <br />
          전주 같은 요일 대비 {pct(summary.sales_change_vs_last_week_pct)}
          입니다.
        </p>
        <div>
          <span>소진 위험 {risk.length}품목</span>
          <span>미확인 알림 {alerts.length}건</span>
          <strong>브리핑 보기 ›</strong>
        </div>
      </button>
      <div className="metric-grid">
        <Metric
          label="최근 영업일 매출"
          value={won(summary.sales_amount)}
          note={summary.biz_date}
        />
        <Metric
          label="고객 주문"
          value={num(summary.order_count) + "건"}
          note={"전주 대비 " + pct(summary.order_count_change_vs_last_week_pct)}
        />
        <Metric
          label="열린 발주 초안"
          value={drafts.length + "건"}
          note="위험 점검·확정 대기"
        />
      </div>
      <div className="split">
        <Card icon={taskIcon} title="오늘의 할 일">
          {risk.length > 0 && (
            <button className="task-row" onClick={() => navigate("orders")}>
              <b>소진 위험 품목 발주</b>
              <span>{risk.length}품목 ›</span>
            </button>
          )}
          {alerts.length > 0 && (
            <button className="task-row" onClick={() => navigate("alerts")}>
              <b>알림 확인</b>
              <span>{alerts.length}건 ›</span>
            </button>
          )}
          {drafts.map((o) => (
            <button
              className="task-row"
              key={o.draft_order_id}
              disabled={action.busy}
              onClick={() => action.run(() => openDraft(o.draft_order_id))}
            >
              <b>{o.option_label ?? "수동 발주"} 초안</b>
              <span>v{o.version} ›</span>
            </button>
          ))}
          {!risk.length && !alerts.length && !drafts.length && (
            <Empty>확인할 일이 없습니다.</Empty>
          )}
          {action.error && <Problem error={action.error} />}
        </Card>
        <Card icon={eventIcon} title="프로모션 일정">
          {overview.promotions.length ? (
            overview.promotions.map((p) => (
              <div className="list-row" key={p.name + p.start_date}>
                <b>{p.name}</b>
                <small>
                  {p.start_date} ~ {p.end_date}
                </small>
              </div>
            ))
          ) : (
            <Empty>조회 기간에 행사가 없습니다.</Empty>
          )}
        </Card>
      </div>
      <div className="split">
        <Card icon={orderIcon} title="최근 발주">
          {data.orders.length ? (
            data.orders.slice(0, 4).map((o) => (
              <button
                className="task-row"
                key={o.draft_order_id}
                onClick={() => action.run(() => openDraft(o.draft_order_id))}
              >
                <span>
                  {o.option_label ?? "수동 발주"} · {o.total_quantity}개
                </span>
                <b>{statusLabel(o.status)}</b>
              </button>
            ))
          ) : (
            <Empty>최근 발주가 없습니다.</Empty>
          )}
        </Card>
        <Card
          icon={salesIcon}
          title="최근 14일 일별 매출"
          extra={<small>만원</small>}
        >
          <SalesAreaChart data={overview.series} />
        </Card>
      </div>
      <Card title="판매 상위 품목">
        {overview.top_products.length ? (
          overview.top_products.map((p) => (
            <div className="line" key={p.name}>
              <ProductName name={p.name} />
              <b>{num(p.quantity)}개</b>
            </div>
          ))
        ) : (
          <Empty>판매 기록이 없습니다.</Empty>
        )}
      </Card>
    </div>
  );
}
