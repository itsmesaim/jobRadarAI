export function Section({
  title,
  subtitle,
  usedBy,
  tour,
  children,
}: {
  title: string;
  subtitle: string;
  usedBy?: string;
  tour?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="card settings-section-card" data-tour={tour}>
      <h3 className="settings-section-title">{title}</h3>
      <p className="settings-section-sub">{subtitle}</p>
      {usedBy && <p className="settings-used-by">Used by: {usedBy}</p>}
      {children}
    </div>
  );
}
