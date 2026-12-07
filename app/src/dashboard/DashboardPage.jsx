import { useCallback, useState } from "react";
import en from "@shopify/polaris/locales/en.json";
import { AppProvider, Banner, BlockStack, InlineGrid, Page, SkeletonBodyText, SkeletonDisplayText, Card } from "@shopify/polaris";
import { useAppBridge } from "@shopify/app-bridge-react";
import { useLiveDashboard } from "./hooks/useLiveDashboard";
import { downloadReport } from "./api/dashboardClient";
import { HeaderBar } from "./components/HeaderBar";
import { GrowthBanner } from "./components/GrowthBanner";
import { KpiCards } from "./components/KpiCards";
import { ImprovementProgressCard, PlanUsageCard, ReadinessTrendCard } from "./components/ProgressCards";
import { ImprovementAreasCard, RecentActivityCard, TopProductsCard } from "./components/BottomCards";

function Loading() {
  return (
    <BlockStack gap="400">
      {[0, 1, 2].map((i) => (
        <Card key={i}>
          <SkeletonDisplayText size="small" />
          <SkeletonBodyText lines={3} />
        </Card>
      ))}
    </BlockStack>
  );
}

function DashboardInner({ backendUrl }) {
  const shopify = useAppBridge();
  const [range, setRange] = useState(30);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState(null);

  const getToken = useCallback(() => shopify.idToken(), [shopify]);
  const { snapshot, status, problem } = useLiveDashboard({ backendUrl, getToken, range });

  const onExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      await downloadReport({ backendUrl, token: await getToken(), range });
    } catch (e) {
      setExportError(e.message);
    } finally {
      setExporting(false);
    }
  };

  return (
    <Page fullWidth>
      <BlockStack gap="400">
        <HeaderBar
          shopName={snapshot?.shop_name}
          status={status}
          generatedAt={snapshot?.generated_at}
          range={range}
          onRange={setRange}
          onExport={onExport}
          exporting={exporting}
        />
        {(problem || exportError) && (
          <Banner tone="warning" title="Live data hiccup">{exportError ?? problem}</Banner>
        )}
        {!snapshot ? (
          <Loading />
        ) : (
          <>
            <GrowthBanner banner={snapshot.banner} range={snapshot.range_days} />
            <KpiCards kpis={snapshot.kpis} />
            <InlineGrid columns={{ xs: 1, md: 2, xl: ["oneThird", "oneThird", "oneThird"] }} gap="400">
              <ImprovementProgressCard progress={snapshot.progress} />
              <PlanUsageCard usage={snapshot.usage} />
              <ReadinessTrendCard trend={snapshot.trend} />
            </InlineGrid>
            <InlineGrid columns={{ xs: 1, md: 2, xl: ["oneThird", "oneThird", "oneThird"] }} gap="400">
              <ImprovementAreasCard areas={snapshot.areas} />
              <RecentActivityCard activity={snapshot.activity} source={snapshot.activity_source} />
              <TopProductsCard products={snapshot.top_products} />
            </InlineGrid>
          </>
        )}
      </BlockStack>
    </Page>
  );
}

export function DashboardPage(props) {
  return (
    <AppProvider i18n={en}>
      <DashboardInner {...props} />
    </AppProvider>
  );
}
