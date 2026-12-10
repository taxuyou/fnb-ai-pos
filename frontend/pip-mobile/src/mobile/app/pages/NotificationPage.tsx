import { useCallback, useEffect, useState } from "react";
import type { AlertItem } from "@/mobile/types";
import {
  ackAlert,
  formatApiError,
  formatDateTime,
  isHttpError,
  listAlerts,
  scanAlerts,
} from "@/mobile/lib/api";
import { Toast } from "../components/Toast";
import { ErrorCard, ForbiddenNotice } from "../components/OutOfScopeNotice";

type FilterTab = "ALL" | "OPEN" | "ACKNOWLEDGED";

const TABS: Array<{ key: FilterTab; label: string }> = [
  { key: "ALL", label: "전체" },
  { key: "OPEN", label: "미확인" },
  { key: "ACKNOWLEDGED", label: "확인됨" },
];

interface NotificationPageProps {
  storeId: string;
  onAlertsUpdated?: (alerts: AlertItem[]) => void;
}

export default function NotificationPage({
  storeId,
  onAlertsUpdated,
}: NotificationPageProps) {
  const [items, setItems] = useState<AlertItem[]>([]);
  const [activeTab, setActiveTab] = useState<FilterTab>("ALL");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState<{ code: string; message: string } | null>(null);
  const [scanning, setScanning] = useState(false);
  const [ackingId, setAckingId] = useState<number | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const loadAlerts = useCallback(async () => {
    if (!storeId) return;
    setLoading(true);
    setError(null);
    try {
      const list = await listAlerts(storeId);
      setItems(list);
      onAlertsUpdated?.(list);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [storeId, onAlertsUpdated]);

  useEffect(() => {
    loadAlerts();
  }, [loadAlerts]);

  async function handleScan() {
    if (!storeId || scanning) return;
    setScanning(true);
    setForbidden(null);
    try {
      const created = await scanAlerts(storeId);
      await loadAlerts();
      setToast(
        created.length > 0
          ? `알림 점검 완료: 새 알림 ${created.length}건이 등록되었습니다.`
          : "알림 점검 완료: 추가로 발생한 위험 알림이 없습니다.",
      );
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else {
        setToast(formatApiError(err));
      }
    } finally {
      setScanning(false);
    }
  }

  async function handleAck(alertId: number) {
    if (ackingId !== null) return;
    setAckingId(alertId);
    setForbidden(null);
    try {
      const updated = await ackAlert(alertId);
      const next = items.map((a) => (a.id === alertId ? updated : a));
      setItems(next);
      onAlertsUpdated?.(next);
      setToast("알림을 확인 처리했습니다.");
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else if (isHttpError(err) && err.status === 409) {
        setToast(err.message);
        await loadAlerts();
      } else {
        setToast(formatApiError(err));
      }
    } finally {
      setAckingId(null);
    }
  }

  const filtered =
    activeTab === "ALL" ? items : items.filter((n) => n.status === activeTab);
  const unread = filtered.filter((n) => n.status === "OPEN");
  const read = filtered.filter((n) => n.status === "ACKNOWLEDGED");

  return (
    <div
      data-screen="notifications"
      className="bg-white min-h-[calc(100vh-130px)] px-[20px] pt-[14px] pb-[28px]"
    >
      {/* 상단 탭 + 알림 점검 버튼 */}
      <div className="flex items-center justify-between border-b border-[#ebebeb] gap-[8px]">
        <div className="flex items-center gap-[18px]">
          {TABS.map((tab) => {
            const isActive = tab.key === activeTab;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setActiveTab(tab.key)}
                className={`relative pb-[10px] text-[13px] leading-[20px] ${
                  isActive ? "text-[#ff522c] font-bold" : "text-[#888] font-medium"
                }`}
              >
                {tab.label}
                {isActive && (
                  <span className="absolute left-0 right-0 -bottom-[1px] h-[2px] bg-[#ff522c] rounded-full" />
                )}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={handleScan}
          disabled={scanning}
          className="mb-[8px] px-[12px] py-[5px] rounded-[16px] bg-[#38a9d7] text-white text-[12px] font-bold disabled:opacity-60 shrink-0"
        >
          {scanning ? "점검 중..." : "알림 점검"}
        </button>
      </div>

      {forbidden && (
        <div className="mt-[12px]">
          <ForbiddenNotice code={forbidden.code} message={forbidden.message} />
        </div>
      )}

      {error && (
        <div className="mt-[12px]">
          <ErrorCard message={`알림을 불러오지 못했습니다: ${error}`} onRetry={loadAlerts} />
        </div>
      )}

      {loading && items.length === 0 ? (
        <div className="mt-[16px] flex flex-col gap-[10px]">
          <div className="h-[74px] bg-[#f5f6f7] rounded-[14px] animate-pulse" />
          <div className="h-[74px] bg-[#f5f6f7] rounded-[14px] animate-pulse" />
        </div>
      ) : (
        <>
          {unread.length > 0 && (
            <>
              <div className="mt-[16px] mb-[10px] text-[13px] font-bold text-[#ff522c]">
                미확인 {unread.length}
              </div>
              {unread.map((item) => (
                <div
                  key={item.id}
                  className="flex items-start gap-[10px] rounded-[14px] px-[14px] py-[12px] mb-[10px] bg-white border border-[#ffd4cc]"
                >
                  <span className="w-[6px] h-[6px] rounded-full mt-[7px] shrink-0 bg-[#ff522c]" />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-[6px]">
                      <span className="text-[10px] font-bold px-[6px] py-[1px] rounded-full bg-[#fff2ec] text-[#ff522c] shrink-0">
                        {item.severity}
                      </span>
                      <p className="text-[13px] font-bold text-[#111] leading-[18px] truncate">
                        {item.title}
                      </p>
                    </div>
                    <p className="text-[12px] text-[#555] mt-[4px] leading-[17px] break-words">
                      {item.message}
                    </p>
                    <p className="text-[11px] text-[#a4a4a4] mt-[5px] leading-[14px]">
                      {formatDateTime(item.created_at)}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleAck(item.id)}
                    disabled={ackingId === item.id}
                    className="shrink-0 px-[12px] py-[6px] rounded-[14px] bg-[#222] text-white text-[11px] font-bold disabled:opacity-50"
                  >
                    {ackingId === item.id ? "처리 중" : "확인"}
                  </button>
                </div>
              ))}
            </>
          )}

          {read.length > 0 && (
            <>
              <div className="mt-[16px] mb-[10px] text-[13px] font-bold text-[#888]">
                확인됨 {read.length}
              </div>
              {read.map((item) => (
                <div
                  key={item.id}
                  className="flex items-start gap-[10px] rounded-[14px] px-[14px] py-[12px] mb-[10px] bg-[#f5f6f7] border border-transparent"
                >
                  <span className="w-[6px] h-[6px] rounded-full mt-[7px] shrink-0 bg-transparent border border-[#c4c4c4]" />
                  <div className="flex-1 min-w-0">
                    <p className="text-[13px] font-medium text-[#666] leading-[18px] break-words">
                      {item.title}
                    </p>
                    <p className="text-[11px] text-[#888] mt-[3px] leading-[16px] break-words">
                      {item.message}
                    </p>
                    <p className="text-[10px] text-[#a4a4a4] mt-[4px] leading-[14px]">
                      확인: {formatDateTime(item.acknowledged_at)}
                      {item.acknowledged_by ? ` (${item.acknowledged_by})` : ""}
                    </p>
                  </div>
                  <span className="shrink-0 text-[10px] font-medium px-[8px] py-[3px] rounded-full bg-[#e9ecef] text-[#666]">
                    확인됨
                  </span>
                </div>
              ))}
            </>
          )}

          {filtered.length === 0 && !error && (
            <div className="mt-[48px] text-center text-[13px] text-[#888]">
              표시할 알림이 없습니다. 상단의 알림 점검 버튼으로 재고 위험을 점검할 수 있습니다.
            </div>
          )}
        </>
      )}

      <Toast message={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
