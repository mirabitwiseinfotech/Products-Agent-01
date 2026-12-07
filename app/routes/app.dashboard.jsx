import { useLoaderData } from "react-router";
import polarisStyles from "@shopify/polaris/build/esm/styles.css?url";
import { authenticate } from "../shopify.server";
import { DashboardPage } from "../src/dashboard/DashboardPage";

// Only passes the Python backend address to the browser. All data comes from Python.
export const loader = async ({ request }) => {
  await authenticate.admin(request);
  return { backendUrl: process.env.PYTHON_BACKEND_URL || "http://localhost:8000" };
};

export const links = () => [{ rel: "stylesheet", href: polarisStyles }];

export default function DashboardRoute() {
  const { backendUrl } = useLoaderData();
  return <DashboardPage backendUrl={backendUrl} />;
}
