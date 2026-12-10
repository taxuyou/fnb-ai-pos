import { useConsole } from "../ConsoleContext";
import { lazy } from "react";
const OverviewStats = lazy(() => import("./OverviewStats"));
import RealtimeStatus from "./MainContent/RealtimeStatus";
import OrderManagement from "./MainContent/OrderManagement";
import PromotionInfo from "./MainContent/PromotionInfo";
const AiPerformance = lazy(() => import("./MainContent/AiPerformance"));
import AiValidation from "./MainContent/AiValidation";
import AlarmSettings from "./MainContent/AlarmSettings";
import { OutOfScopeNotice } from "./Common";
export default function MainContent({
  onBriefing,
}: {
  onBriefing: () => void;
}) {
  const { page } = useConsole();
  switch (page) {
    case "overview":
      return <OverviewStats onBriefing={onBriefing} />;
    case "inventory":
    case "realtime":
      return <RealtimeStatus key={page} />;
    case "orders":
      return <OrderManagement />;
    case "alerts":
      return <AlarmSettings />;
    case "performance":
      return <AiPerformance />;
    case "promotions":
      return <PromotionInfo />;
    case "validation":
      return <AiValidation />;
    case "benchmark":
      return (
        <OutOfScopeNotice>
          <p>점포 간 비교는 본사 권한 전용입니다.</p>
          <a href="/hq/">본사 콘솔로 이동 ↗</a>
        </OutOfScopeNotice>
      );
  }
}
