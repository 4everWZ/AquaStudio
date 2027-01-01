import { BilibiliAccountPanel } from "./BilibiliAccountPanel";

export const extension = {
  key: "channel.platform_bilibili",
  slot: "account",
  Component: BilibiliAccountPanel,
} as const;
