import { useConsole } from "../ConsoleContext";
import { pages, type Store } from "../../types";
import menu from "../../assets/sideMenu.svg";
export default function DashboardHeader({
  stores,
  selectStore,
  openSidebar,
  openChat,
}: {
  stores: Store[];
  selectStore: (id: string) => void;
  openSidebar?: () => void;
  openChat?: () => void;
}) {
  const { data, store, page, navigate } = useConsole();
  return (
    <header className="pos-header">
      {openSidebar && (
        <button onClick={openSidebar} aria-label="메뉴 열기">
          <img src={menu} width="16" alt="" />
        </button>
      )}
      <h1>{pages[page]}</h1>
      <div className="header-tools">
        <select
          aria-label="점포 선택"
          value={store.id}
          onChange={(e) => selectStore(e.target.value)}
        >
          {stores.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        <span title="최근 영업일">영업일 {data.summary.biz_date}</span>
        <button className="header-alert" onClick={() => navigate("alerts")}>
          알림 {data.alerts.filter((a) => a.status === "OPEN").length}
        </button>
        <a href="/hq/" title="본사 콘솔로 이동" aria-label="본사 콘솔로 이동">
          본사 ↗
        </a>
        {openChat && (
          <button data-chat-open onClick={openChat}>
            PIP AI
          </button>
        )}
      </div>
    </header>
  );
}
