import { useEffect, useState } from "react";
import { APP_NAME } from "../config";

// Decorative loop for the sign-in page. A CV goes to a writer, a critic sends it back with a
// different complaint each time (zero to three times, picked at random on every loop), then you
// apply and the company replies. Scripted with timers so the pattern changes; no assets.

type Mood = "calm" | "angry" | "happy";
type Bubble = { slot: number; text: string; kind?: "angry" | "happy" } | null;
type View = {
  slot: number; // where the CV is: 0 you, 1 writer, 2 critic, 3 you again, 4 company
  hidden: boolean;
  bubble: Bubble;
  mood: Mood;
  shake: number;
  glow: boolean;
  lit: boolean;
  confetti: number;
};

const START: View = {
  slot: 0,
  hidden: false,
  bubble: null,
  mood: "calm",
  shake: 0,
  glow: false,
  lit: false,
  confetti: 0,
};

// What the critic can object to, and what the writer says after fixing it.
const ISSUES: [string, string][] = [
  ["Missing SQL and Power BI.", "Added both."],
  ["Wrong project. Lead with the CRM one.", "Swapped it."],
  ["Wrong expertise on top. Lead with analytics.", "Reordered it."],
  ["Too long. Two pages at most.", "Cut it down."],
  ["The summary is generic. Name a result.", "Rewrote the summary."],
  ["No numbers on the last job.", "Added the figures."],
];

function pickRounds(): number {
  const r = Math.random();
  return r < 0.15 ? 0 : r < 0.5 ? 1 : r < 0.85 ? 2 : 3;
}

function pickIssues(n: number): [string, string][] {
  const pool = [...ISSUES];
  const out: [string, string][] = [];
  while (out.length < n) out.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
  return out;
}

function Robot({ mood, shake }: { mood?: Mood; shake?: number }) {
  const critic = mood !== undefined;
  return (
    <svg
      viewBox="0 0 96 110"
      className={`wf-robot${critic ? " is-critic" : ""}`}
      data-mood={mood}
      aria-hidden
    >
      <line x1="48" y1="6" x2="48" y2="20" className="wf-line" />
      <circle cx="48" cy="6" r="4" className="wf-bulb" />
      <g key={shake} className={shake ? "wf-shake" : undefined}>
        <rect x="14" y="20" width="68" height="52" rx="14" className="wf-head" />
        <circle cx="34" cy="44" r="6" className="wf-eye" />
        <circle cx="62" cy="44" r="6" className="wf-eye" />
        {critic ? (
          <>
            <g className="wf-brows-angry">
              <path d="M24 32 L42 38" className="wf-brow" />
              <path d="M72 32 L54 38" className="wf-brow" />
            </g>
            <path d="M36 62 Q48 54 60 62" className="wf-mouth wf-mouth-angry" />
            <path d="M36 58 Q48 66 60 58" className="wf-mouth wf-mouth-calm" />
          </>
        ) : (
          <path d="M36 58 Q48 66 60 58" className="wf-mouth" />
        )}
      </g>
      <rect x="26" y="78" width="44" height="28" rx="8" className="wf-body" />
      <rect x="36" y="86" width="24" height="4" rx="2" className="wf-chest" />
      <rect x="36" y="94" width="14" height="4" rx="2" className="wf-chest" />
    </svg>
  );
}

