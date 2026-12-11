import { wordmarkParts } from "../config";

const BRAND = "#3a55e0";

type LogoProps = {
  size?: number;
  showWordmark?: boolean;
  wordmarkSize?: number;
  centered?: boolean;
};

export function LogoMark({ size = 32 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      aria-hidden
      style={{ display: "block", flexShrink: 0 }}
    >
      <rect width="32" height="32" rx="8" fill={BRAND} />
      <path
        d="M25.46 13.46A9.8 9.8 0 1 1 18.54 6.54"
        fill="none"
        stroke="#ffffff"
        strokeWidth="3"
        strokeLinecap="round"
      />
      <path
        d="M16 16L22.2 9.8"
        stroke="#ffffff"
        strokeWidth="2.4"
        strokeLinecap="round"
        opacity="0.55"
      />
      <circle cx="16" cy="16" r="2.6" fill="#ffffff" />
      <circle cx="23.4" cy="8.6" r="3" fill="#bcc8ff" />
    </svg>
  );
}

export function Logo({
  size = 36,
  showWordmark = true,
  wordmarkSize = 22,
  centered = false,
}: LogoProps) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 10,
        justifyContent: centered ? "center" : "flex-start",
      }}
    >
      <LogoMark size={size} />
      {showWordmark && (
        <span
          style={{
            display: "flex",
            alignItems: "baseline",
            gap: 0,
            fontSize: wordmarkSize,
            fontWeight: 600,
            letterSpacing: "-0.03em",
            lineHeight: 1,
          }}
        >
          <span style={{ color: "var(--text)" }}>{wordmarkParts()[0]}</span>
          <span style={{ color: "var(--accent)" }}>{wordmarkParts()[1]}</span>
        </span>
      )}
    </div>
  );
}
