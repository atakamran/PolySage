import { NextResponse } from "next/server";
import { fetchMarkets } from "@/lib/datasources";

export const dynamic = "force-dynamic";

export async function GET() {
  const markets = await fetchMarkets();
  return NextResponse.json({
    markets: markets.sort((a, b) => b.volume24h - a.volume24h),
  });
}
