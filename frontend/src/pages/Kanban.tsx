import { useEffect, useState, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useIsMobile } from "../hooks/useIsMobile";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { ChevronDown, ExternalLink } from "lucide-react";
import {
  DndContext,
  DragOverlay,
  closestCorners,
  PointerSensor,
  TouchSensor,
  useSensor,
  useSensors,
  useDroppable,
  type DragStartEvent,
  type DragEndEvent,
} from "@dnd-kit/core";
import { SortableContext, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { jobsApi } from "../api/index";
import { askConfirm } from "../components/askConfirm";
import { ScoreBadge } from "../components/ScoreBadge";
import { RejectReasonModal } from "../components/RejectReasonModal";
import { useAuthStore } from "../hooks/useStores";
import { safeHttpUrl } from "../utils/jobLabels";
import { closingBadge } from "../utils/closing";
import { StillOpenButton } from "../components/StillOpenButton";
import { timeAgo } from "../utils/time";
import type { Job, JobStatus } from "../types";

const COLUMNS: { status: JobStatus; label: string; color: string }[] = [
  { status: "NEW", label: "New", color: "var(--text-muted)" },
  { status: "SAVED", label: "Saved", color: "var(--status-saved)" },
  { status: "HALF_APPLIED", label: "Half applied", color: "var(--purple)" },
  { status: "APPLIED", label: "Applied", color: "var(--accent)" },
  { status: "FOLLOWUP", label: "Follow up", color: "var(--status-followup)" },
  { status: "INTERVIEWING", label: "Interviewing", color: "var(--warning)" },
  { status: "OFFER", label: "Offer", color: "var(--success)" },
  { status: "REJECTED", label: "Rejected", color: "var(--danger)" },
];

type Column = (typeof COLUMNS)[number];

function daysSince(iso?: string | null) {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  return Number.isNaN(t) ? null : Math.floor((Date.now() - t) / 86_400_000);
}

function SinceLine({ job }: { job: Job }) {
  if (!job.status_at || job.status === "NEW") return null;
  const label = COLUMNS.find((c) => c.status === job.status)?.label ?? "";
  return (
    <p className="kanban-card-since">
      {label} {timeAgo(job.status_at)}
    </p>
  );
}

const REJECTION_QUOTES = [
  "Every no gets you closer to a yes.",
  "Rejection is redirection.",
  "Keep going, something better is coming.",
  "Even the best get rejected. It's part of the process.",
  "One rejection is one data point, not a verdict on you.",
  "You didn't lose the job. It just wasn't the one.",
  "Every application is reps. Reps build the skill that lands the offer.",
  "The right fit is still out there, this one just wasn't it.",
  "Most interviews are rejections. Most careers are still built.",
  "This one's a no. The next one might not be.",
  "You showed up. That's the part actually in your control.",
  "A closed door here doesn't close the ones still ahead.",
  "Log it, learn from it if there's something to learn, and move on.",
  "The people getting hired right now got plenty of nos first.",
];

function StatusSelect({
  label,
  value,
  onChange,
}: {
  label: string;
  value: JobStatus;
  onChange: (status: JobStatus) => void;
}) {
  return (
    <div style={{ position: "relative" }}>
      <select
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value as JobStatus)}
        className="input"
        style={{
          appearance: "none",
          width: "auto",
          fontSize: "var(--text-xs)",
          padding: "var(--space-2) 28px var(--space-2) var(--space-3)",
          minWidth: 130,
        }}
      >
        {COLUMNS.map(({ status, label }) => (
          <option key={status} value={status}>
            {label}
          </option>
        ))}
      </select>
      <ChevronDown
        size={14}
        style={{
          position: "absolute",
          right: "var(--space-2)",
          top: "50%",
          transform: "translateY(-50%)",
          pointerEvents: "none",
          color: "var(--text-muted)",
        }}
      />
    </div>
  );
}

