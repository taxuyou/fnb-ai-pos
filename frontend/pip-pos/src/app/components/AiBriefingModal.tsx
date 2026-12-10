import { useEffect, useRef } from "react";
import { useConsole } from "../ConsoleContext";
import { pct, won } from "./Common";
export default function AiBriefingModal({ close }: { close: () => void }) {
  const { store, data } = useConsole();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const risk = data.inventory.items.filter((i) => i.at_risk);
  return (
    <dialog
      ref={dialog}
      className="briefing"
      onCancel={close}
      aria-labelledby="brief-title"
    >
      <div className="card-heading">
        <h2 id="brief-title">AI 브리핑</h2>
        <button className="btn" onClick={close}>
          닫기
        </button>
      </div>
      <p className="muted">
        {store.name} · 최근 영업일 {data.summary.biz_date}
      </p>
      <ul>
        <li>
          매출 {won(data.summary.sales_amount)} · 전주 같은 요일 대비{" "}
          {pct(data.summary.sales_change_vs_last_week_pct)}
        </li>
        <li>
          소진 위험 {risk.length}품목
          {risk.length > 0 &&
            " · " + risk.map((i) => i.product_name).join(", ")}
        </li>
        <li>
          미확인 알림 {data.alerts.filter((a) => a.status === "OPEN").length}건
        </li>
        <li>
          열린 발주 초안{" "}
          {data.orders.filter((o) => o.status !== "CONFIRMED").length}건
        </li>
      </ul>
    </dialog>
  );
}
