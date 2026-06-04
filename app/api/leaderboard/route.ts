import { NextResponse } from "next/server";
import { fetchLeaderboard } from "@/lib/datasources";

export const dynamic = "force-dynamic";

export async function GET() {
  return NextResponse.json({ traders: await fetchLeaderboard() });
}