function Company({ lit }: { lit: boolean }) {
  return (
    <svg viewBox="0 0 96 110" className="wf-company" aria-hidden>
      <rect x="16" y="14" width="64" height="92" rx="6" className="wf-bld" />
      {[0, 1, 2].map((r) =>
        [0, 1].map((k) => (
          <rect
            key={`${r}-${k}`}
            x={30 + k * 24}
            y={26 + r * 20}
            width="14"
            height="11"
            rx="2"
            className={`wf-win${lit ? " is-lit" : ""}`}
          />
        )),
      )}
      <rect x="40" y="82" width="16" height="24" rx="3" className="wf-door" />
    </svg>
  );
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export function AuthStage() {
  const [v, setV] = useState<View>(START);

  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      setV({
        ...START,
        slot: 4,
        lit: true,
        bubble: { slot: 4, text: "Welcome aboard!", kind: "happy" },
      });
      return;
    }
    let alive = true;
    const set = (p: Partial<View>) => alive && setV((s) => ({ ...s, ...p }));
    const say = async (slot: number, text: string, ms: number, kind?: "angry" | "happy") => {
      set({ bubble: { slot, text, kind } });
      await sleep(ms);
      set({ bubble: null });
      await sleep(250);
    };
    const move = async (slot: number) => {
      set({ slot, bubble: null });
      await sleep(1000);
    };

    (async () => {
      while (alive) {
        const issues = pickIssues(pickRounds());
        setV(START);
        await sleep(900);
        if (!alive) return;
        await move(1);
        await say(1, "Reading your CV", 1200);
        await say(1, "Draft ready", 1100);
        await move(2);
        for (const [complaint, fix] of issues) {
          if (!alive) return;
          setV((s) => ({ ...s, mood: "angry", shake: s.shake + 1 }));
          await say(2, complaint, 2100, "angry");
          await move(1);
          await say(1, fix, 1400);
          await move(2);
        }
        set({ mood: "happy" });
        await say(
          2,
          issues.length ? "Now it fits. Send it." : "Looks right. Send it.",
          1700,
          "happy",
        );
        await move(3);
        set({ glow: true });
        await say(3, "Ready for you", 1300);
        await say(3, "Applying now", 1300);
        await move(4);
        await say(4, "Can you interview Monday?", 2000);
        set({ lit: true });
        set({ confetti: Date.now() });
        await say(4, "Welcome aboard!", 2800, "happy");
        set({ hidden: true });
        await sleep(900);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const bubble = (slot: number) =>
    v.bubble?.slot === slot ? (
      <div
        key={v.bubble.text}
        className={`wf-say${v.bubble.kind ? ` is-${v.bubble.kind}` : ""}`}
        role="presentation"
      >
        {v.bubble.text}
      </div>
    ) : null;

  const paperTop = v.slot === 0 || v.slot === 3 ? 100 : 72;

  return (
    <div
      className="wf"
      role="img"
      aria-label="An illustration: a CV is written by one assistant and checked by another, which sends it back with a different complaint each time until it is right. You apply with it and a company replies."
    >
      <div className="wf-stage">
        <div className="wf-slot">
          <div className="wf-user">
            <span>You</span>
          </div>
          <small>Your CV and a job ad</small>
        </div>
        <div className="wf-slot">
          {bubble(1)}
          <Robot />
          <small>Writer</small>
        </div>
        <div className="wf-slot">
          {bubble(2)}
          <Robot mood={v.mood} shake={v.shake} />
          <small>Critic</small>
        </div>
        <div className="wf-slot">
          {bubble(3)}
          <div className={`wf-user${v.glow ? " is-on" : ""}`}>
            <span>You</span>
          </div>
          <small>A CV made for that job</small>
        </div>
        <div className="wf-slot">
          {bubble(4)}
          <Company lit={v.lit} />
          <small>The company</small>
          {v.confetti > 0 && (
            <div className="wf-confetti" key={v.confetti} aria-hidden>
              {Array.from({ length: 14 }, (_, i) => (
                <i key={i} />
              ))}
            </div>
          )}
        </div>
        <div
          className={`wf-paper${v.hidden ? " is-hidden" : ""}`}
          style={{ left: `${10 + v.slot * 20}%`, top: paperTop }}
          aria-hidden
        >
          <i />
          <i />
          <i />
          <i />
        </div>
      </div>
      <p className="wf-caption">
        {APP_NAME} writes your CV, has a second assistant check it, and sends it back until it is
        right. Then you apply.
      </p>
    </div>
  );
}
