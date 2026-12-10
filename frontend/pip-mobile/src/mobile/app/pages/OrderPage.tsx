import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  InventoryItem,
  InventoryResponse,
  OrderDetail,
  OrderOption,
  OrderOptionsResponse,
  OrderStatus,
} from "@/mobile/types";
import {
  checkOrderRisk,
  confirmOrder,
  createOrderDraft,
  formatApiError,
  formatDateTime,
  formatKRW,
  formatSignedPct,
  formatWon,
  getOrderDraft,
  getOrderOptions,
  isHttpError,
  listRecentOrders,
  patchOrderDraft,
  shortOrderId,
} from "@/mobile/lib/api";
import { ProductImage } from "../components/ProductImage";
import { Toast } from "../components/Toast";
import { ErrorCard, ForbiddenNotice } from "../components/OutOfScopeNotice";
import icoPipAi from "@/mobile/assets/icons/ico-recent-pip-ai.svg";

const FLAG_LABELS: Record<string, string> = {
  PROMO_PERIOD: "프로모션 기간",
  STOCKOUT_ON_REFERENCE: "기준일 품절",
  ABOVE_AVERAGE: "평균 초과",
  BELOW_AVERAGE: "평균 미달",
};

const STATUS_KR: Record<OrderStatus, string> = {
  DRAFT: "초안",
  RISK_CHECKED: "위험 점검 완료",
  CONFIRMED: "발주 확정",
};

const CATEGORIES = ["전체", "베이커리", "푸드", "음료", "소모품"] as const;
const MAX_QUANTITY = 10000;

interface ConfirmBannerState {
  kind: "CONFIRMED" | "DUPLICATE" | "ERROR";
  text: string;
  originalOrderId?: string | null;
  expiresAt?: number;
}

interface OrderPageProps {
  storeId: string;
  inventory: InventoryResponse | null;
  activeDraft: OrderDetail | null;
  recentOrders: OrderDetail[];
  onDraftChange: (draft: OrderDetail | null) => void;
  onRecentOrdersChange: (orders: OrderDetail[]) => void;
}

