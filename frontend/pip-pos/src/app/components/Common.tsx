import { type ReactNode, useRef, useState } from "react";
import { ApiError } from "../../lib/api";
import { getProductImageByName } from "../../lib/productImages";

export const num = (value: number | null | undefined) =>
  value == null
    ? "—"
    : value.toLocaleString("ko-KR", { maximumFractionDigits: 1 });
export const won = (value: number | null | undefined) =>
  value == null ? "—" : num(value) + "원";
export const signed = (value: number) => (value > 0 ? "+" : "") + num(value);
export const pct = (value: number | null | undefined) =>
  value == null ? "비교 자료 없음" : signed(value) + "%";
export const statusLabel = (status: string) =>
  ({ DRAFT: "작성 중", RISK_CHECKED: "위험 점검 완료", CONFIRMED: "확정" })[
    status
  ] ?? status;
export const riskLabel = (level: string) =>
  ({
    HIGH: "높음",
    MEDIUM: "주의",
    LOW: "낮음",
    NONE: "양호",
    NO_DATA: "산정 자료 없음",
    UNKNOWN: "기준 없음",
  })[level] ?? level;
export function Card({
  title,
  children,
  extra,
  icon,
}: {
  title?: string;
  children: ReactNode;
  extra?: ReactNode;
  icon?: string;
}) {
  return (
    <section className="pos-card">
      {title && (
        <div className="card-heading">
          <h3>
            {icon && <img className="heading-icon" alt="" src={icon} />} {title}
          </h3>
          {extra}
        </div>
      )}
      {children}
    </section>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return <p className="pos-empty">{children}</p>;
}
export function Problem({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="pos-error"
      data-forbidden-notice={
        error instanceof ApiError && error.status === 403 ? "" : undefined
      }
    >
      {error instanceof ApiError && (
        <strong>
          {error.status} · {error.code}{" "}
        </strong>
      )}
      {error instanceof Error ? error.message : "요청을 처리하지 못했습니다."}
      {retry && (
        <button className="btn" onClick={retry}>
          다시 시도
        </button>
      )}
    </div>
  );
}
export function Result<T>({
  state,
  children,
}: {
  state: { data?: T; error?: Error; reload: () => void };
  children: (data: T) => ReactNode;
}) {
  if (state.error) return <Problem error={state.error} retry={state.reload} />;
  if (state.data === undefined)
    return (
      <p className="pos-empty" role="status">
        데이터를 불러오고 있습니다.
      </p>
    );
  return <>{children(state.data)}</>;
}
export function OutOfScopeNotice({ children }: { children: ReactNode }) {
  return (
    <section className="pos-card" data-out-of-scope>
      <h3>공개 데모 스키마 범위 밖(미연결)</h3>
      <div className="scope-note">{children}</div>
    </section>
  );
}
export function ProductName({ name }: { name: string }) {
  return (
    <span className="product-name">
      <img alt="" src={getProductImageByName(name)} />
      {name}
    </span>
  );
}
export function Metric({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note?: string;
}) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
      {note && <small>{note}</small>}
    </div>
  );
}
export function useAction() {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const run = async (operation: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(undefined);
    try {
      await operation();
    } catch (e) {
      setError(
        e instanceof Error ? e : new Error("요청을 처리하지 못했습니다."),
      );
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return { busy, error, run };
}
