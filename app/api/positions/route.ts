import { NextResponse } from "next/server";
import { readState, resolvePosition } from "@/lib/store";

export const dynamic = "force-dynamic";

export async function GET() {
  return NextResponse.json({ positions: readState().positions });
}

// Manually resolve a paper position (simulate market settlement).
export async function POST(req: Request) {
  const { id, outcome } = await req.json();
  if (!id || !["won", "lost"].includes(outcome))
    return NextResponse.json({ error: "id and outcome (won|lost) required" }, { status: 400 });
  resolvePosition(id, outcome);
  return NextResponse.json({ positions: readState().positions });
}
