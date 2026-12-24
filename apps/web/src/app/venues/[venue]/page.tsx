import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { VenueDeepDiveClient } from "@/components/venues/VenueDeepDiveClient";
import { loadVenueDeepDiveState } from "@/lib/supabase/queries";
import { isValidVenue, VENUES, VENUE_BY_ID } from "@/lib/venues";

export const revalidate = 15;

export function generateStaticParams() {
  return VENUES.map((v) => ({ venue: v.id }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ venue: string }>;
}): Promise<Metadata> {
  const { venue } = await params;
  if (!isValidVenue(venue)) {
    return { title: "Venue Not Found" };
  }
  const meta = VENUE_BY_ID[venue];
  return {
    title: `${meta.label} (${meta.quoteCurrency})`,
    description: `Live paper-trading telemetry, 1Min candlesticks, equity curve, and read-only execution ledger for ${meta.label}.`,
  };
}

export default async function VenueDeepDivePage({
  params,
}: {
  params: Promise<{ venue: string }>;
}) {
  const { venue } = await params;
  if (!isValidVenue(venue)) {
    notFound();
  }

  const data = await loadVenueDeepDiveState(venue);

  return (
    <Suspense fallback={<div className="min-h-screen bg-[#11141A]" />}>
      <VenueDeepDiveClient data={data} />
    </Suspense>
  );
}