function DraggableKanbanCard({
  job,
  onStatusChange,
}: {
  job: Job;
  onStatusChange: (jobId: string, status: JobStatus) => void;
}) {
  const navigate = useNavigate();
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: job.id,
    data: { status: job.status },
  });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.45 : 1,
  };

  return (
    <div
      ref={setNodeRef}
      className="kanban-card"
      style={style}
      {...attributes}
      {...listeners}
      // Drag starts after 8px of movement, so a plain click still opens the job.
      onClick={() => navigate(`/jobs/${job.id}`)}
      onKeyDown={(e) => {
        // only on the card itself: Enter on the link or the stage menu is theirs
        if (e.key === "Enter" && e.target === e.currentTarget) navigate(`/jobs/${job.id}`);
      }}
      aria-label={`${job.title}${job.company ? ` at ${job.company}` : ""}. Open, or drag to change stage.`}
    >
      <p
        style={{
          margin: "0 0 2px",
          fontWeight: 500,
          color: "var(--text)",
          lineHeight: 1.4,
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
          overflow: "hidden",
        }}
      >
        {job.title}
      </p>
      {job.company && (
        <p
          style={{
            margin: "0 0 var(--space-2)",
            fontSize: "var(--text-xs)",
            color: "var(--text-muted)",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {job.company}
        </p>
      )}
      <SinceLine job={job} />
      {closingBadge(job.closes_at, job.listing_closed)?.label === "Closed" && (
        <p
          style={{
            margin: "0 0 var(--space-2)",
            fontSize: "var(--text-xs)",
            color: "var(--danger)",
          }}
        >
          Closed <StillOpenButton job={job} />
        </p>
      )}
      {/* The stage without dragging. Clicks and presses must not open or drag the card. */}
      <div
        style={{ marginBottom: "var(--space-2)" }}
        onClick={(e) => e.stopPropagation()}
        onPointerDown={(e) => e.stopPropagation()}
        onTouchStart={(e) => e.stopPropagation()}
      >
        <StatusSelect
          label={`Stage of ${job.title}`}
          value={job.status}
          onChange={(status) => onStatusChange(job.id, status)}
        />
      </div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "var(--space-2)",
        }}
      >
        <ScoreBadge score={job.score} size="sm" insufficient={job.insufficient_info} />
        {safeHttpUrl(job.url) && (
          <a
            href={safeHttpUrl(job.url)}
            target="_blank"
            rel="noopener noreferrer"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => e.stopPropagation()}
            style={{ color: "var(--text-muted)", display: "flex" }}
          >
            <ExternalLink size={12} />
          </a>
        )}
      </div>
    </div>
  );
}

function MobileKanbanCard({
  job,
  onStatusChange,
}: {
  job: Job;
  onStatusChange: (jobId: string, status: JobStatus) => void;
}) {
  return (
    <div className="kanban-mobile-card">
      <p
        style={{
          margin: "0 0 2px",
          fontWeight: 600,
          fontSize: "var(--text-sm)",
          color: "var(--text)",
          lineHeight: 1.4,
        }}
      >
        <Link to={`/jobs/${job.id}`} style={{ color: "inherit" }}>
          {job.title}
        </Link>
      </p>
      {job.company && (
        <p
          style={{
            margin: "0 0 var(--space-2)",
            fontSize: "var(--text-xs)",
            color: "var(--text-muted)",
          }}
        >
          {job.company}
        </p>
      )}
      <SinceLine job={job} />
      {closingBadge(job.closes_at, job.listing_closed)?.label === "Closed" && (
        <p
          style={{
            margin: "0 0 var(--space-2)",
            fontSize: "var(--text-xs)",
            color: "var(--danger)",
          }}
        >
          Closed <StillOpenButton job={job} />
        </p>
      )}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "var(--space-3)",
          flexWrap: "wrap",
        }}
      >
        <ScoreBadge score={job.score} size="sm" insufficient={job.insufficient_info} />
        <div style={{ display: "flex", alignItems: "center", gap: "var(--space-2)" }}>
          <StatusSelect
            label={`Stage of ${job.title}`}
            value={job.status}
            onChange={(status) => onStatusChange(job.id, status)}
          />
          {safeHttpUrl(job.url) && (
            <a
              href={safeHttpUrl(job.url)}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-ghost"
              style={{ padding: "var(--space-2) var(--space-3)" }}
            >
              <ExternalLink size={14} />
            </a>
          )}
        </div>
      </div>
    </div>
  );
}

