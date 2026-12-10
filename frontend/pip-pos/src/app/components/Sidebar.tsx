import { pages, type Page } from "../../types";
import { sidebarIcons } from "../../assets/sidebarIcons";
import menu from "../../assets/sideMenu.svg";
import { useConsole } from "../ConsoleContext";
export default function Sidebar({
  visible,
  toggle,
}: {
  visible: boolean;
  toggle: () => void;
}) {
  const { page, navigate, store, data } = useConsole();
  const rows = Object.keys(pages) as Page[];
  function link(key: Page) {
    const active = key === page;
    const count =
      key === "alerts"
        ? data.alerts.filter((a) => a.status === "OPEN").length
        : key === "inventory"
          ? data.inventory.items.filter((i) => i.at_risk).length
          : 0;
    const icon = sidebarIcons[pages[key]];
    return (
      <button
        key={key}
        data-nav={key}
        aria-current={active ? "page" : undefined}
        onClick={() => navigate(key)}
      >
        <img src={active ? icon.active : icon.default} alt="" />
        {pages[key]}
        {count > 0 && <small>{count}</small>}
      </button>
    );
  }
  return (
    <aside className="pos-sidebar" hidden={!visible}>
      <div className="sidebar-brand">
        <b>샘플 베이커리</b>
        <button onClick={toggle} aria-label="메뉴 접기">
          <img src={menu} alt="" />
        </button>
      </div>
      <div className="greeting">
        <p>환영합니다.</p>
        <strong>{store.name}</strong> 운영 화면
        <p className="muted">{store.region}</p>
      </div>
      <nav aria-label="점주 콘솔 메뉴">
        <small>MAIN</small>
        {rows.slice(0, 6).map(link)}
        <small>SUB</small>
        {rows.slice(6).map(link)}
      </nav>
    </aside>
  );
}
