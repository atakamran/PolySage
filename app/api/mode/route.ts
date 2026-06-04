import { NextResponse } from "next/server";
import { setMode } from "@/lib/store";
import type { Mode } from "@/lib/types";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const { mode } = await req.json();
  if (!["paper", "test", "live"].includes(mode))
    return NextResponse.json({ error: "invalid mode" }, { status: 400 });
  const state = setMode(mode as Mode);
  return NextResponse.json({ state });
}
