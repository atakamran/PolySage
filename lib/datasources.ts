// Markets, news, leaderboard fetching. Falls back to realistic mock data
// when no API keys / network are configured so the app works out of the box.
import { config } from "./config";
import type { Market, Trader } from "./types";

const MOCK_MARKETS: Market[] = [
  { id: "m-fed-cut", question: "Will the Fed cut rates at the next FOMC meeting?", category: "Economics", yesPrice: 0.62, noPrice: 0.38, volume24h: 1_240_000, liquidity: 480_000, endDate: "2026-07-29" },
  { id: "m-btc-100k", question: "Will Bitcoin close above $120,000 this quarter?", category: "Crypto", yesPrice: 0.41, noPrice: 0.59, volume24h: 2_980_000, liquidity: 1_100_000, endDate: "2026-09-30" },
  { id: "m-election-turnout", question: "Will voter turnout exceed 65% in the upcoming election?", category: "Politics", yesPrice: 0.55, noPrice: 0.45, volume24h: 870_000, liquidity: 320_000, endDate: "2026-11-03" },
  { id: "m-ai-bill", question: "Will the AI Safety Act pass the Senate before year end?", category: "Politics", yesPrice: 0.28, noPrice: 0.72, volume24h: 540_000, liquidity: 210_000, endDate: "2026-12-31" },
  { id: "m-spacex", question: "Will SpaceX complete a crewed Mars flyby announcement this year?", category: "Science", yesPrice: 0.12, noPrice: 0.88, volume24h: 310_000, liquidity: 90_000, endDate: "2026-12-31" },
  { id: "m-oscars", question: "Will the Best Picture frontrunner win at the Oscars?", category: "Culture", yesPrice: 0.71, noPrice: 0.29, volume24h: 420_000, liquidity: 150_000, endDate: "2027-03-10" },
  { id: "m-eth-etf", question: "Will a new spot ETH staking ETF be approved this quarter?", category: "Crypto", yesPrice: 0.48, noPrice: 0.52, volume24h: 1_560_000, liquidity: 600_000, endDate: "2026-09-30" },
  { id: "m-gdp", question: "Will US GDP growth beat 2.5% this quarter?", category: "Economics", yesPrice: 0.44, noPrice: 0.56, volume24h: 680_000, liquidity: 240_000, endDate: "2026-08-30" },
];

const MOCK_TRADERS: Trader[] = [
  { rank: 1, address: "0x7a3f...9c21", handle: "0xAlpha", pnl: 482_300, winRate: 0.71, trades: 1840, copied: true },
  { rank: 2, address: "0x1b88...4def", handle: "WhaleEye", pnl: 318_700, winRate: 0.66, trades: 920, copied: false },
  { rank: 3, address: "0x9c12...7a34", handle: "Polyquant", pnl: 254_100, winRate: 0.64, trades: 2310, copied: true },
  { rank: 4, address: "0x4e56...11bb", handle: "EdgeHunter", pnl: 198_400, winRate: 0.62, trades: 560, copied: false },
  { rank: 5, address: "0xaa01...88cc", handle: "MacroMaxi", pnl: 167_900, winRate: 0.69, trades: 410, copied: false },
];

export async function fetchMarkets(): Promise<Market[]> {
  if (!config.polymarketGammaApi) return MOCK_MARKETS;
  try {
    const res = await fetch(
      `${config.polymarketGammaApi}/markets?closed=false&limit=20&order=volume24hr&ascending=false`,
      { next: { revalidate: 60 } }
    );
    if (!res.ok) throw new Error(`status ${res.status}`);
    const raw = await res.json();
    const markets: Market[] = (Array.isArray(raw) ? raw : raw.data ?? [])
      .map((m: any): Market | null => {
        const outcomes = safeParse(m.outcomePrices);
        const yes = outcomes ? Number(outcomes[0]) : NaN;
        if (!m.question || isNaN(yes)) return null;
        return {
          id: String(m.id ?? m.conditionId ?? m.slug),
          question: m.question,
          category: m.category ?? m.groupItemTitle ?? "General",
          yesPrice: yes,
          noPrice: Math.round((1 - yes) * 1000) / 1000,
          volume24h: Number(m.volume24hr ?? m.volume ?? 0),
          liquidity: Number(m.liquidity ?? 0),
          endDate: m.endDate ?? m.end_date_iso ?? "",
          url: m.slug ? `https://polymarket.com/event/${m.slug}` : undefined,
        };
      })
      .filter(Boolean) as Market[];
    return markets.length ? markets : MOCK_MARKETS;
  } catch {
    return MOCK_MARKETS;
  }
}

export async function fetchLeaderboard(): Promise<Trader[]> {
  // Polymarket has no stable public leaderboard API; use curated mock.
  return MOCK_TRADERS;
}

export async function fetchNews(query: string): Promise<string> {
  if (!config.newsApiKey) return "";
  try {
    const res = await fetch(
      `https://newsapi.org/v2/everything?q=${encodeURIComponent(query)}&sortBy=publishedAt&pageSize=5&apiKey=${config.newsApiKey}`
    );
    if (!res.ok) return "";
    const data = await res.json();
    return (data.articles ?? [])
      .map((a: any) => `- ${a.title} (${a.source?.name})`)
      .join("\n");
  } catch {
    return "";
  }
}

function safeParse(v: any): any[] | null {
  if (Array.isArray(v)) return v;
  if (typeof v === "string") {
    try {
      return JSON.parse(v);
    } catch {
      return null;
    }
  }
  return null;
}
