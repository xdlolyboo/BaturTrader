import { Suspense } from "react";
import { ShowcaseDashboard } from "@/components/showcase/ShowcaseDashboard";
import { loadGitHubRepoStats } from "@/lib/github";
import { loadInitialShowcaseState } from "@/lib/supabase/queries";

export const revalidate = 15;

export default async function ShowcaseHomePage() {
  const [initialData, github] = await Promise.all([
    loadInitialShowcaseState(),
    loadGitHubRepoStats(),
  ]);

  return (
    <Suspense fallback={<div className="min-h-dvh bg-[#11141A]" />}>
      <ShowcaseDashboard initialData={initialData} github={github} />
    </Suspense>
  );
}
