// Markets, news, leaderboard fetching. Falls back to realistic mock data
// when no API keys / network are configured so the app works out of the box.
import { config } from "./config";
import type { Market, CryptoMarket, Trader } from "./types";

// Near-term crypto + politics markets. Dates are generated relative to "now"
// so the 3-day / 1-week expiry filters always have something to show.
function daysFromNow(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return d.toISOString().slice(0, 10);
}

function buildMockMarkets(): Market[] {
  return [
    { id: "m-btc-week", question: "Will Bitcoin close above $115,000 this week?", category: "Crypto", yesPrice: 0.46, noPrice: 0.54, volume24h: 2_980_000, liquidity: 1_100_000, endDate: daysFromNow(7) },
    { id: "m-eth-3d", question: "Will Ethereum trade above $4,200 in the next 3 days?", category: "Crypto", yesPrice: 0.38, noPrice: 0.62, volume24h: 1_870_000, liquidity: 720_000, endDate: daysFromNow(3) },
    { id: "m-sol-week", question: "Will Solana hold above $180 through the week?", category: "Crypto", yesPrice: 0.57, noPrice: 0.43, volume24h: 940_000, liquidity: 410_000, endDate: daysFromNow(6) },
    { id: "m-fed-3d", question: "Will the Fed signal a rate pause at this week's remarks?", category: "Politics", yesPrice: 0.61, noPrice: 0.39, volume24h: 1_240_000, liquidity: 480_000, endDate: daysFromNow(3) },
    { id: "m-senate-week", question: "Will the Senate pass the spending bill before the weekend?", category: "Politics", yesPrice: 0.44, noPrice: 0.56, volume24h: 870_000, liquidity: 320_000, endDate: daysFromNow(5) },
    { id: "m-doge-3d", question: "Will Dogecoin rally 10%+ in the next 3 days?", category: "Crypto", yesPrice: 0.27, noPrice: 0.73, volume24h: 680_000, liquidity: 290_000, endDate: daysFromNow(3) },
    { id: "m-poll-week", question: "Will the incumbent lead the new national poll this week?", category: "Politics", yesPrice: 0.52, noPrice: 0.48, volume24h: 540_000, liquidity: 210_000, endDate: daysFromNow(7) },
    { id: "m-xrp-week", question: "Will XRP break $2.80 within the week?", category: "Crypto", yesPrice: 0.41, noPrice: 0.59, volume24h: 890_000, liquidity: 390_000, endDate: daysFromNow(6) },
  ];
}

const MOCK_MARKETS: Market[] = buildMockMarkets();

