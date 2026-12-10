import { useState } from "react";
import { useConsole } from "../../ConsoleContext";
import { Card, Empty, Problem, statusLabel, useAction, won } from "../Common";
import AiOrder, { DraftEditor } from "./AiOrder";
import ManualOrder from "./ManualOrder";
export default function OrderManagement() {
  const { data, draft, openDraft, adopt } = useConsole();
  const [manual, setManual] = useState(false);
  const recent = useAction();
  const step = !draft ? 0 : draft.status === "DRAFT" ? 1 : 2;
  return (
    <div className="stack">
      <div className="order-steps">
        {["추천안 선택", "수량 수정", "위험 점검·확정"].map((label, i) => (
          <span className={step === i ? "current" : ""} key={label}>
            <b>{i + 1}</b>
            {label}
          </span>
        ))}
      </div>
      {draft ? (
        <DraftEditor
          key={draft.draft_order_id}
          draft={draft}
          newOrder={() => {
            adopt(null);
            setManual(false);
          }}
        />
      ) : (
        <>
          <div className="tabs">
            <button aria-pressed={!manual} onClick={() => setManual(false)}>
              실적 기반 발주 추천
            </button>
            <button aria-pressed={manual} onClick={() => setManual(true)}>
              수동 발주
            </button>
          </div>
          {manual ? <ManualOrder /> : <AiOrder />}
        </>
      )}
      <Card
        title="최근 발주"
        extra={<span className="pill">{data.orders.length}건</span>}
      >
        {recent.error && <Problem error={recent.error} />}
        {data.orders.length ? (
          <table aria-label="최근 발주">
            <thead>
              <tr>
                <th>발주안</th>
                <th>수량</th>
                <th>금액</th>
                <th>상태</th>
              </tr>
            </thead>
            <tbody>
              {data.orders.map((o) => (
                <tr key={o.draft_order_id} data-order-id={o.draft_order_id}>
                  <td>
                    <button
                      className="text-btn"
                      disabled={recent.busy}
                      onClick={() =>
                        recent.run(() => openDraft(o.draft_order_id))
                      }
                    >
                      {o.option_label ?? "수동 발주"}
                      <small>{o.draft_order_id.slice(0, 8)}</small>
                    </button>
                  </td>
                  <td>{o.total_quantity}개</td>
                  <td>{won(o.total_amount)}</td>
                  <td>
                    <span className="pill">{statusLabel(o.status)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>최근 발주가 없습니다.</Empty>
        )}
      </Card>
    </div>
  );
}
