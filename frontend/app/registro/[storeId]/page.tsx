import { AttendanceKiosk } from "@/components/workspace/attendance-kiosk";

export default async function Page({
  params,
}: {
  params: Promise<{ storeId: string }>;
}) {
  const { storeId } = await params;
  return <AttendanceKiosk storeId={storeId} />;
}