const MOCK_CRYPTO_MARKETS: CryptoMarket[] = [
  { id: "c-btc-120k", token: "BTC", question: "Will Bitcoin close above $120,000 by end of Q3 2026?", category: "Crypto", yesPrice: 0.41, noPrice: 0.59, volume24h: 2_980_000, liquidity: 1_100_000, endDate: "2026-09-30", tradingActivity: "high", recommendedHold: "5m", priceChange1h: 0.023, priceChange24h: 0.051 },
  { id: "c-eth-5k", token: "ETH", question: "Will Ethereum exceed $5,000 this quarter?", category: "Crypto", yesPrice: 0.35, noPrice: 0.65, volume24h: 1_870_000, liquidity: 720_000, endDate: "2026-09-30", tradingActivity: "high", recommendedHold: "5m", priceChange1h: -0.011, priceChange24h: 0.034 },
  { id: "c-sol-300", token: "SOL", question: "Will Solana reach $300 before August 2026?", category: "Crypto", yesPrice: 0.29, noPrice: 0.71, volume24h: 940_000, liquidity: 410_000, endDate: "2026-08-01", tradingActivity: "high", recommendedHold: "5m", priceChange1h: 0.038, priceChange24h: 0.072 },
  { id: "c-btc-dominance", token: "BTC", question: "Will Bitcoin dominance stay above 55% through July?", category: "Crypto", yesPrice: 0.68, noPrice: 0.32, volume24h: 1_320_000, liquidity: 580_000, endDate: "2026-07-31", tradingActivity: "medium", recommendedHold: "1h", priceChange1h: 0.005, priceChange24h: -0.012 },
  { id: "c-eth-etf-staking", token: "ETH", question: "Will a spot ETH staking ETF be approved this quarter?", category: "Crypto", yesPrice: 0.48, noPrice: 0.52, volume24h: 1_560_000, liquidity: 600_000, endDate: "2026-09-30", tradingActivity: "medium", recommendedHold: "1h", priceChange1h: 0.015, priceChange24h: 0.028 },
  { id: "c-ada-pump", token: "ADA", question: "Will Cardano outperform ETH in June 2026?", category: "Crypto", yesPrice: 0.22, noPrice: 0.78, volume24h: 410_000, liquidity: 180_000, endDate: "2026-06-30", tradingActivity: "medium", recommendedHold: "5m", priceChange1h: 0.042, priceChange24h: 0.089 },
  { id: "c-doge-rally", token: "DOGE", question: "Will Dogecoin see a 50%+ rally before Q4 2026?", category: "Crypto", yesPrice: 0.18, noPrice: 0.82, volume24h: 680_000, liquidity: 290_000, endDate: "2026-10-01", tradingActivity: "high", recommendedHold: "5m", priceChange1h: -0.019, priceChange24h: 0.045 },
  { id: "c-avax-100", token: "AVAX", question: "Will Avalanche reach $100 this summer?", category: "Crypto", yesPrice: 0.31, noPrice: 0.69, volume24h: 520_000, liquidity: 210_000, endDate: "2026-09-22", tradingActivity: "medium", recommendedHold: "1h", priceChange1h: 0.008, priceChange24h: 0.031 },
  { id: "c-xrp-etf", token: "XRP", question: "Will an XRP ETF be approved by SEC in 2026?", category: "Crypto", yesPrice: 0.42, noPrice: 0.58, volume24h: 890_000, liquidity: 390_000, endDate: "2026-12-31", tradingActivity: "medium", recommendedHold: "1h", priceChange1h: 0.002, priceChange24h: -0.008 },
  { id: "c-link-50", token: "LINK", question: "Will Chainlink hit $50 before September?", category: "Crypto", yesPrice: 0.37, noPrice: 0.63, volume24h: 340_000, liquidity: 140_000, endDate: "2026-09-01", tradingActivity: "low", recommendedHold: "1h", priceChange1h: 0.012, priceChange24h: 0.025 },
];

const MOCK_TRADERS: Trader[] = [
  { rank: 1, address: "0x7a3f...9c21", handle: "0xAlpha", pnl: 482_300, winRate: 0.71, trades: 1840, copied: true },
  { rank: 2, address: "0x1b88...4def", handle: "WhaleEye", pnl: 318_700, winRate: 0.66, trades: 920, copied: false },
  { rank: 3, address: "0x9c12...7a34", handle: "Polyquant", pnl: 254_100, winRate: 0.64, trades: 2310, copied: true },
  { rank: 4, address: "0x4e56...11bb", handle: "EdgeHunter", pnl: 198_400, winRate: 0.62, trades: 560, copied: false },
  { rank: 5, address: "0xaa01...88cc", handle: "MacroMaxi", pnl: 167_900, winRate: 0.69, trades: 410, copied: false },
];

/**
 * Keep only markets that match the focus categories (crypto / politics)
 * AND resolve inside the near-term window (default 1–7 days).
 */
export function applyFocus(markets: Market[]): Market[] {
  const now = Date.now();
  const minMs = config.minResolveDays * 86_400_000;
  const maxMs = config.maxResolveDays * 86_400_000;
  const cats = config.focusCategories;

  const filtered = markets.filter((m) => {
    const catOk = cats.length === 0 || cats.some((c) => m.category.toLowerCase().includes(c));
    if (!catOk) return false;
    if (!m.endDate) return false;
    const dt = new Date(m.endDate).getTime();
    if (isNaN(dt)) return false;
    const delta = dt - now;
    return delta >= minMs && delta <= maxMs;
  });
  // Sort soonest-resolving first so the desk works the nearest expiries.
  return filtered.sort((a, b) => new Date(a.endDate).getTime() - new Date(b.endDate).getTime());
}

