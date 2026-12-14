// 假数据：两个账号，alice 是当前用的，bob 在美国区有额度可以切过去。
export const BOB_US_ARN = "arn:aws:codewhisperer:us-east-1:111111111111:profile/BOB";
export const ALICE_US_ARN = "arn:aws:codewhisperer:us-east-1:111111111111:profile/ALICE";
export const BOB_EU_ARN = "arn:aws:codewhisperer:eu-central-1:111111111111:profile/BOB";

const reading = (used, limit) => ({
  used, limit, percentage: (used / limit) * 100, remaining: limit - used, seen_at: 1700000000,
});

export const LIST = {
  accounts: [
    { name: "alice", email: "alice@example.com", current: true },
    { name: "bob", email: "bob@example.com", current: false },
  ],
  current_email: "alice@example.com",
  current_region: "us-east-1",
};

export const POOL = {
  slots: [
    { name: "alice", arn: ALICE_US_ARN, current: true, level: "ok", reading: reading(100, 1000) },
    { name: "bob", arn: BOB_US_ARN, current: false, level: "ok", reading: reading(200, 1000) },
  ],
  enabled: false,
  pool_refreshing: false,
};
