import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { Action, PatchPlan } from "../../types";
import { useConsole } from "../ConsoleContext";
import { num, Problem, riskLabel, signed, useAction, won } from "./Common";

function Diff({ plan }: { plan: PatchPlan }) {
  return (
    <>
      <strong>초안 변경 제안</strong>
      <small>
        초안 {plan.draft_id.slice(0, 8)} · v{plan.expected_version}
      </small>
      <table>
        <thead>
          <tr>
            <th>품목</th>
            <th>이전</th>
            <th>변경</th>
            <th>증감</th>
          </tr>
        </thead>
        <tbody>
          {plan.changes.map((c) => (
            <tr key={c.product_id}>
              <td>{c.name}</td>
              <td>{c.before}</td>
              <td>{c.after === 0 ? "0 (제외)" : c.after}</td>
              <td>{signed(c.delta)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        총 수량 {num(plan.before_total_quantity)} →{" "}
        {num(plan.after_total_quantity)}개 ({signed(plan.quantity_delta)})
      </p>
      <p>
        총 금액 {won(plan.before_total_amount)} → {won(plan.after_total_amount)}{" "}
        ({signed(plan.amount_delta)}원)
      </p>
      <p>
        예상 위험 {riskLabel(plan.risk_before.level)} →{" "}
        {riskLabel(plan.risk_after.level)}
      </p>
      <small>{plan.risk_after.summary}</small>
      {plan.risk_after.items.map((i) => (
        <small key={i.name + i.risk_type}>
          {i.name} · {i.message}
        </small>
      ))}
    </>
  );
}

export default function ChatAction({ action }: { action: Action }) {
  const { draft, store, adopt, navigate, data, openDraft } = useConsole();
  const request = useAction();
  const [applied, setApplied] = useState("");
  const [conflict, setConflict] = useState("");
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (applied || conflict) card.current?.scrollIntoView({ block: "nearest" });
  }, [applied, conflict]);
  if (
    action.type === "open_order_options" ||
    action.type === "open_order_draft"
  ) {
    return (
      <>
        <button
          data-action={action.type}
          className="chat-cta"
          disabled={request.busy}
          onClick={() =>
            request.run(async () => {
              if (action.type === "open_order_draft" && action.draft_order_id)
                await openDraft(action.draft_order_id);
              else {
                if (action.type === "open_order_options") adopt(null);
                navigate("orders");
              }
            })
          }
        >
          {action.label}
        </button>
        {request.error && <Problem error={request.error} />}
      </>
    );
  }
  if (action.type !== "apply_draft_patch" && action.type !== "create_draft")
    return null;
  const patch = action.type === "apply_draft_patch";
  const different = patch && draft?.draft_order_id !== action.draft_id;
  async function apply() {
    if (action.type === "create_draft") {
      const created = await api.create(store.id, {
        ...(action.reference_date
          ? { reference_date: action.reference_date }
          : { option_id: action.option_id }),
        quantities: action.quantities,
      });
      adopt(created);
      setApplied("초안 생성됨 · v" + created.version);
      navigate("orders");
    } else if (
      action.type === "apply_draft_patch" &&
      draft?.draft_order_id === action.draft_id
    ) {
      try {
        const latest = await api.patch(
          action.draft_id,
          action.quantities,
          action.expected_version,
        );
        adopt(latest, action.draft_id);
        setApplied("적용됨 · v" + latest.version);
        navigate("orders");
      } catch (error) {
        if (
          !(
            error instanceof ApiError &&
            error.status === 409 &&
            error.code === "version_conflict"
          )
        )
          throw error;
        setConflict(
          "409 · version_conflict · 초안이 그 사이 바뀌었습니다(현재 v" +
            error.currentVersion +
            ").",
        );
        const latest = await api.draft(action.draft_id);
        adopt(latest, action.draft_id);
        setConflict(
          "409 · version_conflict · 초안이 그 사이 바뀌었습니다(현재 v" +
            latest.version +
            "). 최신 초안을 다시 불러왔습니다. 변경을 다시 요청해 주세요.",
        );
      }
    }
  }
  return (
    <div
      ref={card}
      className="chat-card"
      data-diff-card={patch ? "" : undefined}
      data-proposal-card={patch ? undefined : ""}
      data-draft-id={patch ? action.draft_id : undefined}
      data-expected-version={patch ? action.expected_version : undefined}
    >
      {patch ? (
        <Diff plan={action} />
      ) : (
        <>
          <strong>발주안 제안</strong>
          {action.reference_date && (
            <small>기준일 {action.reference_date}</small>
          )}
          {Object.entries(action.quantities ?? {}).map(([id, qty]) => (
            <div key={id} className="line">
              <span>{data.products.find((p) => p.id === id)?.name ?? id}</span>
              <b>{qty}개</b>
            </div>
          ))}
          <small>누르기 전에는 주문이 만들어지지 않습니다.</small>
        </>
      )}
      {different && !applied && <p>이 제안은 다른 초안에 대한 것입니다.</p>}
      {conflict && (
        <p className="pos-error" data-version-conflict>
          {conflict}
        </p>
      )}
      {request.error && (
        <Problem
          error={request.error}
          retry={
            conflict && patch
              ? () => request.run(() => openDraft(action.draft_id))
              : undefined
          }
        />
      )}
      <button
        className="chat-cta"
        data-action={action.type}
        disabled={request.busy || different || !!applied || !!conflict}
        onClick={() => request.run(apply)}
      >
        {applied || (patch ? "이 변경 적용" : "이 안으로 초안 만들기")}
      </button>
    </div>
  );
}
