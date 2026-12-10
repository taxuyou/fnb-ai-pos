import { useCallback, useEffect, useMemo, useState } from "react";
import { EmptyCard, ErrorBanner, LoadingCard } from "../components/OutOfScopeNotice";
import { formatApiError, getStoreInventory } from "../../lib/api";
import { formatNum } from "../../lib/format";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import type { StoreInventory, StoreInventoryItem } from "../../types/api";

interface StoreInventoryBundle {
  store_id: string;
  store_name: string;
  region: string;
  inventory: StoreInventory;
  riskCount: number;
}

interface FlatInventoryRow extends StoreInventoryItem {
  store_id: string;
  store_name: string;
  region: string;
}

export function InventoryPage() {
  const { filteredStores, filterLabel, loading: hqLoading, error: hqError, refresh: refreshHq } =
    useStoreFilter();

  const [bundles, setBundles] = useState<StoreInventoryBundle[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"risk" | "all" | "store">("risk");
  const [categoryFilter, setCategoryFilter] = useState<string>("전체");

  const storeIdsKey = useMemo(
    () => filteredStores.map((s) => s.store_id).join(","),
    [filteredStores],
  );

  const loadInventories = useCallback(async () => {
    if (filteredStores.length === 0) {
      setBundles([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const results = await Promise.all(
        filteredStores.map(async (store) => {
          const inv = await getStoreInventory(store.store_id);
          return {
            store_id: store.store_id,
            store_name: store.store_name,
            region: store.region,
            inventory: inv,
            riskCount: inv.items.filter((it) => it.at_risk).length,
          };
        }),
      );
      setBundles(results);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [filteredStores]);

  useEffect(() => {
    if (!hqLoading) {
      void loadInventories();
    }
  }, [hqLoading, storeIdsKey, loadInventories]);

  const flatRows = useMemo<FlatInventoryRow[]>(() => {
    const rows: FlatInventoryRow[] = [];
    for (const b of bundles) {
      for (const item of b.inventory.items) {
        rows.push({
          ...item,
          store_id: b.store_id,
          store_name: b.store_name,
          region: b.region,
        });
      }
    }
    return rows;
  }, [bundles]);

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const r of flatRows) set.add(r.category);
    return ["전체", ...Array.from(set)];
  }, [flatRows]);

  const riskRows = useMemo(
    () =>
      flatRows
        .filter((r) => r.at_risk && (categoryFilter === "전체" || r.category === categoryFilter))
        .sort((a, b) => (a.hours_of_cover ?? 999) - (b.hours_of_cover ?? 999)),
    [flatRows, categoryFilter],
  );

  const filteredAllRows = useMemo(
    () =>
      flatRows
        .filter((r) => categoryFilter === "전체" || r.category === categoryFilter)
        .sort((a, b) => Number(b.at_risk) - Number(a.at_risk) || (a.hours_of_cover ?? 999) - (b.hours_of_cover ?? 999)),
    [flatRows, categoryFilter],
  );

  const totalAtRiskCount = flatRows.filter((r) => r.at_risk).length;
  const storesWithRisk = bundles.filter((b) => b.riskCount > 0).length;
  const uniqueProductCount = new Set(flatRows.map((r) => r.product_id)).size;
  const leadTimeHours = bundles[0]?.inventory.lead_time_hours ?? null;

  return (
    <div data-screen="inventory" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {hqError && <ErrorBanner message={hqError} onRetry={() => void refreshHq()} />}
      {error && <ErrorBanner message={error} onRetry={() => void loadInventories()} />}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
        {[
          {
            label: "취급 품목 수",
            value: loading ? "..." : `${uniqueProductCount}종`,
            color: "#2563eb",
            bg: "#eff6ff",
          },
          {
            label: "소진 위험 항목",
            value: loading ? "..." : `${totalAtRiskCount}건`,
            color: totalAtRiskCount > 0 ? "#dc2626" : "#16a34a",
            bg: totalAtRiskCount > 0 ? "#fef2f2" : "#f0fdf4",
          },
          {
            label: "위험 품목 보유 점포",
            value: loading ? "..." : `${storesWithRisk} / ${bundles.length}곳`,
            color: storesWithRisk > 0 ? "#d97706" : "#16a34a",
            bg: storesWithRisk > 0 ? "#fffbeb" : "#f0fdf4",
          },
          {
            label: "기준 리드타임",
            value: leadTimeHours !== null ? `${leadTimeHours}시간` : "—",
            color: "#334155",
            bg: "#f8fafc",
          },
        ].map((card) => (
          <div
            key={card.label}
            style={{
              padding: 16,
              borderRadius: 16,
              background: card.bg,
              border: `1px solid ${card.color}20`,
            }}
          >
            <div style={{ fontSize: 12, color: "#6b7280", fontWeight: 600 }}>{card.label}</div>
            <div style={{ fontSize: 26, fontWeight: 800, color: card.color, letterSpacing: "-0.03em", marginTop: 2 }}>
              {card.value}
            </div>
          </div>
        ))}
      </div>

      {/* Tabs + Category filter */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
        <div style={{ display: "flex", gap: 8 }}>
          {(
            [
              { key: "risk", label: `소진 위험 품목 (${totalAtRiskCount})` },
              { key: "store", label: `점포별 요약 (${bundles.length})` },
              { key: "all", label: `전체 재고 목록 (${flatRows.length})` },
            ] as const
          ).map((t) => (
            <button
              type="button"
              key={t.key}
              onClick={() => setTab(t.key)}
              style={{
                height: 36,
                padding: "0 16px",
                borderRadius: 999,
                border: tab === t.key ? 0 : "1px solid #e7ebf3",
                background:
                  tab === t.key ? "linear-gradient(135deg, #ff6e00, #e91e8c)" : "#fff",
                color: tab === t.key ? "#fff" : "#374151",
                fontWeight: 700,
                cursor: "pointer",
                fontSize: 13,
              }}
            >
              {t.label}
            </button>
          ))}
        </div>

        {tab !== "store" && (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {categories.map((cat) => (
              <button
                type="button"
                key={cat}
                onClick={() => setCategoryFilter(cat)}
                style={{
                  height: 30,
                  padding: "0 12px",
                  borderRadius: 999,
                  border: categoryFilter === cat ? "1px solid #ff6e00" : "1px solid #e7ebf3",
                  background: categoryFilter === cat ? "#fff3e8" : "#fff",
                  color: categoryFilter === cat ? "#c2410c" : "#4b5563",
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                {cat}
              </button>
            ))}
          </div>
        )}
      </div>

      {loading ? (
        <LoadingCard label="점포별 재고 데이터를 불러오는 중입니다..." />
      ) : tab === "store" ? (
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
            점포별 소진 위험 요약
          </h3>
          <p style={{ margin: "0 0 14px", fontSize: 12, color: "#6b7280" }}>
            {filterLabel} · 소모품은 생산 소진 위험 판정 대상에서 제외됩니다.
          </p>

          {bundles.length === 0 ? (
            <EmptyCard label="조회할 점포 재고 데이터가 없습니다." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1.2fr 80px 90px 100px 2fr",
                  gap: 10,
                  padding: "8px 12px",
                  background: "#f9fafb",
                  borderRadius: 10,
                  fontSize: 11,
                  fontWeight: 700,
                  color: "#6b7280",
                }}
              >
                <div>점포명</div>
                <div>지역</div>
                <div style={{ textAlign: "right" }}>전체 품목</div>
                <div style={{ textAlign: "right" }}>소진 위험</div>
                <div>위험 품목 목록</div>
              </div>
              {bundles.map((b) => {
                const risky = b.inventory.items.filter((i) => i.at_risk);
                return (
                  <div
                    key={b.store_id}
                    style={{
                      display: "grid",
                      gridTemplateColumns: "1.2fr 80px 90px 100px 2fr",
                      gap: 10,
                      padding: "10px 12px",
                      borderRadius: 12,
                      background: b.riskCount > 0 ? "#fef2f2" : "#fff",
                      border: `1px solid ${b.riskCount > 0 ? "#fecaca" : "#e7ebf3"}`,
                      alignItems: "center",
                      fontSize: 13,
                    }}
                  >
                    <div style={{ fontWeight: 800, color: "#111827" }}>{b.store_name}</div>
                    <div style={{ color: "#6b7280", fontSize: 12 }}>{b.region}</div>
                    <div style={{ textAlign: "right", color: "#374151" }}>
                      {b.inventory.items.length}개
                    </div>
                    <div
                      style={{
                        textAlign: "right",
                        fontWeight: 800,
                        color: b.riskCount > 0 ? "#dc2626" : "#16a34a",
                      }}
                    >
                      {b.riskCount}개
                    </div>
                    <div style={{ fontSize: 12, color: "#4b5563" }}>
                      {risky.length > 0
                        ? risky.map((r) => `${r.product_name}(${r.on_hand_qty}개)`).join(", ")
                        : "위험 품목 없음"}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div
          style={{
            background: "#fff",
            border: "1px solid #e7ebf3",
            borderRadius: 20,
            boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
            padding: 20,
          }}
        >
          <h3 style={{ margin: "0 0 4px", fontSize: 17, fontWeight: 800, color: "#111827" }}>
            {tab === "risk" ? "소진 위험 품목 목록" : "점포별 전체 품목 재고"}
          </h3>
          <p style={{ margin: "0 0 14px", fontSize: 12, color: "#6b7280" }}>
            {filterLabel} · 최근 판매 속도 기준 현재고 및 커버 시간
          </p>

          {(tab === "risk" ? riskRows : filteredAllRows).length === 0 ? (
            <EmptyCard
              label={
                tab === "risk"
                  ? "현재 소진 위험 품목이 없습니다."
                  : "표시할 재고 품목이 없습니다."
              }
            />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 540, overflowY: "auto" }}>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1.1fr 1.2fr 84px 80px 80px 80px 90px 76px",
                  gap: 8,
                  padding: "8px 12px",
                  background: "#f9fafb",
                  borderRadius: 10,
                  fontSize: 11,
                  fontWeight: 700,
                  color: "#6b7280",
                }}
              >
                <div>점포</div>
                <div>품목</div>
                <div>분류</div>
                <div style={{ textAlign: "right" }}>현재고</div>
                <div style={{ textAlign: "right" }}>안전재고</div>
                <div style={{ textAlign: "right" }}>시간당 판매</div>
                <div style={{ textAlign: "right" }}>커버 시간</div>
                <div style={{ textAlign: "center" }}>위험</div>
              </div>
              {(tab === "risk" ? riskRows : filteredAllRows).map((row) => (
                <div
                  key={`${row.store_id}-${row.product_id}`}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1.1fr 1.2fr 84px 80px 80px 80px 90px 76px",
                    gap: 8,
                    padding: "9px 12px",
                    borderRadius: 10,
                    background: row.at_risk ? "#fef2f2" : "#fff",
                    border: `1px solid ${row.at_risk ? "#fecaca" : "#f1f5f9"}`,
                    alignItems: "center",
                    fontSize: 12,
                  }}
                >
                  <div style={{ fontWeight: 700, color: "#111827" }}>{row.store_name}</div>
                  <div style={{ fontWeight: 700, color: "#111827" }}>{row.product_name}</div>
                  <div style={{ color: "#6b7280" }}>{row.category}</div>
                  <div
                    style={{
                      textAlign: "right",
                      fontWeight: 800,
                      color: row.at_risk ? "#dc2626" : "#111827",
                    }}
                  >
                    {formatNum(row.on_hand_qty)}개
                  </div>
                  <div style={{ textAlign: "right", color: "#4b5563" }}>
                    {formatNum(row.safety_stock_qty)}개
                  </div>
                  <div style={{ textAlign: "right", color: "#4b5563" }}>
                    {row.hourly_pace.toFixed(1)}개
                  </div>
                  <div style={{ textAlign: "right", fontWeight: 700, color: row.at_risk ? "#dc2626" : "#374151" }}>
                    {row.hours_of_cover !== null ? `${row.hours_of_cover.toFixed(1)}시간` : "—"}
                  </div>
                  <div style={{ textAlign: "center" }}>
                    <span
                      style={{
                        padding: "2px 8px",
                        borderRadius: 999,
                        fontSize: 10,
                        fontWeight: 800,
                        background: row.at_risk ? "#fee2e2" : "#f0fdf4",
                        color: row.at_risk ? "#dc2626" : "#16a34a",
                      }}
                    >
                      {row.at_risk ? "위험" : "안정"}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
