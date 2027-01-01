export interface BilibiliAccountProfile {
  uid?: string | null;
  name?: string | null;
  coins?: number | null;
  fans?: number | null;
  bio?: string | null;
  avatar_url?: string | null;
}

export interface BilibiliAccountStatus {
  state: string;
  profile?: BilibiliAccountProfile | null;
  checked_at?: number | null;
  attempted_at?: number | null;
  error?: string | null;
  warnings?: string[];
  configured?: {
    sessdata?: boolean;
    csrf?: boolean;
  };
  renewal?: {
    state?: string;
    checked_at?: number | null;
    renewed_at?: number | null;
  };
  verification_stale?: boolean;
}

export interface BilibiliLoginSessionResponse {
  id: string;
  expires_in: number;
}

export interface BilibiliLoginPollResponse {
  state: string;
  account?: BilibiliAccountStatus;
}
