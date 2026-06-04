import { NextResponse } from "next/server";
import { fetchCryptoMarkets } from "@/lib/datasources";

export const dynamic = "force-dynamic";

export async function GET() {
    const markets = await fetchCryptoMarkets();
    return NextResponse.json({
        markets: markets.sort((a, b) => b.volume24h - a.volume24h),
    });
}
