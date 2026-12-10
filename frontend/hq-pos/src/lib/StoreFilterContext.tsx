import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { formatApiError, getHqAlerts, getHqStores, getHqSummary } from "./api";
import type { HqAlertItem, HqStoreRow, HqSummary } from "../types/api";

export type StoreFilter = "all" | { storeId: string } | { region: string };

export interface ToastMessage {
  id: number;
  kind: "info" | "success" | "error";
  text: string;
}

interface HqContextValue {
  filter: StoreFilter;
  setFilter: (next: StoreFilter) => void;
  stores: HqStoreRow[];
  filteredStores: HqStoreRow[];
  regions: string[];
  summary: HqSummary | null;
  openAlerts: HqAlertItem[];
  latestBizDate: string | null;
  selectedStoreId: string;
  filterLabel: string;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  toast: ToastMessage | null;
  showToast: (text: string, kind?: ToastMessage["kind"]) => void;
  dismissToast: () => void;
}

const STORAGE_KEY = "hq_store_filter_v1";

function loadSavedFilter(): StoreFilter {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return "all";
    const parsed: unknown = JSON.parse(raw);
    if (parsed === "all") return "all";
    if (parsed && typeof parsed === "object") {
      if ("storeId" in parsed && typeof (parsed as { storeId: unknown }).storeId === "string") {
        return { storeId: (parsed as { storeId: string }).storeId };
      }
      if ("region" in parsed && typeof (parsed as { region: unknown }).region === "string") {
        return { region: (parsed as { region: string }).region };
      }
    }
  } catch {
    // Ignore storage read failures.
  }
  return "all";
}

const StoreFilterContext = createContext<HqContextValue>({
  filter: "all",
  setFilter: () => {},
  stores: [],
  filteredStores: [],
  regions: [],
  summary: null,
  openAlerts: [],
  latestBizDate: null,
  selectedStoreId: "",
  filterLabel: "전체 점포",
  loading: true,
  error: null,
  refresh: async () => {},
  toast: null,
  showToast: () => {},
  dismissToast: () => {},
});

export function StoreFilterProvider({ children }: { children: ReactNode }) {
  const [filter, setFilterState] = useState<StoreFilter>(() => loadSavedFilter());
  const [stores, setStores] = useState<HqStoreRow[]>([]);
  const [summary, setSummary] = useState<HqSummary | null>(null);
  const [openAlerts, setOpenAlerts] = useState<HqAlertItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const setFilter = useCallback((next: StoreFilter) => {
    setFilterState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage write failures.
    }
  }, []);

  const showToast = useCallback((text: string, kind: ToastMessage["kind"] = "info") => {
    const id = Date.now();
    setToast({ id, kind, text });
  }, []);

  const dismissToast = useCallback(() => setToast(null), []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => {
      setToast((curr) => (curr && curr.id === toast.id ? null : curr));
    }, 4500);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [summaryRes, storesRes, alertsRes] = await Promise.all([
        getHqSummary(),
        getHqStores(),
        getHqAlerts({ status: "open", limit: 50 }),
      ]);
      setSummary(summaryRes);
      setStores(storesRes.stores);
      setOpenAlerts(alertsRes.alerts);

      // Reset persisted filter if store/region no longer exists.
      setFilterState((curr) => {
        if (curr === "all") return curr;
        if ("storeId" in curr) {
          return storesRes.stores.some((s) => s.store_id === curr.storeId) ? curr : "all";
        }
        return storesRes.stores.some((s) => s.region === curr.region) ? curr : "all";
      });
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
      document.body.dataset.ready = "true";
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const regions = useMemo(() => {
    const seen = new Set<string>();
    const list: string[] = [];
    for (const s of stores) {
      if (s.region && !seen.has(s.region)) {
        seen.add(s.region);
        list.push(s.region);
      }
    }
    return list;
  }, [stores]);

  const filteredStores = useMemo(() => {
    if (filter === "all") return stores;
    if ("storeId" in filter) return stores.filter((s) => s.store_id === filter.storeId);
    return stores.filter((s) => s.region === filter.region);
  }, [filter, stores]);

  const latestBizDate = useMemo(() => {
    const dates = stores
      .map((s) => s.biz_date)
      .filter((d): d is string => Boolean(d))
      .sort();
    return dates.length > 0 ? dates[dates.length - 1] : null;
  }, [stores]);

  const selectedStoreId = useMemo(() => {
    if (typeof filter === "object" && "storeId" in filter) {
      return filter.storeId;
    }
    return filteredStores[0]?.store_id ?? stores[0]?.store_id ?? "";
  }, [filter, filteredStores, stores]);

  const filterLabel = useMemo(() => {
    if (filter === "all") return `전체 점포 (${stores.length}개)`;
    if ("storeId" in filter) {
      const found = stores.find((s) => s.store_id === filter.storeId);
      return found ? `${found.store_name} (${found.region})` : filter.storeId;
    }
    return `${filter.region} 지역 (${filteredStores.length}개)`;
  }, [filter, stores, filteredStores.length]);

  const value = useMemo<HqContextValue>(
    () => ({
      filter,
      setFilter,
      stores,
      filteredStores,
      regions,
      summary,
      openAlerts,
      latestBizDate,
      selectedStoreId,
      filterLabel,
      loading,
      error,
      refresh,
      toast,
      showToast,
      dismissToast,
    }),
    [
      filter,
      setFilter,
      stores,
      filteredStores,
      regions,
      summary,
      openAlerts,
      latestBizDate,
      selectedStoreId,
      filterLabel,
      loading,
      error,
      refresh,
      toast,
      showToast,
      dismissToast,
    ],
  );

  return <StoreFilterContext.Provider value={value}>{children}</StoreFilterContext.Provider>;
}

export function useStoreFilter() {
  return useContext(StoreFilterContext);
}
