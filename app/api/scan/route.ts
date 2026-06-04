import { NextResponse } from "next/server";
import { runScan } from "@/lib/bot";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

export async function POST() {
  try {
    const report = await runScan();
    return NextResponse.json(report);
  } catch (err: any) {
    return NextResponse.json({ error: err?.message ?? "scan failed" }, { status: 500 });
  }
}