function DesktopKanbanColumn({
  status,
  label,
  color,
  jobs,
  onStatusChange,
}: {
  status: JobStatus;
  label: string;
  color: string;
  jobs: Job[];
  onStatusChange: (jobId: string, status: JobStatus) => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: status });

  return (
    <div className="kanban-column">
      <div className="kanban-column-header" style={{ borderBottom: "1px solid var(--border)" }}>
        <span style={{ fontSize: "var(--text-base)", fontWeight: 600, color: "var(--text)" }}>
          {label}
        </span>
        <span
          style={{
            fontSize: "var(--text-xs)",
            fontFamily: "monospace",
            background: "var(--bg-secondary)",
            color: "var(--text-muted)",
            padding: "1px var(--space-2)",
            borderRadius: "var(--radius-pill)",
          }}
        >
          {jobs.length}
        </span>
      </div>

      <SortableContext items={jobs.map((j) => j.id)} strategy={verticalListSortingStrategy}>
        <div ref={setNodeRef} className={`kanban-column-body${isOver ? " is-over" : ""}`}>
          {jobs.length === 0 ? (
            <div
              style={{
                fontSize: "var(--text-xs)",
                color: "var(--text-muted)",
                textAlign: "center",
                padding: "var(--space-7) 0",
              }}
            >
              Drop here
            </div>
          ) : (
            jobs.map((job) => (
              <DraggableKanbanCard key={job.id} job={job} onStatusChange={onStatusChange} />
            ))
          )}
        </div>
      </SortableContext>
    </div>
  );
}

function DesktopKanbanBoard({
  jobs,
  columns,
  onStatusChange,
}: {
  jobs: Job[];
  columns: readonly Column[];
  onStatusChange: (jobId: string, status: JobStatus) => void;
}) {
  const [activeJob, setActiveJob] = useState<Job | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 8 } }),
    useSensor(TouchSensor, {
      activationConstraint: { delay: 150, tolerance: 8 },
    }),
  );

  const byStatus = (s: JobStatus) => jobs.filter((j) => j.status === s);
  const findJobById = (id: string) => jobs.find((j) => j.id === id);

  const handleDragStart = (event: DragStartEvent) => {
    setActiveJob(findJobById(event.active.id as string) ?? null);
  };

  const handleDragEnd = async (event: DragEndEvent) => {
    const { active, over } = event;
    setActiveJob(null);
    if (!over) return;

    const activeId = active.id as string;
    const overId = over.id as string;

    let targetStatus: JobStatus | undefined;
    if (COLUMNS.some((c) => c.status === overId)) {
      targetStatus = overId as JobStatus;
    } else {
      targetStatus = findJobById(overId)?.status;
    }

    if (targetStatus) await onStatusChange(activeId, targetStatus);
  };

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCorners}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
    >
      <div className="kanban-board-scroll">
        <div className="kanban-board">
          {columns.map(({ status, label, color }) => (
            <DesktopKanbanColumn
              key={status}
              status={status}
              label={label}
              color={color}
              jobs={byStatus(status)}
              onStatusChange={onStatusChange}
            />
          ))}
        </div>
      </div>

      <DragOverlay dropAnimation={null}>
        {activeJob ? (
          <div
            className="kanban-card"
            style={{
              width: 228,
              boxShadow: "var(--shadow-lg)",
              borderColor: "var(--accent)",
            }}
          >
            <p
              style={{
                margin: "0 0 var(--space-2)",
                fontWeight: 500,
                color: "var(--text)",
              }}
            >
              {activeJob.title}
            </p>
            <ScoreBadge
              score={activeJob.score}
              size="sm"
              insufficient={activeJob.insufficient_info}
            />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

function MobileKanbanBoard({
  jobs,
  columns,
  onStatusChange,
}: {
  jobs: Job[];
  columns: readonly Column[];
  onStatusChange: (jobId: string, status: JobStatus) => void;
}) {
  const [mobileColumn, setMobileColumn] = useState<JobStatus>(columns[0].status);
  const [tabInitialized, setTabInitialized] = useState(false);

  const byStatus = (s: JobStatus) => jobs.filter((j) => j.status === s);

  useEffect(() => {
    if (tabInitialized || jobs.length === 0) return;
    const firstWithJobs = columns.find((c) => jobs.some((j) => j.status === c.status));
    if (firstWithJobs) setMobileColumn(firstWithJobs.status);
    setTabInitialized(true);
  }, [jobs, tabInitialized]);

  const activeMeta = COLUMNS.find((c) => c.status === mobileColumn);
  const columnJobs = byStatus(mobileColumn);

  return (
    <>
      <div className="kanban-mobile-tabs">
        {columns.map(({ status, label, color }) => {
          const count = byStatus(status).length;
          const active = mobileColumn === status;
          return (
            <button
              key={status}
              type="button"
              className={`kanban-mobile-tab${active ? " is-active" : ""}`}
              onClick={() => setMobileColumn(status)}
              style={active ? { borderColor: color, color } : undefined}
            >
              {label}
              <span
                style={{
                  fontSize: "var(--text-xs)",
                  fontFamily: "monospace",
                  background: "var(--bg)",
                  padding: "1px var(--space-1)",
                  borderRadius: "var(--radius-pill)",
                  color: "var(--text-muted)",
                }}
              >
                {count}
              </span>
            </button>
          );
        })}
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          marginBottom: "var(--space-3)",
          paddingBottom: "var(--space-2)",
          borderBottom: `2px solid ${activeMeta?.color ?? "var(--border)"}`,
        }}
      >
        <span
          style={{
            fontSize: "var(--text-sm)",
            fontWeight: 600,
            color: activeMeta?.color ?? "var(--text)",
          }}
        >
          {activeMeta?.label}
        </span>
        <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
          {columnJobs.length} job{columnJobs.length === 1 ? "" : "s"}
        </span>
      </div>

      {columnJobs.length === 0 ? (
        <div
          className="card"
          style={{
            padding: "var(--space-6)",
            textAlign: "center",
            color: "var(--text-muted)",
            fontSize: "var(--text-base)",
          }}
        >
          No jobs in this stage yet.
        </div>
      ) : (
        <div className="kanban-mobile-list">
          {columnJobs.map((job) => (
            <MobileKanbanCard key={job.id} job={job} onStatusChange={onStatusChange} />
          ))}
        </div>
      )}
    </>
  );
}

