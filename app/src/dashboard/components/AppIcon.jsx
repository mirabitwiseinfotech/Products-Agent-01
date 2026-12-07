import { Text } from "@shopify/polaris";
import * as Lucide from "lucide-react"; // https://lucide.dev/icons/

/** Lucide icon coloured by a Polaris text tone (stroke uses currentColor). */
export function AppIcon({ icon: Icon, tone = "subdued", size = 20 }) {
  return (
    <Text as="span" tone={tone}>
      <Icon size={size} strokeWidth={2} aria-hidden="true" />
    </Text>
  );
}

export const Icons = {
  Rocket: Lucide.Rocket,
  Package: Lucide.Package,
  CircleCheck: Lucide.CircleCheck,
  Clock: Lucide.Clock,
  Crown: Lucide.Crown,
  ChartPie: Lucide.ChartPie,
  Gauge: Lucide.Gauge,
  TrendingUp: Lucide.TrendingUp,
  Lightbulb: Lucide.Lightbulb,
  Zap: Lucide.Zap,
  Trophy: Lucide.Trophy,
  CalendarDays: Lucide.CalendarDays,
  Download: Lucide.Download,
  ArrowUp: Lucide.ArrowUp,
  ArrowDown: Lucide.ArrowDown,
  ArrowRight: Lucide.ArrowRight,
  Sparkles: Lucide.Sparkles,
  FileText: Lucide.FileText,
  Image: Lucide.Image,
  Search: Lucide.Search,
  Tag: Lucide.Tag,
  Type: Lucide.Type,
  Wifi: Lucide.Wifi,
  WifiOff: Lucide.WifiOff,
  ChartLine: Lucide.ChartLine,
};

export const AREA_ICONS = {
  missing_description: Lucide.FileText,
  missing_images: Lucide.Image,
  weak_seo: Lucide.Search,
  missing_tags: Lucide.Tag,
  poor_title: Lucide.Type,
};
