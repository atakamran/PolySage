// Claude AI signal engine (the brain).
// Estimates true probability + confidence for each market.
import Anthropic from "@anthropic-ai/sdk";
import { config } from "./config";
import { fetchNews } from "./datasources";
import type { Market, Signal } from "./types";

const SYSTEM_PROMPT = `You are a disciplined prediction-market analyst for PolySage.
For each market you receive the question, current market-implied probability of YES,
recent news headlines, and metadata. Estimate the TRUE probability of YES as calibrated
as you can. Be humble: most markets are efficient. Only express high confidence when news
or base rates give a genuine edge.

Return STRICT JSON, no prose, in this exact shape:
{
  "trueProbability": <0..1>,
  "confidence": <0..1>,
  "rationale": "<one or two sentences>"
}`;

function mockSignal(market: Market): Signal {
  // Deterministic-ish mock: nudge toward a small random edge so the UI is alive.
  const noise = (hashString(market.id) % 21 - 10) / 100; // -0.10..0.10
  const trueProb = clamp(market.yesPrice + noise, 0.02, 0.98);
  return buildSignal(market, trueProb, 0.55 + Math.abs(noise) * 2, "Mock estimate (no ANTHROPIC_API_KEY set).", "");
}

export async function generateSignal(market: Market): Promise<Signal> {
  if (!config.anthropicApiKey) return mockSignal(market);

  const news = await fetchNews(market.question);
  const client = new Anthropic({ apiKey: config.anthropicApiKey });

  const userMsg = `MARKET: ${market.question}
CATEGORY: ${market.category}
MARKET-IMPLIED P(YES): ${(market.yesPrice * 100).toFixed(1)}%
24H VOLUME: $${market.volume24h.toLocaleString()}
RESOLVES: ${market.endDate}
RECENT NEWS:
${news || "(no headlines available)"}

Estimate the true probability of YES.`;

  try {
    const resp = await client.messages.create({
      model: config.model,
      max_tokens: 400,
      system: SYSTEM_PROMPT,
      messages: [{ role: "user", content: userMsg }],
    });
    const text = resp.content
      .filter((b) => b.type === "text")
      .map((b: any) => b.text)
      .join("");
    const json = extractJson(text);
    const trueProb = clamp(Number(json.trueProbability), 0.01, 0.99);
    const confidence = clamp(Number(json.confidence), 0, 1);
    return buildSignal(market, trueProb, confidence, json.rationale ?? "", news);
  } catch (err: any) {
    const s = mockSignal(market);
    s.rationale = `Claude error (${err?.message ?? "unknown"}); used mock.`;
    return s;
  }
}

export async function generateSignals(markets: Market[]): Promise<Signal[]> {
  const out: Signal[] = [];
  for (const m of markets) {
    out.push(await generateSignal(m));
  }
  // best edge first
  return out.sort((a, b) => b.edge * b.confidence - a.edge * a.confidence);
}

function buildSignal(market: Market, trueProb: number, confidence: number, rationale: string, news: string): Signal {
  // Decide side: bet YES if we think YES is underpriced, else NO.
  const yesEdge = trueProb - market.yesPrice;
  const side: "YES" | "NO" = yesEdge >= 0 ? "YES" : "NO";
  const marketProb = side === "YES" ? market.yesPrice : market.noPrice;
  const ourProb = side === "YES" ? trueProb : 1 - trueProb;
  const edge = ourProb - marketProb;
  return {
    marketId: market.id,
    question: market.question,
    side,
    trueProbability: trueProb,
    marketProbability: market.yesPrice,
    edge: Math.round(edge * 1000) / 1000,
    confidence: Math.round(clamp(confidence, 0, 1) * 100) / 100,
    rationale,
    newsSummary: news || undefined,
    createdAt: new Date().toISOString(),
  };
}

function extractJson(text: string): any {
  const match = text.match(/\{[\s\S]*\}/);
  if (!match) throw new Error("no JSON in response");
  return JSON.parse(match[0]);
}

function clamp(n: number, lo: number, hi: number): number {
  if (isNaN(n)) return lo;
  return Math.max(lo, Math.min(hi, n));
}

function hashString(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h;
}
