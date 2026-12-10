export function OutOfScopeNotice({
  title,
  reason,
}: {
  title?: string;
  reason: string;
}) {
  return (
    <div
      data-out-of-scope=""
      style={{
        background: "#f8fafc",
        border: "1px dashed #cbd5e1",
        borderRadius: 16,
        padding: "18px 20px",
        display: "flex",
        flexDirection: "column",
        gap: 6,
      }}
    >
      {title && (
        <h3 style={{ margin: 0, fontSize: 15, fontWeight: 700, color: "#111827" }}>{title}</h3>
      )}
      <div style={{ fontSize: 13, fontWeight: 700, color: "#475569" }}>
        공개 데모 스키마 범위 밖(미연결)
      </div>
      <p style={{ margin: 0, fontSize: 12, color: "#64748b", lineHeight: 1.5 }}>{reason}</p>
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      style={{
        background: "#fef2f2",
        border: "1px solid #fecaca",
        borderRadius: 16,
        padding: "18px 20px",
        color: "#991b1b",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 12,
        flexWrap: "wrap",
      }}
    >
      <div style={{ fontSize: 13, fontWeight: 600 }}>{message}</div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          style={{
            height: 34,
            padding: "0 14px",
            borderRadius: 999,
            border: "1px solid #fca5a5",
            background: "#fff",
            color: "#991b1b",
            fontWeight: 700,
            fontSize: 12,
            cursor: "pointer",
          }}
        >
          다시 시도
        </button>
      )}
    </div>
  );
}

export function LoadingCard({ label = "데이터를 불러오는 중입니다..." }: { label?: string }) {
  return (
    <div
      style={{
        background: "#fff",
        border: "1px solid #e7ebf3",
        borderRadius: 20,
        boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
        padding: 36,
        textAlign: "center",
        color: "#6b7280",
        fontSize: 13,
        fontWeight: 600,
      }}
    >
      {label}
    </div>
  );
}

export function EmptyCard({ label }: { label: string }) {
  return (
    <div
      style={{
        background: "#fff",
        border: "1px solid #e7ebf3",
        borderRadius: 16,
        padding: 32,
        textAlign: "center",
        color: "#6b7280",
        fontSize: 13,
        fontWeight: 600,
      }}
    >
      {label}
    </div>
  );
}