export async function fetchMarkets(): Promise<Market[]> {
  if (!config.polymarketGammaApi) return applyFocus(MOCK_MARKETS).length ? applyFocus(MOCK_MARKETS) : MOCK_MARKETS;
  try {
    // Pull a wide window then filter locally to our focus + near-term window.
    const res = await fetch(
      `${config.polymarketGammaApi}/markets?closed=false&limit=100&order=volume24hr&ascending=false`,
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
          image: m.image ?? undefined,
          slug: m.slug ?? undefined,
        };
      })
      .filter(Boolean) as Market[];
    const focused = applyFocus(markets);
    // If the live feed has nothing in our tight window, fall back to mocks so the desk still works.
    return focused.length ? focused.slice(0, 20) : MOCK_MARKETS;
  } catch {
    return MOCK_MARKETS;
  }
}

export async function fetchCryptoMarkets(): Promise<CryptoMarket[]> {
  if (!config.polymarketGammaApi) return MOCK_CRYPTO_MARKETS;
  try {
    // Fetch crypto-tagged markets from Polymarket
    const res = await fetch(
      `${config.polymarketGammaApi}/markets?closed=false&limit=20&order=volume24hr&ascending=false&tag=crypto`,
      { next: { revalidate: 30 } } // refresh more frequently for crypto
    );
    if (!res.ok) throw new Error(`status ${res.status}`);
    const raw = await res.json();
    const markets: CryptoMarket[] = (Array.isArray(raw) ? raw : raw.data ?? [])
      .map((m: any): CryptoMarket | null => {
        const outcomes = safeParse(m.outcomePrices);
        const yes = outcomes ? Number(outcomes[0]) : NaN;
        if (!m.question || isNaN(yes)) return null;
        // Extract token symbol from question
        const token = extractToken(m.question);
        // Determine trading activity based on volume
        const vol = Number(m.volume24hr ?? m.volume ?? 0);
        const activity = vol > 1_000_000 ? "high" : vol > 300_000 ? "medium" : "low";
        // Determine recommended hold time based on volume and liquidity
        const liq = Number(m.liquidity ?? 0);
        const hold = vol > 800_000 && liq > 300_000 ? "5m" : vol > 300_000 ? "1h" : "1d";
        return {
          id: String(m.id ?? m.conditionId ?? m.slug),
          question: m.question,
          category: "Crypto",
          token,
          yesPrice: yes,
          noPrice: Math.round((1 - yes) * 1000) / 1000,
          volume24h: vol,
          liquidity: liq,
          endDate: m.endDate ?? m.end_date_iso ?? "",
          url: m.slug ? `https://polymarket.com/event/${m.slug}` : undefined,
          tradingActivity: activity,
          recommendedHold: hold,
          priceChange1h: (Math.random() - 0.4) * 0.08, // simulated for demo
          priceChange24h: (Math.random() - 0.35) * 0.15,
        };
      })
      .filter(Boolean) as CryptoMarket[];
    return markets.length ? markets : MOCK_CRYPTO_MARKETS;
  } catch {
    return MOCK_CRYPTO_MARKETS;
  }
}

function extractToken(question: string): string {
  const tokens: Record<string, string[]> = {
    BTC: ["bitcoin", "btc"],
    ETH: ["ethereum", "eth", "ether"],
    SOL: ["solana", "sol"],
    ADA: ["cardano", "ada"],
    DOGE: ["dogecoin", "doge"],
    XRP: ["xrp", "ripple"],
    AVAX: ["avalanche", "avax"],
    LINK: ["chainlink", "link"],
    DOT: ["polkadot", "dot"],
    MATIC: ["polygon", "matic"],
    UNI: ["uniswap", "uni"],
  };
  const lower = question.toLowerCase();
  for (const [symbol, keywords] of Object.entries(tokens)) {
    if (keywords.some((k) => lower.includes(k))) return symbol;
  }
  return "CRYPTO";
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
