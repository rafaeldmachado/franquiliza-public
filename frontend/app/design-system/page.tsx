import { notFound } from "next/navigation";
import { DesignWorkbench } from "@/design-system/workbench";

// Local reference workspace only; fixture browsing is never a production auth bypass.
export default function DesignSystemPage() {
  if (process.env.NODE_ENV !== "development" || process.env.FQ_DESIGN_SYSTEM !== "true") notFound();
  return <DesignWorkbench/>;
}
