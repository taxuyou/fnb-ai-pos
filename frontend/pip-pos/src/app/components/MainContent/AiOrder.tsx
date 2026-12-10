import { useEffect, useRef, useState } from "react";
import type { Draft, Line } from "../../../types";
import { api, ApiError } from "../../../lib/api";
import { useResource } from "../../../lib/useResource";
import { useConsole } from "../../ConsoleContext";
import {
  Card,
  Empty,
  num,
  Problem,
  ProductName,
  Result,
  riskLabel,
  statusLabel,
  useAction,
  won,
} from "../Common";

export default function AiOrder() {
  const { store, adopt } = useConsole();
  const plans = useResource(store.id, () => api.options(store.id));
  const [selected, setSelected] = useState("");
  const action = useAction();
  return (
    <Result state={plans}>
      {(data) => {
        const option = data.options.find((o) => o.option_id === selected);
        return (
          <Card
            title="같은 요일 판매 실적 추천안"
            extra={<small>발주 기준일 {data.target_date}</small>}
          >
            {data.options.length ? (
              <div className="option-grid">
                {data.options.map((o) => (
                  <button
                    className="option-card"
                    key={o.option_id}
                    data-order-option={o.option_id}
                    aria-pressed={selected === o.option_id}
                    onClick={() => setSelected(o.option_id)}
                  >
                    <b>{o.label}</b>
                    <small>{o.reference_date}</small>
                    <strong>{num(o.total_quantity)}개</strong>
                    <span>{won(o.total_amount)}</span>
                  </button>
                ))}
              </div>
            ) : (
              <Empty>추천할 실적이 없습니다.</Empty>
            )}
            {option && (
              <div className="option-detail">
                <b>{option.label}</b>
                <p>
                  {option.items.length}품목 ·{" "}
                  {option.notes.join(" · ") ||
                    "같은 요일에 판매된 수량을 기준으로 합니다."}
                </p>
              </div>
            )}
            {action.error && <Problem error={action.error} />}
            <div className="actions">
              <button
                className="btn primary"
                disabled={!option || action.busy}
                data-action="create_draft"
                onClick={() =>
                  option &&
                  action.run(async () =>
                    adopt(
                      await api.create(store.id, {
                        option_id: option.option_id,
                      }),
                    ),
                  )
                }
              >
                초안 만들기
              </button>
            </div>
          </Card>
        );
      }}
    </Result>
  );
}

