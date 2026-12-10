import { Suspense } from "react";
import { LiveTerminalShell } from "@/components/terminal/LiveTerminalShell";
import { loadInitialShowcaseState } from "@/lib/supabase/queries";

export const revalidate = 15;

export default async function ShowcaseHomePage() {
  const initialData = await loadInitialShowcaseState();

  return (
    <Suspense fallback={<div className="min-h-screen bg-[#F7F8FC]" />}>
      <LiveTerminalShell initialData={initialData} />
    </Suspense>
  );
}