export default function OrderPage({
  storeId,
  inventory,
  activeDraft,
  recentOrders,
  onDraftChange,
  onRecentOrdersChange,
}: OrderPageProps) {
  const [optionsData, setOptionsData] = useState<OrderOptionsResponse | null>(null);
  const [selectedOptionId, setSelectedOptionId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState<{ code: string; message: string } | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [conflictMsg, setConflictMsg] = useState<string | null>(null);
  const [confirmBanner, setConfirmBanner] = useState<ConfirmBannerState | null>(null);
  const [remainingSec, setRemainingSec] = useState<number>(0);
  const [toast, setToast] = useState<string | null>(null);

  const [category, setCategory] = useState<string>("전체");
  const [search, setSearch] = useState("");
  const [inputDrafts, setInputDrafts] = useState<Record<string, string>>({});

  const loadWorkspace = useCallback(async () => {
    if (!storeId) return;
    setLoading(true);
    setError(null);
    try {
      const [optsRes, recentRes] = await Promise.all([
        getOrderOptions(storeId),
        listRecentOrders(storeId),
      ]);
      setOptionsData(optsRes);
      onRecentOrdersChange(recentRes);
      setSelectedOptionId((prev) =>
        prev && optsRes.options.some((o) => o.option_id === prev)
          ? prev
          : optsRes.options[0]?.option_id ?? "",
      );
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [storeId, onRecentOrdersChange]);

  useEffect(() => {
    setConfirmBanner(null);
    setConflictMsg(null);
    loadWorkspace();
  }, [loadWorkspace]);

  // Sync local input text whenever activeDraft updates from server (or chat diff patch!)
  useEffect(() => {
    if (!activeDraft) {
      setInputDrafts({});
      return;
    }
    const next: Record<string, string> = {};
    for (const item of activeDraft.items) {
      next[item.product_id] = String(item.quantity);
    }
    setInputDrafts(next);
  }, [activeDraft]);

  // Countdown ticker for duplicate guard banner
  useEffect(() => {
    if (!confirmBanner?.expiresAt) {
      setRemainingSec(0);
      return;
    }
    const update = () => {
      const rem = Math.max(0, (confirmBanner.expiresAt! - performance.now()) / 1000);
      setRemainingSec(rem);
    };
    update();
    const id = window.setInterval(update, 200);
    return () => window.clearInterval(id);
  }, [confirmBanner]);

  const invByProduct = useMemo(() => {
    const map: Record<string, InventoryItem> = {};
    for (const item of inventory?.items ?? []) {
      map[item.product_id] = item;
    }
    return map;
  }, [inventory]);

  const riskByProduct = useMemo(() => {
    const map: Record<string, { risk_type: "SHORTAGE" | "WASTE"; message: string }> = {};
    for (const r of activeDraft?.risk?.items ?? []) {
      map[r.product_id] = { risk_type: r.risk_type, message: r.message };
    }
    return map;
  }, [activeDraft]);

  const selectedOption: OrderOption | null = useMemo(() => {
    if (!optionsData?.options.length) return null;
    return (
      optionsData.options.find((o) => o.option_id === selectedOptionId) ??
      optionsData.options[0]
    );
  }, [optionsData, selectedOptionId]);

  const refreshRecent = useCallback(async () => {
    if (!storeId) return;
    try {
      const list = await listRecentOrders(storeId);
      onRecentOrdersChange(list);
    } catch {
      // Keep existing recent list if background refresh fails
    }
  }, [storeId, onRecentOrdersChange]);

  async function handleCreateDraft(optionId?: string) {
    const targetOptionId = optionId ?? selectedOption?.option_id;
    if (!storeId || !targetOptionId || busyAction) return;
    setBusyAction("create_draft");
    setForbidden(null);
    setConflictMsg(null);
    setConfirmBanner(null);
    try {
      const created = await createOrderDraft({
        store_id: storeId,
        option_id: targetOptionId,
      });
      setSelectedOptionId(targetOptionId);
      onDraftChange(created);
      setToast(`발주 초안(${shortOrderId(created.draft_order_id)})을 만들었습니다.`);
      await refreshRecent();
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else {
        setToast(formatApiError(err));
      }
    } finally {
      setBusyAction(null);
    }
  }

  async function handlePatchQuantity(productId: string, nextQty: number) {
    if (!activeDraft || activeDraft.status === "CONFIRMED") return;
    const clamped = Math.min(MAX_QUANTITY, Math.max(0, Math.floor(nextQty)));
    const currentLine = activeDraft.items.find((i) => i.product_id === productId);
    if (currentLine && currentLine.quantity === clamped) return;

    setBusyAction(`patch-${productId}`);
    setForbidden(null);
    setConflictMsg(null);
    try {
      const updated = await patchOrderDraft(
        activeDraft.draft_order_id,
        { [productId]: clamped },
        activeDraft.version,
      );
      onDraftChange(updated);
      setConfirmBanner(null);
      await refreshRecent();
    } catch (err) {
      if (isHttpError(err) && err.status === 409 && err.code === "version_conflict") {
        const currentVer = err.detail.current_version ?? "?";
        setConflictMsg(
          `초안이 그 사이 바뀌었습니다(현재 v${currentVer}). 최신 초안을 다시 불러왔습니다.`,
        );
        try {
          const latest = await getOrderDraft(activeDraft.draft_order_id);
          onDraftChange(latest);
        } catch {
          // ignore
        }
      } else if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else {
        setToast(formatApiError(err));
        if (currentLine) {
          setInputDrafts((prev) => ({ ...prev, [productId]: String(currentLine.quantity) }));
        }
      }
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCheckRisk() {
    if (!activeDraft || busyAction) return;
    setBusyAction("risk");
    setForbidden(null);
    setConflictMsg(null);
    try {
      const updated = await checkOrderRisk(activeDraft.draft_order_id);
      onDraftChange(updated);
      setConfirmBanner(null);
      setToast(`위험 점검 완료: ${updated.risk?.level ?? "완료"}`);
      await refreshRecent();
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else {
        setToast(formatApiError(err));
      }
    } finally {
      setBusyAction(null);
    }
  }

  async function handleConfirm() {
    if (!activeDraft || busyAction) return;
    setBusyAction("confirm");
    setForbidden(null);
    setConflictMsg(null);
    try {
      const res = await confirmOrder(activeDraft.draft_order_id);
      onDraftChange(res.order);
      if (res.result === "DUPLICATE") {
        const expiresAt =
          performance.now() + Math.max(0, Number(res.retry_after_seconds || 0)) * 1000;
        setConfirmBanner({
          kind: "DUPLICATE",
          text: res.message,
          originalOrderId: res.original_order_id,
          expiresAt,
        });
        setToast("중복 확정을 막았습니다.");
      } else {
        setConfirmBanner({
          kind: "CONFIRMED",
          text: `${res.message} (주문 ${shortOrderId(res.order.draft_order_id)})`,
        });
        setToast("발주가 확정되었습니다.");
      }
      await refreshRecent();
    } catch (err) {
      if (isHttpError(err) && err.status === 403) {
        setForbidden({ code: err.code, message: err.message });
      } else {
        const msg = formatApiError(err);
        setConfirmBanner({ kind: "ERROR", text: msg });
        setToast(msg);
        try {
          const latest = await getOrderDraft(activeDraft.draft_order_id);
          onDraftChange(latest);
        } catch {
          // ignore
        }
      }
    } finally {
      setBusyAction(null);
    }
  }

  async function handleOpenRecentOrder(order: OrderDetail) {
    setConfirmBanner(null);
    setConflictMsg(null);
    try {
      const fresh = await getOrderDraft(order.draft_order_id);
      onDraftChange(fresh);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      setToast(formatApiError(err));
    }
  }

  const displayItems = useMemo(() => {
    const raw = activeDraft
      ? activeDraft.items
      : (selectedOption?.items ?? []).map((it) => ({
          product_id: it.product_id,
          product_name: it.product_name,
          quantity: it.quantity,
          baseline_quantity: it.quantity,
          unit_price: it.unit_price,
        }));
    const q = search.trim().toLowerCase();
    return raw.filter((item) => {
      const cat = invByProduct[item.product_id]?.category ?? "";
      const matchCat = category === "전체" || cat === category;
      const matchSearch = !q || item.product_name.toLowerCase().includes(q);
      return matchCat && matchSearch;
    });
  }, [activeDraft, selectedOption, invByProduct, category, search]);

  if (loading && !optionsData) {
    return (
      <div data-screen="orders" className="px-[15px] pt-[12px] flex flex-col gap-[12px]">
        <div className="bg-[#222] rounded-[20px] h-[116px] animate-pulse" />
        <div className="bg-white rounded-[20px] h-[160px] animate-pulse" />
        <div className="bg-white rounded-[20px] h-[260px] animate-pulse" />
      </div>
    );
  }

  if (error && !optionsData) {
    return (
      <div data-screen="orders" className="px-[15px] pt-[12px]">
        <ErrorCard message={`발주 정보를 불러오지 못했습니다: ${error}`} onRetry={loadWorkspace} />
      </div>
    );
  }

  const totalQty = activeDraft
    ? activeDraft.total_quantity
    : (selectedOption?.total_quantity ?? 0);
  const totalAmt = activeDraft
    ? activeDraft.total_amount
    : (selectedOption?.total_amount ?? 0);
  const isLocked = activeDraft?.status === "CONFIRMED";
  const allowedActions = activeDraft?.workflow.allowed_actions ?? [];

  return (
    <div
      data-screen="orders"
      className="px-[15px] pt-[12px] pb-[28px] flex flex-col gap-[12px]"
    >
      {forbidden && <ForbiddenNotice code={forbidden.code} message={forbidden.message} />}

      {/* 상단 검정 요약 카드 */}
      <div className="bg-black rounded-[20px] px-[20px] py-[15px] flex flex-col gap-[10px]">
        <div className="flex items-center justify-between gap-[8px]">
          <div className="flex items-center gap-[8px] min-w-0">
            <img src={icoPipAi} alt="PIP AI" className="w-[26px] h-[26px] rounded-full shrink-0" />
            <span className="text-white font-bold text-[13px] leading-[20px] shrink-0">
              실적 기반 발주
            </span>
            {optionsData && (
              <span className="text-white/80 text-[11px] truncate">
                대상일 {optionsData.target_date}
              </span>
            )}
          </div>
          {optionsData && (
            <span className="shrink-0 px-[8px] py-[2px] rounded-full bg-white/15 text-white text-[10px]">
              마감 <span className="text-[#fed400] font-bold">{optionsData.deadline}</span>
            </span>
          )}
        </div>

        <div className="flex items-end justify-between">
          <div>
            <p className="text-white/70 text-[10px]">
              {activeDraft
                ? `열린 초안 #${shortOrderId(activeDraft.draft_order_id)} · v${activeDraft.version} · ${STATUS_KR[activeDraft.status]}`
                : "추천안 미리보기 (초안을 만들면 수량 수정·확정 가능)"}
            </p>
            <p className="text-white text-[20px] font-bold leading-[26px] mt-[2px]">
              {formatKRW(totalAmt)}
            </p>
          </div>
          <p className="text-white/85 text-[12px]">
            총 <span className="text-[#fed400] font-bold">{totalQty.toLocaleString("ko-KR")}</span>개
          </p>
        </div>

        {optionsData && (
          <div className="flex items-center justify-between text-[10px] text-white/65 border-t border-white/10 pt-[8px]">
            <span>4주 평균 판매량 {Math.round(optionsData.four_week_avg_quantity).toLocaleString("ko-KR")}개</span>
            {activeDraft && (
              <button
                type="button"
                onClick={() => {
                  onDraftChange(null);
                  setConfirmBanner(null);
                  setConflictMsg(null);
                }}
                className="text-[#fed400] text-[11px] font-bold underline"
              >
                추천안 다시 고르기
              </button>
            )}
          </div>
        )}
      </div>

      {/* 추천안 선택 카드 */}
      <div className="bg-white border border-[#ebebeb] rounded-[20px] px-[16px] py-[14px] flex flex-col gap-[10px]">
        <div className="flex items-center justify-between">
          <span className="text-[#333] text-[13px] font-bold">추천안 선택 (1·2·4주 전)</span>
          <span className="text-[#787878] text-[10px]">기준일 실적 기반</span>
        </div>

        <div className="flex flex-col gap-[8px]">
          {(optionsData?.options ?? []).map((opt) => {
            const isSelected = (activeDraft?.option_id ?? selectedOptionId) === opt.option_id;
            const extraFlags = opt.flags.filter(
              (f) => f !== "ABOVE_AVERAGE" && f !== "BELOW_AVERAGE",
            );
            return (
              <div
                key={opt.option_id}
                data-order-option={opt.option_id}
                className={`rounded-[16px] p-[12px] border transition-colors ${
                  isSelected
                    ? "bg-[#f3faff] border-[#38a9d7]"
                    : "bg-[#f8f9fa] border-[#ebebeb]"
                }`}
              >
                <div className="flex items-center justify-between gap-[8px]">
                  <button
                    type="button"
                    onClick={() => setSelectedOptionId(opt.option_id)}
                    className="flex-1 text-left min-w-0"
                  >
                    <div className="flex items-center gap-[6px]">
                      <span className="text-[13px] font-bold text-[#111] truncate">
                        {opt.label}
                      </span>
                      <span className="text-[10px] text-[#787878] shrink-0">
                        {opt.reference_date}
                      </span>
                    </div>
                    <div className="flex items-center gap-[8px] mt-[3px] text-[12px]">
                      <span className="font-bold text-[#0f87c8]">
                        {opt.total_quantity.toLocaleString("ko-KR")}개
                      </span>
                      <span className="text-[#555]">{formatWon(opt.total_amount)}</span>
                      <span className="text-[10px] text-[#666]">
                        평균 대비 {formatSignedPct(opt.deviation_from_avg_pct)}
                      </span>
                    </div>
                    {extraFlags.length > 0 && (
                      <div className="flex flex-wrap gap-[4px] mt-[5px]">
                        {extraFlags.map((flag) => (
                          <span
                            key={flag}
                            className="text-[10px] font-bold px-[7px] py-[1px] rounded-full bg-[#fff3dc] text-[#9b6400]"
                          >
                            {FLAG_LABELS[flag] ?? flag}
                          </span>
                        ))}
                      </div>
                    )}
                  </button>

                  <button
                    type="button"
                    data-action="create_draft"
                    disabled={busyAction !== null}
                    onClick={() => handleCreateDraft(opt.option_id)}
                    className="shrink-0 px-[12px] py-[8px] rounded-[14px] bg-[#0f87c8] text-white text-[11px] font-bold disabled:opacity-50"
                  >
                    {busyAction === "create_draft" && selectedOptionId === opt.option_id
                      ? "생성 중"
                      : "초안 만들기"}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 열린 초안 워크플로우 섹션 */}
      {activeDraft ? (
        <div
          data-draft-id={activeDraft.draft_order_id}
          data-draft-version={String(activeDraft.version)}
          data-draft-status={activeDraft.status}
          className="bg-white border border-[#ebebeb] rounded-[20px] p-[16px] flex flex-col gap-[12px]"
        >
          {/* 단계 표시 */}
          <div className="flex items-center justify-between gap-[6px]">
            <div>
              <h3 className="text-[14px] font-bold text-[#111]">
                발주 초안 · {shortOrderId(activeDraft.draft_order_id)}
              </h3>
              <p className="text-[11px] text-[#787878] mt-[1px]">
                {activeDraft.option_label ?? "직접 입력"} · v{activeDraft.version}
              </p>
            </div>
            <div className="flex items-center gap-[4px] text-[10px] font-bold">
              {(["DRAFT", "RISK_CHECKED", "CONFIRMED"] as const).map((st) => {
                const active = activeDraft.status === st;
                return (
                  <span
                    key={st}
                    className={`px-[7px] py-[3px] rounded-full ${
                      active
                        ? st === "CONFIRMED"
                          ? "bg-[#2d8f4e] text-white"
                          : "bg-[#38a9d7] text-white"
                        : "bg-[#f0f1f3] text-[#888]"
                    }`}
                  >
                    {st === "DRAFT" ? "초안" : st === "RISK_CHECKED" ? "점검" : "확정"}
                  </span>
                );
              })}
            </div>
          </div>

          {/* 버전 충돌 배너 */}
          {conflictMsg && (
            <div
              data-version-conflict=""
              role="alert"
              className="rounded-[12px] bg-[#fff2ec] border border-[#ffd4cc] px-[12px] py-[10px] text-[12px] text-[#b42c12]"
            >
              {conflictMsg}
            </div>
          )}

          {/* 위험 점검 결과 배너 */}
          {activeDraft.risk ? (
            <div
              className={`rounded-[14px] px-[12px] py-[10px] border text-[12px] ${
                activeDraft.risk.level === "HIGH"
                  ? "bg-[#fff2ec] border-[#ffd4cc] text-[#a3250c]"
                  : activeDraft.risk.level === "MEDIUM"
                    ? "bg-[#fff9e8] border-[#f4df9a] text-[#7c5600]"
                    : "bg-[#eef9f2] border-[#c4ead2] text-[#1f6e3a]"
              }`}
            >
              <div className="flex items-center gap-[6px] font-bold">
                <span>위험도 {activeDraft.risk.level}</span>
                <span>·</span>
                <span className="font-medium">{activeDraft.risk.summary}</span>
              </div>
              {activeDraft.risk.items.length > 0 && (
                <ul className="mt-[6px] flex flex-col gap-[3px] text-[11px]">
                  {activeDraft.risk.items.map((ri) => (
                    <li key={ri.product_id} className="break-words">
                      • {ri.product_name}: {ri.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : (
            <div className="rounded-[12px] bg-[#f6f7f9] px-[12px] py-[9px] text-[11px] text-[#555]">
              수량을 조정한 뒤 <span className="font-bold">위험 점검</span>을 실행하면 확정할 수 있습니다.
            </div>
          )}

          {/* 확정 / 중복 확정 배너 */}
          {confirmBanner && (
            <div
              data-duplicate-banner={confirmBanner.kind === "DUPLICATE" ? "" : undefined}
              role={confirmBanner.kind === "CONFIRMED" ? "status" : "alert"}
              className={`rounded-[14px] px-[12px] py-[10px] border text-[12px] ${
                confirmBanner.kind === "DUPLICATE"
                  ? "bg-[#fff7e6] border-[#f3cb77] text-[#8a5200]"
                  : confirmBanner.kind === "CONFIRMED"
                    ? "bg-[#eaf7ef] border-[#b7e4c7] text-[#1e6b38]"
                    : "bg-[#fff2ec] border-[#ffd4cc] text-[#b42c12]"
              }`}
            >
              <p className="font-bold break-words">
                {confirmBanner.kind === "DUPLICATE"
                  ? "중복 확정 차단 (DUPLICATE)"
                  : confirmBanner.kind === "CONFIRMED"
                    ? "발주 확정 완료"
                    : "확정 실패"}
              </p>
              <p className="mt-[2px] text-[11px] leading-[16px] break-words">
                {confirmBanner.text}
                {confirmBanner.originalOrderId
                  ? ` (원 주문 ${shortOrderId(confirmBanner.originalOrderId)})`
                  : ""}
              </p>
              {confirmBanner.kind === "DUPLICATE" && (
                <p className="mt-[4px] text-[11px] font-bold">
                  {remainingSec > 0
                    ? `중복 방지 해제까지 ${remainingSec.toFixed(1)}초`
                    : "중복 방지 창이 해제되었습니다."}
                </p>
              )}
            </div>
          )}

          {/* 워크플로우 액션 버튼 */}
          <div className="grid grid-cols-2 gap-[8px]">
            <button
              type="button"
              data-action="risk"
              disabled={!allowedActions.includes("check_risk") || busyAction !== null}
              onClick={handleCheckRisk}
              className="h-[42px] rounded-[16px] border border-[#0f87c8] bg-[#f3faff] text-[#0f87c8] text-[13px] font-bold disabled:opacity-45"
            >
              {busyAction === "risk" ? "점검 중..." : "위험 점검"}
            </button>
            <button
              type="button"
              data-action="confirm"
              disabled={busyAction !== null}
              onClick={handleConfirm}
              className={`h-[42px] rounded-[16px] text-[13px] font-bold transition-colors disabled:opacity-50 ${
                allowedActions.includes("confirm")
                  ? "bg-black text-white"
                  : isLocked
                    ? "bg-[#333] text-white"
                    : "bg-[#d8dde2] text-[#555]"
              }`}
            >
              {busyAction === "confirm" ? "확정 중..." : "발주 확정"}
            </button>
          </div>
        </div>
      ) : null}

      {/* 검색 + 카테고리 필터 */}
      <div className="bg-white border border-[#ebebeb] rounded-[20px] p-[14px] flex flex-col gap-[10px]">
        <div className="flex items-center justify-between">
          <span className="text-[#333] text-[13px] font-bold">
            {activeDraft ? "초안 품목 수량 조정" : "선택 추천안 품목 미리보기"}
          </span>
          <span className="text-[#666] text-[11px]">{displayItems.length}품목</span>
        </div>

        <div className="bg-[#f6f7f9] border border-[#e3e5e8] rounded-[18px] flex items-center px-[12px] h-[36px] gap-[6px]">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
            <circle cx="6" cy="6" r="5" stroke="#999" strokeWidth="1.3" />
            <line x1="10" y1="10" x2="13" y2="13" stroke="#999" strokeWidth="1.3" strokeLinecap="round" />
          </svg>
          <input
            type="text"
            className="flex-1 text-[12px] text-[#333] bg-transparent outline-none placeholder:text-[#999]"
            placeholder="품목명 검색"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <div className="flex items-center gap-[5px] overflow-x-auto pb-[2px]">
          {CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategory(cat)}
              className={`px-[11px] py-[5px] rounded-full text-[11px] whitespace-nowrap shrink-0 transition-colors ${
                category === cat
                  ? "bg-[#3caadd] text-white font-bold"
                  : "border border-[#d8d8d8] text-[#555]"
              }`}
            >
              {cat}
            </button>
          ))}
        </div>

        {/* 품목 카드 리스트 */}
        <div className="flex flex-col gap-[8px]">
          {displayItems.length === 0 ? (
            <div className="py-[20px] text-center text-[12px] text-[#888]">
              조건에 맞는 품목이 없습니다.
            </div>
          ) : (
            displayItems.map((item) => {
              const inv = invByProduct[item.product_id];
              const risk = riskByProduct[item.product_id];
              const ratio = item.baseline_quantity
                ? Math.round((item.quantity / item.baseline_quantity) * 100)
                : 0;
              const inputValue = inputDrafts[item.product_id] ?? String(item.quantity);

              return (
                <div
                  key={item.product_id}
                  className="bg-[#f8f9fb] border border-[#eceff2] rounded-[16px] px-[12px] py-[10px] flex items-center justify-between gap-[8px]"
                >
                  <div className="flex items-center gap-[10px] min-w-0 flex-1">
                    <div className="w-[42px] h-[42px] rounded-[12px] bg-white shrink-0 overflow-hidden border border-[#e6e8eb]">
                      <ProductImage
                        name={item.product_name}
                        className="w-full h-full object-cover"
                      />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-[5px]">
                        <p className="text-[#222] text-[13px] font-bold leading-[18px] truncate">
                          {item.product_name}
                        </p>
                        {risk && (
                          <span
                            className={`text-[9px] font-bold px-[5px] py-[1px] rounded-full shrink-0 ${
                              risk.risk_type === "SHORTAGE"
                                ? "bg-[#ffece6] text-[#d94324]"
                                : "bg-[#fff4d6] text-[#9b6400]"
                            }`}
                          >
                            {risk.risk_type === "SHORTAGE" ? "품절 위험" : "폐기 위험"}
                          </span>
                        )}
                      </div>
                      <p className="text-[#636363] text-[11px] leading-[16px] truncate">
                        재고{" "}
                        <span className={inv?.at_risk ? "font-bold text-[#ff522c]" : "font-bold"}>
                          {inv ? inv.on_hand_qty : "-"}
                        </span>
                        개 · 추천 {item.baseline_quantity}개 ({ratio}%)
                      </p>
                      <p className="text-[#0f87c8] text-[11px] font-bold">
                        {formatWon(item.unit_price)}
                      </p>
                    </div>
                  </div>

                  {/* 수량 스테퍼 + 직접 입력 */}
                  {activeDraft ? (
                    <div className="flex items-center gap-[4px] shrink-0">
                      <button
                        type="button"
                        disabled={isLocked || item.quantity <= 0 || busyAction !== null}
                        aria-label={`${item.product_name} 수량 감소`}
                        onClick={() => handlePatchQuantity(item.product_id, item.quantity - 1)}
                        className="w-[24px] h-[24px] rounded-full border border-[#ccc] bg-white flex items-center justify-center text-[#555] text-[13px] font-bold disabled:opacity-40"
                      >
                        −
                      </button>
                      <input
                        type="number"
                        min={0}
                        max={MAX_QUANTITY}
                        disabled={isLocked}
                        aria-label={`${item.product_name} 발주 수량`}
                        data-product={item.product_id}
                        value={inputValue}
                        onChange={(e) => {
                          const raw = e.target.value;
                          setInputDrafts((prev) => ({ ...prev, [item.product_id]: raw }));
                          if (raw.trim() === "") return;
                          const parsed = Number(raw);
                          if (Number.isInteger(parsed) && parsed >= 0 && parsed <= MAX_QUANTITY) {
                            handlePatchQuantity(item.product_id, parsed);
                          }
                        }}
                        onBlur={() => {
                          const parsed = Math.floor(Number(inputValue) || 0);
                          const clamped = Math.min(MAX_QUANTITY, Math.max(0, parsed));
                          setInputDrafts((prev) => ({
                            ...prev,
                            [item.product_id]: String(clamped),
                          }));
                          handlePatchQuantity(item.product_id, clamped);
                        }}
                        className="w-[46px] h-[26px] text-center text-[13px] font-bold text-black bg-white border border-[#d6d9dd] rounded-[8px]"
                      />
                      <button
                        type="button"
                        disabled={isLocked || item.quantity >= MAX_QUANTITY || busyAction !== null}
                        aria-label={`${item.product_name} 수량 증가`}
                        onClick={() => handlePatchQuantity(item.product_id, item.quantity + 1)}
                        className="w-[24px] h-[24px] rounded-full bg-[#2892c2] flex items-center justify-center text-white text-[13px] font-bold disabled:opacity-40"
                      >
                        +
                      </button>
                    </div>
                  ) : (
                    <span className="font-bold text-[14px] text-[#222] shrink-0">
                      {item.quantity}개
                    </span>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 최근 발주 내역 */}
      <div className="bg-white border border-[#ebebeb] rounded-[20px] px-[16px] py-[14px] flex flex-col gap-[10px]">
        <div className="flex items-center justify-between">
          <span className="text-[#333] text-[13px] font-bold">최근 발주</span>
          <span className="text-[#787878] text-[11px]">{recentOrders.length}건</span>
        </div>

        {recentOrders.length === 0 ? (
          <div className="py-[18px] text-center text-[12px] text-[#888]">
            최근 발주 내역이 없습니다.
          </div>
        ) : (
          <div className="flex flex-col gap-[8px]">
            {recentOrders.map((order) => {
              const isCurrent = activeDraft?.draft_order_id === order.draft_order_id;
              return (
                <button
                  key={order.draft_order_id}
                  type="button"
                  onClick={() => handleOpenRecentOrder(order)}
                  className={`w-full text-left rounded-[14px] px-[12px] py-[10px] border transition-colors ${
                    isCurrent
                      ? "bg-[#f3faff] border-[#38a9d7]"
                      : "bg-[#f8f9fa] border-[#eceff2]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-[8px]">
                    <div className="flex items-center gap-[6px] min-w-0">
                      <span className="font-mono text-[11px] font-bold text-[#222]">
                        #{shortOrderId(order.draft_order_id)}
                      </span>
                      <span className="text-[11px] text-[#555] truncate">
                        {order.option_label ?? "직접 입력"}
                      </span>
                    </div>
                    <span
                      className={`text-[10px] font-bold px-[7px] py-[2px] rounded-full shrink-0 ${
                        order.status === "CONFIRMED"
                          ? "bg-[#eaf7ef] text-[#2d8f4e]"
                          : order.status === "RISK_CHECKED"
                            ? "bg-[#eaf6ff] text-[#0f87c8]"
                            : "bg-[#f0f1f3] text-[#666]"
                      }`}
                    >
                      {STATUS_KR[order.status]} · v{order.version}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-[#666] mt-[4px]">
                    <span>
                      {order.total_quantity.toLocaleString("ko-KR")}개 ·{" "}
                      <span className="font-bold text-[#222]">{formatWon(order.total_amount)}</span>
                    </span>
                    <span className="text-[10px] text-[#888]">
                      {formatDateTime(order.confirmed_at ?? order.created_at)}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <Toast message={toast} onDismiss={() => setToast(null)} />
    </div>
  );
}
