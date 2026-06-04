export type Mode = "paper" | "live";

export interface Market {
  id: string;
  question: string;
  category: string;
  yesPrice: number; // 0..1 implied probability of YES
  noPrice: number;
  volume24h: number;
  liquidity: number;
  endDate: string;
  url?: string;
  image?: string;
  slug?: string;
}

export interface CryptoMarket extends Market {
  token: string; // e.g. "BTC", "ETH"
  priceChange1h?: number;
  priceChange24h?: number;
  tradingActivity: "high" | "medium" | "low";
  recommendedHold: string; // e.g. "5m", "1h", "1d"
}

export interface Signal {
  marketId: string;
  question: string;
  side: "YES" | "NO";
  trueProbability: number; // model estimate 0..1
  marketProbability: number; // implied 0..1
  edge: number; // trueProb - marketProb (for chosen side)
  confidence: number; // 0..1
  rationale: string;
  newsSummary?: string;
  createdAt: string;
}

export interface Position {
  id: string;
  marketId: string;
  question: string;
  side: "YES" | "NO";
  entryPrice: number;
  currentPrice?: number;
  size: number; // USD staked
  shares: number;
  status: "open" | "won" | "lost" | "closed";
  openedAt: string;
  closedAt?: string;
  estimatedCloseDate?: string; // market end date
  pnl?: number;
  unrealizedPnl?: number;
  mode: Mode;
  confidence?: number;
  edge?: number;
}

export interface Trade {
  id: string;
  marketId: string;
  question: string;
  side: "YES" | "NO";
  action: "open" | "close" | "copy";
  price: number;
  size: number;
  mode: Mode;
  confidence?: number;
  edge?: number;
  rationale?: string;
  timestamp: string;
  pnl?: number;
}

export interface Trader {
  rank: number;
  address: string;
  handle: string;
  pnl: number;
  winRate: number;
  trades: number;
  copied: boolean;
}

export interface AppState {
  mode: Mode;
  startingBalance: number;
  balance: number;
  realizedPnl: number;
  positions: Position[];
  lastScan?: string;
  botEnabled: boolean;
}

export interface Analytics {
  balance: number;
  realizedPnl: number;
  unrealizedPnl: number;
  totalPnl: number;
  winRate: number;
  totalTrades: number;
  openPositions: number;
  wins: number;
  losses: number;
  roi: number;
  equityCurve: { t: string; equity: number }[];
  avgHoldTime?: string;
  bestTrade?: number;
  worstTrade?: number;
  sharpeRatio?: number;
}
