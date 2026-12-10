import { useState } from "react";
import { useConsole } from "../../ConsoleContext";
import { api } from "../../../lib/api";
import { Card, Empty, Problem, useAction } from "../Common";
export default function AlarmSettings() {
  const { store, data, reloadAlerts, notify } = useConsole();
  const [filter, setFilter] = useState("all");
  const action = useAction();
  const rows = data.alerts.filter(
    (a) => filter === "all" || a.status === filter,
  );
  return (
    <Card
      title="점포 알림"
      extra={
        <button
          className="btn primary"
          disabled={action.busy}
          onClick={() =>
            action.run(async () => {
              const result = await api.scan(store.id);
              reloadAlerts();
              notify("점검 완료 · 새 알림 " + result.created.length + "건");
            })
          }
        >
          알림 점검
        </button>
      }
    >
      <div className="tabs">
        {Object.entries({
          all: "전체",
          OPEN: "미확인",
          ACKNOWLEDGED: "확인 완료",
        }).map(([key, label]) => (
          <button
            key={key}
            aria-pressed={filter === key}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>
      {action.error && <Problem error={action.error} />}
      {rows.length ? (
        rows.map((a) => (
          <article className="alert-row" key={a.id}>
            <div className="line">
              <strong>{a.title}</strong>
              <span className={"pill " + (a.status === "OPEN" ? "amber" : "")}>
                {a.status === "OPEN" ? "미확인" : "확인 완료"}
              </span>
            </div>
            <p>{a.message}</p>
            <div className="line">
              <small>{a.created_at?.replace("T", " ").slice(0, 16)}</small>
              {a.status === "OPEN" && (
                <button
                  className="btn"
                  disabled={action.busy}
                  onClick={() =>
                    action.run(async () => {
                      await api.ack(a.id);
                      reloadAlerts();
                      notify("알림을 확인했습니다.");
                    })
                  }
                >
                  확인
                </button>
              )}
            </div>
          </article>
        ))
      ) : (
        <Empty>표시할 알림이 없습니다.</Empty>
      )}
    </Card>
  );
}
