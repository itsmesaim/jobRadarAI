export function Section({
  title,
  subtitle,
  tour,
  children,
}: {
  title: string;
  subtitle: string;
  tour?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="card settings-section-card" data-tour={tour}>
      <h3 className="settings-section-title">{title}</h3>
      <p className="settings-section-sub">{subtitle}</p>
      {children}
    </div>
  );
}
