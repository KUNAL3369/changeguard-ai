type Tone = "pass" | "fail" | "warn" | "info" | "neutral";

const TONE_MAP: Record<string, { tone: Tone; icon: string }> = {
  PASS: { tone: "pass", icon: "✓" },
  SUCCEEDED: { tone: "pass", icon: "✓" },
  COMPLETED: { tone: "pass", icon: "✓" },
  UNCHANGED_PASS: { tone: "pass", icon: "✓" },
  IMPROVED: { tone: "info", icon: "↑" },
  VERIFIED: { tone: "pass", icon: "✓" },
  FAIL: { tone: "fail", icon: "✕" },
  FAILED: { tone: "fail", icon: "✕" },
  REGRESSION: { tone: "fail", icon: "↓" },
  EXECUTION_ERROR: { tone: "fail", icon: "!" },
  critical: { tone: "fail", icon: "!!" },
  REVIEW_REQUIRED: { tone: "warn", icon: "?" },
  PARTIAL: { tone: "warn", icon: "!" },
  UNCHANGED_FAIL: { tone: "warn", icon: "=" },
  UNVERIFIED: { tone: "warn", icon: "?" },
  high: { tone: "warn", icon: "!" },
  MISSING_RESULT: { tone: "warn", icon: "∅" },
  PENDING: { tone: "info", icon: "…" },
  RUNNING: { tone: "info", icon: "⟳" },
  medium: { tone: "info", icon: "•" },
  CANCELLED: { tone: "neutral", icon: "—" },
  NOT_PROVIDED: { tone: "neutral", icon: "—" },
  low: { tone: "neutral", icon: "·" },
  ARCHIVED: { tone: "neutral", icon: "■" },
  BASELINE: { tone: "info", icon: "★" },
};

export function StatusBadge({ value }: { value: string }) {
  const meta = TONE_MAP[value] ?? { tone: "neutral" as Tone, icon: "•" };
  return (
    <span className={`badge badge-${meta.tone}`}>
      <span aria-hidden="true">{meta.icon}</span>
      <span>{value}</span>
    </span>
  );
}
