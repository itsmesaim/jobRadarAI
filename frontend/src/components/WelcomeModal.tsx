import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  Compass,
  FileText,
  KanbanSquare,
  MessageSquare,
  Search,
  Target,
  X,
} from "lucide-react";
import { userApi } from "../api/index";
import { FaqRichText } from "./FaqRichText";
import { Overlay } from "./Modal";
import { START_TOUR } from "./SetupTour";

const OFFERS = [
  {
    icon: Search,
    title: "Jobs found for you",
    desc: "We search job boards and the company career pages you add, in the countries you pick.",
  },
  {
    icon: Target,
    title: "An honest score",
    desc: "Each job is scored against your CV, with what you have and what is missing.",
  },
  {
    icon: FileText,
    title: "A CV and cover letter per job",
    desc: "Written from your own CV. We do not invent experience.",
  },
  {
    icon: MessageSquare,
    title: "A chat for every job",
    desc: "Ask why it scored that way, or get help with application form questions.",
  },
  {
    icon: KanbanSquare,
    title: "Applications in one place",
    desc: "Move jobs from Saved to Applied to Offer, and get reminded to follow up.",
  },
];

interface Props {
  forceOpen?: boolean;
  onClose?: () => void;
}

/** The Help window: what the app does, and answers to common questions. */
export function WelcomeModal({ forceOpen = false, onClose }: Props = {}) {
  const [tab, setTab] = useState<"offers" | "faq">("offers");
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState(""); // only set on submit

  const faq = useQuery({
    queryKey: ["faq", query],
    queryFn: () => userApi.getFaq(query),
    enabled: forceOpen && tab === "faq",
  });

  if (!forceOpen) return null;

  const close = () => onClose?.();
  const reply = faq.data?.answer?.reply;
  const items = faq.data?.hits?.length ? faq.data.hits : faq.data?.items || [];

  return (
    <Overlay onClick={close} onEscape={close} zIndex={1200}>
      <div
        className="card help-window"
        role="dialog"
        aria-labelledby="help-title"
        onClick={(e) => e.stopPropagation()}
      >
        <button type="button" className="help-close" onClick={close} aria-label="Close help">
          <X size={16} />
        </button>
        <h3 id="help-title" className="help-title">
          How can we help?
        </h3>

        <div className="help-tabs" role="tablist">
          {(
            [
              ["offers", "What you get"],
              ["faq", "Questions"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              className={`btn ${tab === id ? "btn-primary" : "btn-ghost"}`}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "offers" ? (
          <>
            <ul className="help-offers">
              {OFFERS.map(({ icon: Icon, title, desc }) => (
                <li key={title}>
                  <span className="help-offer-icon">
                    <Icon size={18} />
                  </span>
                  <span>
                    <strong>{title}</strong>
                    <span>{desc}</span>
                  </span>
                </li>
              ))}
            </ul>
            <button
              type="button"
              className="btn btn-primary help-tour-button"
              onClick={() => {
                close();
                window.dispatchEvent(new Event(START_TOUR));
              }}
            >
              <Compass size={16} /> Show me around
            </button>
          </>
        ) : (
          <>
            <form
              className="help-search"
              onSubmit={(e) => {
                e.preventDefault();
                setQuery(draft.trim().slice(0, 500));
                setOpen(null);
              }}
            >
              <input
                className="input"
                aria-label="Your question"
                value={draft}
                onChange={(e) => {
                  setDraft(e.target.value.slice(0, 500));
                  if (!e.target.value) setQuery("");
                }}
                placeholder="Type your question"
              />
              <button type="submit" className="btn btn-primary" disabled={faq.isFetching}>
                Ask
              </button>
            </form>
            {reply && (
              <div className="help-reply">
                <FaqRichText text={reply} />
              </div>
            )}
            {query && !faq.isFetching && !reply && (
              <p className="help-empty">
                We do not have an answer for that. Pick a question below, or write to us from
                Settings, Help.
              </p>
            )}
            <div className="help-questions">
              {items.map((item) => (
                <div key={item.id} className="help-question">
                  <button
                    type="button"
                    aria-expanded={open === item.id}
                    onClick={() => setOpen(open === item.id ? null : item.id)}
                  >
                    {item.question}
                    <ChevronDown size={16} />
                  </button>
                  {open === item.id && (
                    <div className="help-answer">
                      <FaqRichText text={item.answer} />
                    </div>
                  )}
                </div>
              ))}
              {faq.isLoading && <p className="help-empty">Loading...</p>}
            </div>
          </>
        )}
      </div>
    </Overlay>
  );
}
