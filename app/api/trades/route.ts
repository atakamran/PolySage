import { NextResponse } from "next/server";
import { readTrades } from "@/lib/store";

export const dynamic = "force-dynamic";

export async function GET() {
  return NextResponse.json({ trades: readTrades().slice(0, 100) });
}
