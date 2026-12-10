import { useCallback, useEffect, useMemo, useState } from "react";
import {
  EmptyCard,
  ErrorBanner,
  LoadingCard,
  OutOfScopeNotice,
} from "../components/OutOfScopeNotice";
import { ApiError, acknowledgeAlert, formatApiError, getHqAlerts } from "../../lib/api";
import { ALERT_STATUS_LABEL, SEVERITY_LABEL, formatDateTime } from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type { HqAlertItem } from "../../types/api";

type AlertFilter = "open" | "acknowledged" | "all";

const SEVERITY_STYLE: Record<string, { color: string; bg: string }> = {
  HIGH: { color: "#dc2626", bg: "#fef2f2" },
  MEDIUM: { color: "#d97706", bg: "#fffbeb" },
  LOW: { color: "#2563eb", bg: "#eff6ff" },
};

export function AlertsPage() {
  const { filteredStores, filterLabel, showToast } = useStoreFilter();
  const [statusFilter, setStatusFilter] = useState<AlertFilter>("open");
  const [alerts, setAlerts] = useState<HqAlertItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [forbiddenById, setForbiddenById] = useState<Record<number, string>>({});

  const loadAlerts = useCallback(async (status: AlertFilter) => {
    setLoading(true);
    setError(null);
    try {
      const res = await getHqAlerts({ status, limit: 100 });
      setAlerts(res.alerts);
    } catch (err) {
      setAlerts([]);
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAlerts(statusFilter);
  }, [statusFilter, loadAlerts]);

  const allowedStoreIds = useMemo(
    () => new Set(filteredStores.map((s) => s.store_id)),
    [filteredStores],
  );

  const visibleAlerts = useMemo(
    () =>
      allowedStoreIds.size > 0
        ? alerts.filter((a) => allowedStoreIds.has(a.store_id))
        : alerts,
    [alerts, allowedStoreIds],
  );

  const openCount = visibleAlerts.filter((a) => a.status === "OPEN").length;
  const ackCount = visibleAlerts.filter((a) => a.status === "ACKNOWLEDGED").length;
  const highCount = visibleAlerts.filter((a) => a.severity === "HIGH").length;
  const storesCount = new Set(visibleAlerts.map((a) => a.store_id)).size;

  const handleAck = async (alertId: number) => {
    if (busyId !== null) return;
    setBusyId(alertId);
    try {
      await acknowledgeAlert(alertId);
      showToast("알림을 확인 처리했습니다.", "success");
      await loadAlerts(statusFilter);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        const notice = `본사 권한으로는 알림을 확인 처리할 수 없습니다(${err.status} ${err.code}). 점주 콘솔에서 처리합니다.`;
        setForbiddenById((prev) => ({ ...prev, [alertId]: notice }));
        showToast(notice, "error");
      } else {
        showToast(formatApiError(err), "error");
      }
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div data-screen="alerts" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Summary */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
        {[
          { label: "조회 알림", val: visibleAlerts.length, color: "#111827" },
          { label: "미확인 (OPEN)", val: openCount, color: openCount > 0 ? "#dc2626" : "#16a34a" },
          { label: "확인됨", val: ackCount, color: "#2563eb" },
          { label: "긴급 (HIGH) / 점포", val: `${highCount}건 · ${storesCount}곳`, color: "#d97706" },
        ].map((s) => (
          <div
            key={s.label}
            style={{
              background: "#fff",
              border: "1px solid #e7ebf3",
              borderRadius: 18,
              boxShadow: "0 8px 24px rgba(15,23,42,0.05)",
              padding: 18,
            }}
          >
            <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 700, marginBottom: 6 }}>
              {s.label}
            </div>
            <div style={{ fontSize: 24, fontWeight: 800, color: s.color }}>{s.val}</div>
          </div>
        ))}
      </div>

      {/* Main 2-column layout */}
      <div style={{ display: "grid", gridTemplateColumns: "1.45fr 0.55fr", gap: 18 }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {/* Status filter bar */}
          <div
            style={{
              background: "#fff",
              border: "1px solid #e7ebf3",
              borderRadius: 16,
              padding: "12px 16px",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: 8,
            }}
          >
            <div style={{ display: "flex", gap: 8 }}>
              {(
                [
                  { key: "open", label: "미확인 (OPEN)" },
                  { key: "acknowledged", label: "확인됨" },
                  { key: "all", label: "전체" },
                ] as const
              ).map((f) => (
                <button
                  type="button"
                  key={f.key}
                  onClick={() => setStatusFilter(f.key)}
                  style={{
                    height: 34,
                    padding: "0 14px",
                    borderRadius: 999,
                    border: statusFilter === f.key ? 0 : "1px solid #e7ebf3",
                    background:
                      statusFilter === f.key
                        ? "linear-gradient(135deg, #ff6e00, #e91e8c)"
                        : "#fff",
                    color: statusFilter === f.key ? "#fff" : "#374151",
                    fontWeight: 700,
                    cursor: "pointer",
                    fontSize: 12,
                  }}
                >
                  {f.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => void loadAlerts(statusFilter)}
              disabled={loading}
              style={{
                height: 32,
                padding: "0 12px",
                borderRadius: 999,
                border: "1px solid #e7ebf3",
                background: "#fff",
                color: "#374151",
                fontWeight: 700,
                fontSize: 12,
                cursor: loading ? "wait" : "pointer",
              }}
            >
              새로고침
            </button>
          </div>

          {error && <ErrorBanner message={error} onRetry={() => void loadAlerts(statusFilter)} />}

          {loading ? (
            <LoadingCard label="전 점포 알림을 불러오는 중입니다..." />
          ) : visibleAlerts.length === 0 ? (
            <EmptyCard
              label={`${filterLabel} 기준 표시할 알림이 없습니다.`}
            />
          ) : (
            visibleAlerts.map((al) => {
              const sv = SEVERITY_STYLE[al.severity] ?? { color: "#475569", bg: "#f1f5f9" };
              const forbiddenNotice = forbiddenById[al.id];
              const isBusy = busyId === al.id;
              return (
                <div
                  key={al.id}
                  style={{
                    background: "#fff",
                    border: "1px solid #e7ebf3",
                    borderRadius: 18,
                    boxShadow: "0 6px 20px rgba(15,23,42,0.05)",
                    padding: "16px 18px",
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "flex-start",
                      justifyContent: "space-between",
                      gap: 14,
                    }}
                  >
                    <div style={{ flex: 1 }}>
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 8,
                          flexWrap: "wrap",
                          marginBottom: 6,
                        }}
                      >
                        <span style={{ fontSize: 13, fontWeight: 800, color: "#111827" }}>
                          {al.store_name}
                        </span>
                        <span
                          style={{
                            padding: "2px 8px",
                            borderRadius: 999,
                            fontSize: 11,
                            fontWeight: 800,
                            background: sv.bg,
                            color: sv.color,
                          }}
                        >
                          심각도 {SEVERITY_LABEL[al.severity] ?? al.severity}
                        </span>
                        <span
                          style={{
                            padding: "2px 8px",
                            borderRadius: 999,
                            fontSize: 11,
                            fontWeight: 700,
                            background: al.status === "OPEN" ? "#fef2f2" : "#f0fdf4",
                            color: al.status === "OPEN" ? "#dc2626" : "#16a34a",
                          }}
                        >
                          {ALERT_STATUS_LABEL[al.status] ?? al.status}
                        </span>
                        <span style={{ fontSize: 11, color: "#6b7280" }}>
                          {formatDateTime(al.created_at)}
                        </span>
                      </div>
                      <h4 style={{ margin: "0 0 4px", fontSize: 15, fontWeight: 800, color: "#111827" }}>
                        {al.title}
                      </h4>
                      <p style={{ margin: 0, fontSize: 13, color: "#4b5563", lineHeight: 1.55 }}>
                        {al.message}
                      </p>
                      {al.acknowledged_at && (
                        <div style={{ marginTop: 6, fontSize: 11, color: "#64748b" }}>
                          확인 시각: {formatDateTime(al.acknowledged_at)}
                          {al.acknowledged_by ? ` (${al.acknowledged_by})` : ""}
                        </div>
                      )}
                    </div>

                    {al.status === "OPEN" && (
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void handleAck(al.id)}
                        style={{
                          height: 34,
                          padding: "0 14px",
                          borderRadius: 999,
                          border: "1px solid #cbd5e1",
                          background: isBusy ? "#f1f5f9" : "#fff",
                          color: "#111827",
                          fontWeight: 700,
                          fontSize: 12,
                          cursor: isBusy ? "wait" : "pointer",
                          flexShrink: 0,
                        }}
                      >
                        {isBusy ? "처리 중..." : "확인 처리"}
                      </button>
                    )}
                  </div>

                  {forbiddenNotice && (
                    <div
                      data-forbidden-notice=""
                      role="alert"
                      style={{
                        padding: "10px 12px",
                        borderRadius: 12,
                        background: "#fef2f2",
                        border: "1px solid #fecaca",
                        color: "#991b1b",
                        fontSize: 12,
                        fontWeight: 600,
                        lineHeight: 1.5,
                      }}
                    >
                      <div>{forbiddenNotice}</div>
                      <a
                        href="/pos/"
                        style={{
                          display: "inline-block",
                          marginTop: 4,
                          color: "#b91c1c",
                          fontWeight: 800,
                          textDecoration: "underline",
                        }}
                      >
                        점주 콘솔(/pos/)로 이동
                      </a>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>

        {/* Right column: Read-only boundary info + OutOfScopeNotice */}
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div
            style={{
              background: "#fff",
              border: "1px solid #e7ebf3",
              borderRadius: 20,
              boxShadow: "0 8px 24px rgba(15,23,42,0.05)",
              padding: 20,
            }}
          >
            <h3 style={{ margin: "0 0 8px", fontSize: 16, fontWeight: 800, color: "#111827" }}>
              본사 권한 경계 안내
            </h3>
            <p style={{ margin: "0 0 12px", fontSize: 12, color: "#4b5563", lineHeight: 1.6 }}>
              본사 관리자(hq_admin)는 전 점포 알림을 조회만 할 수 있습니다. 확인 처리 버튼을 누르면
              서버가 점주 전용 권한을 검사해 403(store_owner_only) 응답을 반환합니다.
            </p>
            <a
              href="/pos/"
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: "100%",
                height: 38,
                padding: "0 12px",
                borderRadius: 12,
                background: "linear-gradient(135deg, #1e3a5f, #2563eb)",
                color: "#fff",
                fontWeight: 700,
                fontSize: 12,
                whiteSpace: "nowrap",
                textDecoration: "none",
              }}
            >
              점주 콘솔에서 확인 처리 ↗
            </a>
          </div>

          <OutOfScopeNotice
            title="알림 수신 규칙 · 메신저 발송 설정"
            reason="알림 임계값 규칙 설정, 메신저 발송 이력 및 수신자 설정 데이터가 없어 이 기능은 연결하지 않았습니다."
          />
        </div>
      </div>
    </div>
  );
}
