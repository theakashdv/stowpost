export function StowpostLogo() {
  return (
    <div className="brand" aria-label="STOWPOST FOUNDRY">
      <svg width="28" height="28" viewBox="0 0 32 32" fill="none" aria-hidden="true">
        <circle cx="16" cy="16" r="15" fill="#1D4ED8" />
        <path
          d="M9 12.5C12.5 9.5 19.5 9.5 23 12.5C20 14.5 12 14.5 9 12.5Z"
          fill="#FFFFFF"
          fillOpacity="0.95"
        />
        <path
          d="M8.5 17C12.5 14.2 19.5 14.2 23.5 17C19.8 19.4 12.2 19.4 8.5 17Z"
          fill="#DBEAFE"
        />
        <path
          d="M9.5 21.5C13 19.2 19 19.2 22.5 21.5C19.2 23.6 12.8 23.6 9.5 21.5Z"
          fill="#93C5FD"
        />
      </svg>
      <div className="brand-text">
        <span className="brand-wordmark">STOWPOST</span>
        <span className="brand-edition">CONSOLE V5.0</span>
      </div>
    </div>
  );
}
