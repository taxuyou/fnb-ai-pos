import { createBrowserRouter, Navigate } from "react-router";
import { Layout } from "./layout/Layout";
import { DashboardPage } from "./pages/DashboardPage";
import { StoreOperationsPage } from "./pages/StoreOperationsPage";
import { SalesAnalysisPage } from "./pages/SalesAnalysisPage";
import { InventoryPage } from "./pages/InventoryPage";
import { ReportsPage } from "./pages/ReportsPage";
import { OrdersPage } from "./pages/OrdersPage";
import { AlertsPage } from "./pages/AlertsPage";

export const router = createBrowserRouter(
  [
    {
      path: "/",
      Component: Layout,
      children: [
        { index: true, Component: DashboardPage },
        { path: "dashboard", Component: DashboardPage },
        { path: "store-ops", Component: StoreOperationsPage },
        { path: "sales", Component: SalesAnalysisPage },
        { path: "inventory", Component: InventoryPage },
        { path: "reports", Component: ReportsPage },
        { path: "orders", Component: OrdersPage },
        { path: "actions", element: <Navigate to="/orders" replace /> },
        { path: "alerts", Component: AlertsPage },
        { path: "*", element: <Navigate to="/" replace /> },
      ],
    },
  ],
  {
    basename: import.meta.env.BASE_URL,
  },
);
