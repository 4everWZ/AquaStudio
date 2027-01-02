import { studioPath } from "@/shared/api/client";

export interface CreatorAccount {
  platform_label?: string;
  state?: string;
  profile?: {
    name?: string | null;
    avatar_url?: string | null;
  } | null;
}

const ACCOUNT_STATE_LABELS: Record<string, string> = {
  not_configured: "未配置",
  unverified: "待验证",
  logged_in: "已登录",
  expired: "已过期",
  restricted: "受限",
  error: "异常",
};

export function CreatorBadge({ account, id, href = "#accounts" }: {
  account: CreatorAccount | null;
  id?: string;
  href?: string;
}) {
  if (!account) return null;
  const label = account.platform_label || "平台";
  const profile = account.profile;
  const accountName = profile?.name || (account.state === "not_configured" ? "未绑定" + label : label + "账号");
  const accountState = account.state ? ACCOUNT_STATE_LABELS[account.state] || account.state : "";
  return (
    <a href={href} id={id} className="account-badge" aria-label={label + "账号"}>
      <span className="account-avatar">
        {profile?.avatar_url ? (
          <img
            src={studioPath("/api/v1/operations/account/avatar?thumbnail=true")}
            loading="lazy"
            decoding="async"
            fetchPriority="low"
            alt=""
            referrerPolicy="no-referrer"
          />
        ) : (
          <span aria-hidden="true">{profile?.name ? Array.from(profile.name)[0] : Array.from(label)[0]}</span>
        )}
      </span>
      <span className="account-badge-name">{accountName}</span>
      {accountState && (
        <span className="account-state" data-state={account?.state || "unknown"}>
          {accountState}
        </span>
      )}
    </a>
  );
}
