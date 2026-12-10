import { useState } from "react";
import { useConsole } from "../../ConsoleContext";
import { api } from "../../../lib/api";
import type { Quantities } from "../../../types";
import { Card, Empty, ProductName, Problem, useAction, won } from "../Common";
export default function ManualOrder() {
  const { store, data, adopt } = useConsole();
  const products = data.products.filter((p) => p.is_orderable);
  const [quantities, setQuantities] = useState<Quantities>({});
  const action = useAction();
  const lines = Object.entries(quantities).filter(([, q]) => q > 0);
  return (
    <Card title="수동 발주">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.run(async () =>
            adopt(
              await api.create(store.id, {
                quantities: Object.fromEntries(lines),
              }),
            ),
          );
        }}
      >
        {products.length ? (
          products.map((p) => (
            <label className="line" key={p.id}>
              <ProductName name={p.name} />
              <small>{won(p.unit_price)}</small>
              <input
                type="number"
                aria-label={p.name + " 발주 수량"}
                data-product={p.id}
                min={0}
                max={10000}
                step={1}
                value={quantities[p.id] ?? ""}
                placeholder="0"
                disabled={action.busy}
                onChange={(e) =>
                  setQuantities({
                    ...quantities,
                    [p.id]: Number(e.target.value),
                  })
                }
              />
            </label>
          ))
        ) : (
          <Empty>발주 가능한 품목이 없습니다.</Empty>
        )}
        {action.error && <Problem error={action.error} />}
        <div className="actions">
          <button
            className="btn primary"
            data-action="create_draft"
            disabled={!lines.length || action.busy}
          >
            초안 만들기
          </button>
        </div>
      </form>
    </Card>
  );
}
