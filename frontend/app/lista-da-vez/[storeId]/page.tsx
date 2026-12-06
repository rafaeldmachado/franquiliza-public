import { FloorSession } from "@/components/workspace/queue-floor";

export const metadata = {
  title: "Lista da vez · Franquiliza",
  robots: { index: false },
};

export default async function FloorPage({
  params,
}: {
  params: Promise<{ storeId: string }>;
}) {
  const { storeId } = await params;
  return <FloorSession key={storeId} storeId={storeId} />;
}
