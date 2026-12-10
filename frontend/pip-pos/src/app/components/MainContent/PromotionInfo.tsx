import { useState } from "react";
import { api } from "../../../lib/api";
import { useResource } from "../../../lib/useResource";
import { useConsole } from "../../ConsoleContext";
import { Card, Empty, Metric, num, pct, Result } from "../Common";

function Holiday({ name }: { name: string }) {
  const { store } = useConsole();
  const report = useResource(name, () =>
    api.report(store.id, "holiday-comparison", { period_name: name }),
  );
  return (
    <Result state={report}>
      {(data) =>
        data.status === "ok" ? (
          <>
            <p className="muted">
              {data.holiday?.start} ~ {data.holiday?.end} · 비교 기간{" "}
              {data.baseline?.start} ~ {data.baseline?.end}
            </p>
            <div className="metric-grid">
              <Metric
                label="명절 일평균 판매"
                value={num(data.holiday_daily_avg_qty) + "개"}
              />
              <Metric
                label="비교 기간 일평균"
                value={num(data.baseline_daily_avg_qty) + "개"}
              />
              <Metric label="증감률" value={pct(data.change_pct)} />
            </div>
          </>
        ) : (
          <Empty>비교 가능한 판매 기록이 없습니다.</Empty>
        )
      }
    </Result>
  );
}
export default function PromotionInfo() {
  const events = useResource("events", api.events);
  const {
    data: { overview },
  } = useConsole();
  const [selection, setSelection] = useState("");
  return (
    <div className="stack">
      <Card
        title="최근 14일 프로모션"
        extra={
          <small>
            {overview.start_date} ~ {overview.end_date}
          </small>
        }
      >
        {overview.promotions.length ? (
          overview.promotions.map((p) => (
            <div className="line" key={p.name + p.start_date}>
              <strong>{p.name}</strong>
              <span>
                {p.start_date} ~ {p.end_date}
              </span>
            </div>
          ))
        ) : (
          <Empty>기간 중 프로모션이 없습니다.</Empty>
        )}
      </Card>
      <Result state={events}>
        {(rows) => {
          const holidays = rows.filter((i) => i.kind === "holiday");
          const name = selection || holidays.at(-1)?.name;
          return (
            <>
              <Card title="행사·명절 일정">
                {rows.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>행사명</th>
                        <th>구분</th>
                        <th>기간</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((p) => (
                        <tr key={p.id}>
                          <td>{p.name}</td>
                          <td>
                            <span className="pill">
                              {p.kind === "holiday" ? "명절" : "프로모션"}
                            </span>
                          </td>
                          <td>
                            {p.start_date} ~ {p.end_date}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <Empty>등록된 일정이 없습니다.</Empty>
                )}
              </Card>
              <Card
                title="명절 판매 비교"
                extra={
                  name && (
                    <select
                      aria-label="비교할 명절"
                      value={name}
                      onChange={(e) => setSelection(e.target.value)}
                    >
                      {[...new Set(holidays.map((h) => h.name))].map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </select>
                  )
                }
              >
                {name ? (
                  <Holiday name={name} />
                ) : (
                  <Empty>등록된 명절이 없습니다.</Empty>
                )}
              </Card>
            </>
          );
        }}
      </Result>
    </div>
  );
}
