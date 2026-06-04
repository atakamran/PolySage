// Abstract geometric mark for PolySage — no text, gold on transparent.
// A faceted "sage gem": interlocking triangles forming an upward arrow / prism.
export function Logo({ size = 40, className = "" }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      fill="none"
      className={className}
      aria-label="PolySage"
      role="img"
    >
      <defs>
        <linearGradient id="ps-gold" x1="0" y1="0" x2="48" y2="48" gradientUnits="userSpaceOnUse">
          <stop stopColor="#f5dca0" />
          <stop offset="0.5" stopColor="#e9c46a" />
          <stop offset="1" stopColor="#caa53d" />
        </linearGradient>
      </defs>
      {/* outer prism */}
      <path
        d="M24 3 L44 38 H4 Z"
        stroke="url(#ps-gold)"
        strokeWidth="2.2"
        strokeLinejoin="round"
        fill="none"
      />
      {/* inner ascending facet */}
      <path
        d="M24 14 L34 31 H14 Z"
        fill="url(#ps-gold)"
        fillOpacity="0.9"
      />
      {/* center divide */}
      <path d="M24 3 V14 M24 31 V38" stroke="url(#ps-gold)" strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  );
}
