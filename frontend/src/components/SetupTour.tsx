import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { Compass, Upload } from "lucide-react";
import { cvApi, hasCv } from "../api/index";
import { useAuthStore } from "../hooks/useStores";
import { TOUR_STEPS, tourView, type TourStage } from "../utils/tour";
import { Modal, ModalActions } from "./Modal";

/** The Help window asks for the walk through again with this event. */
export const START_TOUR = "start-tour";

function read(key: string): TourStage {
  const saved = localStorage.getItem(key);
  // People who used the app before this tour existed are not interrupted.
  if (saved === null) return localStorage.getItem("jobradar_welcomed") ? "done" : null;
  return saved === "sent" || saved === "done" ? saved : Number(saved) || 0;
}

export function SetupTour() {
  const userId = useAuthStore((s) => s.user?.id);
  // The saved stage is per user, so wait until we know who it is (not yet, after a reload).
  return userId ? <Tour key={userId} userId={userId} /> : null;
}

function Tour({ userId }: { userId: string }) {
  const key = `candour_tour:${userId}`;
  const [stage, setStage] = useState<TourStage>(() => read(key));
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { data: cv, isSuccess } = useQuery({ queryKey: ["cv"], queryFn: cvApi.get, retry: false });
  const view = tourView(stage, isSuccess ? hasCv(cv) : undefined, pathname);
  const step = view === "step" ? TOUR_STEPS[stage as number] : null;

  const go = (next: TourStage) => {
    localStorage.setItem(key, String(next));
    setStage(next);
  };
  const start = () => {
    go(0);
    navigate("/settings?section=profile");
  };

  useEffect(() => {
    window.addEventListener(START_TOUR, start);
    return () => window.removeEventListener(START_TOUR, start);
  });

  // Point at the card being explained.
  useEffect(() => {
    if (!step) return;
    let card: Element | null = null;
    const timer = window.setTimeout(() => {
      card = document.querySelector(`[data-tour="${step.target}"]`);
      card?.classList.add("tour-target");
      card?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 150);
    return () => {
      window.clearTimeout(timer);
      card?.classList.remove("tour-target");
    };
  }, [step]);

  if (view === "upload")
    return (
      <Modal
        titleId="tour-upload"
        icon={Upload}
        title="Upload your CV"
        subtitle="Everything starts from it: job scores, tailored CVs and cover letters. It takes about two minutes."
        onCancel={() => go("done")}
      >
        <ModalActions>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              go("sent");
              navigate("/settings?section=profile");
            }}
          >
            OK
          </button>
          <button type="button" className="btn btn-ghost" onClick={() => go("done")}>
            Skip for now
          </button>
        </ModalActions>
      </Modal>
    );

  if (view === "offer")
    return (
      <Modal
        titleId="tour-offer"
        icon={Compass}
        title="Your CV is in"
        subtitle={`A good CV is only half of it. We will show you ${TOUR_STEPS.length} short settings that decide which jobs you see and what your CV says.`}
        onCancel={() => go("done")}
      >
        <ModalActions>
          <button type="button" className="btn btn-primary" onClick={start}>
            OK, show me
          </button>
          <button type="button" className="btn btn-ghost" onClick={() => go("done")}>
            Skip for now
          </button>
        </ModalActions>
      </Modal>
    );

  if (!step) return null;
  const index = stage as number;
  const last = index === TOUR_STEPS.length - 1;
  const move = (to: number) => {
    go(to);
    navigate(`/settings?section=${TOUR_STEPS[to].group}`);
  };
  return (
    <div className="card tour-card" role="dialog" aria-labelledby="tour-step-title">
      <p className="tour-count">
        Step {index + 1} of {TOUR_STEPS.length}
      </p>
      <h3 id="tour-step-title">{step.title}</h3>
      <p>{step.why}</p>
      <ModalActions>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => (last ? go("done") : move(index + 1))}
        >
          {last ? "Done" : "Next"}
        </button>
        {index > 0 && (
          <button type="button" className="btn btn-ghost" onClick={() => move(index - 1)}>
            Back
          </button>
        )}
        {!last && (
          <button type="button" className="btn btn-ghost" onClick={() => go("done")}>
            Skip tour
          </button>
        )}
      </ModalActions>
    </div>
  );
}
