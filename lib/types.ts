export type Mode = "paper" | "test" | "live";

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
  size: number; // USD staked
  shares: number;
  status: "open" | "won" | "lost" | "closed";
  openedAt: string;
  closedAt?: string;
  pnl?: number;
  mode: Mode;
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
}
