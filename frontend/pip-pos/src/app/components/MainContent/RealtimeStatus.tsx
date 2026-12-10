import { useState } from "react";
import { useConsole } from "../../ConsoleContext";
import { api } from "../../../lib/api";
import { useResource } from "../../../lib/useResource";
import {
  Card,
  Empty,
  Metric,
  num,
  ProductName,
  Result,
  riskLabel,
} from "../Common";
export default function RealtimeStatus() {
  const { data, store, page, navigate } = useConsole();
  const cover = useResource(store.id, () =>
    api.report(store.id, "inventory-cover"),
  );
  const [onlyRisk, setOnlyRisk] = useState(false);
  const { items } = data.inventory;
  const risk = items.filter((i) => i.at_risk);
  const visible = onlyRisk ? risk : items;
  const realtime = page === "realtime";
  const openAlerts = data.alerts.filter((a) => a.status === "OPEN");
  return (
    <div className="stack">
      <div className="metric-grid">
        <Metric label="재고 조회 품목" value={items.length + "종"} />
        <Metric label="소진 위험" value={risk.length + "종"} />
        <Metric
          label={realtime ? "미확인 알림" : "재입고 소요 시간"}
          value={
            realtime
              ? openAlerts.length + "건"
              : num(data.inventory.lead_time_hours) + "시간"
          }
        />
      </div>
      {realtime && (
        <div className="split">
          <Card title="소진 임박 품목" extra={<small>커버 시간순</small>}>
            {risk.length ? (
              [...risk]
                .sort(
                  (a, b) =>
                    (a.hours_of_cover ?? Infinity) -
                    (b.hours_of_cover ?? Infinity),
                )
                .map((i) => (
                  <div key={i.product_id} className="line">
                    <ProductName name={i.product_name} />
                    <b>{num(i.hours_of_cover)}시간</b>
                  </div>
                ))
            ) : (
              <Empty>소진 임박 품목이 없습니다.</Empty>
            )}
          </Card>
          <Card
            title="미확인 알림"
            extra={
              <button className="btn" onClick={() => navigate("alerts")}>
                알림 보기
              </button>
            }
          >
            {openAlerts.length ? (
              openAlerts.slice(0, 3).map((a) => (
                <div className="list-row" key={a.id}>
                  <b>{a.title}</b>
                  <small>{a.message}</small>
                </div>
              ))
            ) : (
              <Empty>미확인 알림이 없습니다.</Empty>
            )}
          </Card>
        </div>
      )}
      <Result state={cover}>
        {(report) => (
          <Card
            title={realtime ? "재고 커버 현황" : "품목별 재고"}
            extra={
              <button
                className="btn primary"
                onClick={() => navigate("orders")}
              >
                발주 화면으로
              </button>
            }
          >
            <div className="controls">
              <label>
                <input
                  type="checkbox"
                  checked={onlyRisk}
                  onChange={(e) => setOnlyRisk(e.target.checked)}
                />{" "}
                소진 위험만 보기
              </label>
              <small>최근 판매 속도 기준 · {report.as_of}</small>
            </div>
            {visible.length ? (
              <table>
                <thead>
                  <tr>
                    <th>품목</th>
                    <th>현재고</th>
                    <th>커버 시간</th>
                    <th>위험 등급</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((i) => {
                    const level = report.items.find(
                      (row) => row.product_id === i.product_id,
                    )?.risk;
                    return (
                      <tr key={i.product_id}>
                        <td>
                          <ProductName name={i.product_name} />
                        </td>
                        <td>{num(i.on_hand_qty)}개</td>
                        <td>
                          {i.hours_of_cover == null
                            ? "산정 자료 없음"
                            : num(i.hours_of_cover) + "시간"}
                        </td>
                        <td>
                          <span
                            className={"pill " + (i.at_risk ? "amber" : "")}
                          >
                            {level ? riskLabel(level) : "평가 제외"}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : (
              <Empty>조건에 맞는 재고 품목이 없습니다.</Empty>
            )}
          </Card>
        )}
      </Result>
    </div>
  );
}