function Quantity({
  item,
  busy,
  commit,
  markDirty,
}: {
  item: Line;
  busy: boolean;
  commit: (q: number) => void;
  markDirty: (id: string | null) => void;
}) {
  const [value, setValue] = useState(String(item.quantity));
  const number = Number(value);
  const dirty = value !== "" && number !== item.quantity;
  const valid =
    value !== "" && Number.isInteger(number) && number >= 0 && number <= 10000;
  const timer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => {
    setValue(String(item.quantity));
    return () => clearTimeout(timer.current);
  }, [item]);
  function submit() {
    clearTimeout(timer.current);
    if (dirty && valid && !busy) commit(number);
  }
  function change(text: string) {
    clearTimeout(timer.current);
    setValue(text);
    const quantity = Number(text);
    const changed = text !== "" && quantity !== item.quantity;
    markDirty(text === "" || changed ? item.product_id : null);
    if (
      changed &&
      Number.isInteger(quantity) &&
      quantity >= 0 &&
      quantity <= 10000
    ) {
      timer.current = setTimeout(() => commit(quantity), 400);
    }
  }
  return (
    <div className="stepper">
      <button
        type="button"
        aria-label={item.product_name + " 수량 줄이기"}
        disabled={busy || !valid || number === 0}
        onClick={() => commit(number - 1)}
      >
        −
      </button>
      <input
        type="number"
        min={0}
        max={10000}
        step={1}
        data-product={item.product_id}
        aria-label={item.product_name + " 수량"}
        value={value}
        disabled={busy}
        onChange={(e) => change(e.target.value)}
        onBlur={() => {
          if (!valid) {
            setValue(String(item.quantity));
            markDirty(null);
          } else submit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
      />
      <button
        type="button"
        aria-label={item.product_name + " 수량 늘리기"}
        disabled={busy || !valid || number >= 10000}
        onClick={() => commit(number + 1)}
      >
        +
      </button>
    </div>
  );
}

export function DraftEditor({
  draft,
  newOrder,
}: {
  draft: Draft;
  newOrder: () => void;
}) {
  const { adopt, notify } = useConsole();
  const action = useAction();
  const [conflict, setConflict] = useState("");
  const [duplicate, setDuplicate] = useState("");
  const [dirty, setDirty] = useState<string | null>(null);
  const [repeat, setRepeat] = useState(false);
  const allowed = draft.workflow.allowed_actions;
  const id = draft.draft_order_id;
  useEffect(() => {
    setDirty(null);
    const guard = draft.workflow.duplicate_guard;
    setRepeat(guard.active && draft.status === "CONFIRMED");
    const timer = setTimeout(
      () => setRepeat(false),
      guard.remaining_seconds * 1000,
    );
    return () => clearTimeout(timer);
  }, [draft]);
  async function edit(product: string, quantity: number) {
    setConflict("");
    setDuplicate("");
    try {
      adopt(await api.patch(id, { [product]: quantity }, draft.version), id);
    } catch (error) {
      if (!(error instanceof ApiError && error.code === "version_conflict"))
        throw error;
      setConflict(
        "409 · version_conflict · 초안이 그 사이 바뀌었습니다. 현재 v" +
          error.currentVersion +
          "입니다.",
      );
      adopt(await api.draft(id), id);
      setConflict(
        "409 · version_conflict · 초안이 그 사이 바뀌었습니다(현재 v" +
          error.currentVersion +
          "). 최신 초안을 다시 불러왔습니다. 변경을 다시 요청해 주세요.",
      );
    }
  }
  async function confirm() {
    const result = await api.confirm(id);
    adopt(result.order, id);
    setDuplicate(result.result === "DUPLICATE" ? result.message : "");
    notify(result.message);
  }
  return (
    <section
      data-draft-id={id}
      data-draft-version={draft.version}
      data-draft-status={draft.status}
      className="stack"
    >
      <Card
        title={draft.option_label ?? "직접 구성한 발주안"}
        extra={
          <button className="btn" onClick={newOrder} disabled={action.busy}>
            새 발주
          </button>
        }
      >
        <div className="line">
          <span className="pill">
            {statusLabel(draft.status)} · v{draft.version}
          </span>
          <small>초안 {id.slice(0, 8)}</small>
        </div>
        <div className="draft-totals">
          <span>
            총 수량 <b>{num(draft.total_quantity)}개</b>
          </span>
          <span>
            발주 금액 <b>{won(draft.total_amount)}</b>
          </span>
        </div>
        {conflict && (
          <p className="pos-error" data-version-conflict>
            {conflict}
          </p>
        )}
        {duplicate && (
          <p className="info" data-duplicate-banner>
            {duplicate}
          </p>
        )}
        {action.error && (
          <Problem
            error={action.error}
            retry={() => action.run(async () => adopt(await api.draft(id), id))}
          />
        )}
        <div className="draft-lines scrolled">
          <table>
            <thead>
              <tr>
                <th>품목</th>
                <th>단가</th>
                <th>발주 수량</th>
              </tr>
            </thead>
            <tbody>
              {draft.items.map((item) => (
                <tr key={item.product_id}>
                  <td>
                    <ProductName name={item.product_name} />
                  </td>
                  <td>{won(item.unit_price)}</td>
                  <td>
                    {allowed.includes("edit") ? (
                      <Quantity
                        key={draft.version}
                        item={item}
                        busy={action.busy}
                        markDirty={setDirty}
                        commit={(q) =>
                          action.run(() => edit(item.product_id, q))
                        }
                      />
                    ) : (
                      num(item.quantity) + "개"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!draft.risk && (
          <p className="info">수량을 확인한 뒤 위험 점검을 진행해 주세요.</p>
        )}
        {draft.risk && (
          <div className="risk-box">
            <b>위험 등급 · {riskLabel(draft.risk.level)}</b>
            <p>{draft.risk.summary}</p>
            {draft.risk.items.map((i) => (
              <div key={i.product_id}>
                {i.product_name} · {i.message}
              </div>
            ))}
          </div>
        )}
        <div className="actions">
          <button
            className="btn"
            data-action="risk"
            disabled={action.busy || !!dirty || !allowed.includes("check_risk")}
            onClick={() =>
              action.run(async () => adopt(await api.risk(id), id))
            }
          >
            위험 점검
          </button>
          <button
            className="btn primary"
            data-action="confirm"
            disabled={
              action.busy ||
              !!dirty ||
              (!allowed.includes("confirm") && !repeat)
            }
            onClick={() => action.run(confirm)}
          >
            {draft.status === "CONFIRMED" ? "같은 발주 재확정" : "발주 확정"}
          </button>
        </div>
      </Card>
    </section>
  );
}