export function KanbanPage() {
  const queryClient = useQueryClient();
  const isMobile = useIsMobile();
  const { user } = useAuthStore();
  const userId = user?.id ?? user?._id ?? "anonymous";

  // isPending: before the account is here the query has not asked, which is not "no jobs".
  const {
    data,
    isPending: isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ["kanban", userId],
    queryFn: () => jobsApi.list({ kanban: true }),
    enabled: !!user,
  });

  const jobs = data?.jobs ?? [];
  // Every found job starts as New; showing them buries the jobs you acted on.
  const [showNew, setShowNew] = useState(false);
  const columns = showNew ? COLUMNS : COLUMNS.filter((c) => c.status !== "NEW");
  const newCount = jobs.filter((j) => j.status === "NEW").length;
  const boardJobs = showNew ? jobs : jobs.filter((j) => j.status !== "NEW");
  const toFollowUp = jobs
    // The server decides (follow-up days are a setting): waiting on a reply, quiet too long.
    .filter((j) => j.needs_followup && ["APPLIED", "INTERVIEWING", "FOLLOWUP"].includes(j.status))
    .sort((a, b) => (daysSince(b.status_at) ?? 0) - (daysSince(a.status_at) ?? 0));

  const [rerating, setRerating] = useState(false);
  const [rejectPrompt, setRejectPrompt] = useState<{ jobId: string; title: string } | null>(null);
  const quoting = useRef(false);
  const handleRerateSaved = async () => {
    // Not `rerating` yet: a disabled button loses focus, and the popup could not give it back.
    if (quoting.current) return;
    quoting.current = true;
    try {
      const quote = await jobsApi.rerateQuote();
      if (!quote.jobs) {
        toast("No jobs to score again.");
        return;
      }
      const jobsText = `${quote.jobs} job${quote.jobs === 1 ? "" : "s"}`;
      const price =
        quote.credits == null ? "This uses your credits." : `About ${quote.credits} credits.`;
      const ok = await askConfirm({
        title: `Score ${jobsText} again?`,
        body: `${price} Each old score stays until its new one arrives.`,
        yes: "Score them",
      });
      if (!ok) return;
      setRerating(true);
      const res = await jobsApi.rateAllSaved();
      toast.success(res.message || `Re-rating ${res.queued} jobs`);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Failed to start re-rate");
    } finally {
      quoting.current = false;
      setRerating(false);
    }
  };

  const applyStatusChange = async (jobId: string, targetStatus: JobStatus) => {
    const current = jobs.find((j) => j.id === jobId);
    if (!current || current.status === targetStatus) return;

    queryClient.setQueryData(["kanban", userId], (old: any) => {
      if (!old) return old;
      return {
        ...old,
        jobs: old.jobs.map((j: Job) => (j.id === jobId ? { ...j, status: targetStatus } : j)),
      };
    });

    try {
      await jobsApi.updateStatus(jobId, targetStatus);
      if (targetStatus === "REJECTED") {
        const q = REJECTION_QUOTES[Math.floor(Math.random() * REJECTION_QUOTES.length)];
        toast(q, { duration: 4000 });
        setRejectPrompt({ jobId, title: current.title });
      } else if (targetStatus === "OFFER") {
        toast.success("Congrats! 🎉 Offer secured!", { duration: 4000 });
      } else {
        toast.success(`Moved to ${targetStatus.replace("_", " ")}`);
      }
    } catch {
      toast.error("Failed to update, reverting");
      queryClient.invalidateQueries({ queryKey: ["kanban"] });
    }
  };

  return (
    <div className="kanban-page page-enter">
      <div className="kanban-page-header">
        <div>
          <h1
            className="text-display"
            style={{
              fontSize: isMobile ? "var(--text-xl)" : "var(--text-2xl)",
              margin: "0 0 var(--space-1)",
            }}
          >
            Applications
          </h1>
          <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
            {isError && !data
              ? ""
              : isLoading
                ? "Loading your board..."
                : `${boardJobs.length} job${boardJobs.length === 1 ? "" : "s"}. Drag a card to change its stage, or click it to open.`}
          </p>
        </div>
        {!isLoading && jobs.length > 0 && (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={rerating}
            onClick={handleRerateSaved}
            title="Re-run AI rating on every job on this board, even ones already scored"
          >
            {rerating ? "Starting…" : "Score these jobs again"}
          </button>
        )}
      </div>

      {!isLoading && newCount > 0 && (
        <label className="kanban-show-new">
          <input type="checkbox" checked={showNew} onChange={(e) => setShowNew(e.target.checked)} />
          Show new jobs you have not acted on ({newCount})
        </label>
      )}

      {toFollowUp.length > 0 && (
        <section className="kanban-todo" aria-labelledby="kanban-todo-title">
          <h2 id="kanban-todo-title">To do this week</h2>
          <ul>
            {toFollowUp.slice(0, 5).map((j) => (
              <li key={j.id}>
                <span>
                  <strong>{j.company || j.title}</strong>: no reply for {daysSince(j.status_at)}{" "}
                  days. Send a short follow-up email.
                </span>
                <span className="kanban-todo-actions">
                  <Link to={`/jobs/${j.id}`} className="btn btn-ghost">
                    Write it
                  </Link>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => void applyStatusChange(j.id, "FOLLOWUP")}
                  >
                    Done, move to Follow up
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {isError && !data ? (
        <div
          className="card"
          role="alert"
          style={{ padding: "var(--space-8)", textAlign: "center" }}
        >
          <p>Could not load your board. Your jobs are safe.</p>
          <button type="button" className="btn btn-primary" onClick={() => void refetch()}>
            Try again
          </button>
        </div>
      ) : isLoading ? (
        <div
          style={{
            fontSize: "var(--text-sm)",
            color: "var(--text-muted)",
            padding: "var(--space-8) 0",
          }}
        >
          Loading pipeline...
        </div>
      ) : jobs.length === 0 ? (
        <div
          className="card"
          style={{
            padding: "var(--space-8)",
            textAlign: "center",
            color: "var(--text-muted)",
            fontSize: "var(--text-base)",
          }}
        >
          No jobs on your board yet. Move jobs from the Jobs page or search for new roles.
        </div>
      ) : isMobile ? (
        <MobileKanbanBoard jobs={boardJobs} columns={columns} onStatusChange={applyStatusChange} />
      ) : (
        <DesktopKanbanBoard jobs={boardJobs} columns={columns} onStatusChange={applyStatusChange} />
      )}
      {rejectPrompt && (
        <RejectReasonModal
          jobTitle={rejectPrompt.title}
          onSubmit={async (reason) => {
            const { jobId } = rejectPrompt;
            setRejectPrompt(null);
            if (reason) {
              try {
                await jobsApi.updateStatus(jobId, "REJECTED", reason);
              } catch {
                // Optional note, not worth surfacing an error for.
              }
            }
          }}
        />
      )}
    </div>
  );
}
