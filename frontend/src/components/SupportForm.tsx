import { useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { supportApi } from "../api";

export function MarketingToggle() {
  const [on, setOn] = useState<boolean | null>(null);
  useEffect(() => {
    supportApi
      .getMarketing()
      .then(setOn)
      .catch(() => setOn(false));
  }, []);
  if (on === null) return null;
  return (
    <label style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
      <input
        type="checkbox"
        checked={on}
        onChange={async (e) => {
          const v = e.target.checked;
          setOn(v);
          try {
            await supportApi.setMarketing(v);
            toast.success(v ? "You will get offers and news" : "Unsubscribed from offers");
          } catch {
            setOn(!v);
            toast.error("Could not save. Try again.");
          }
        }}
      />
      <span>
        Email me about new features and offers
        <br />
        <small style={{ color: "var(--text-secondary)" }}>
          Off by default. Service notices such as downtime are always sent.
        </small>
      </span>
    </label>
  );
}

export function SupportForm() {
  const [kind, setKind] = useState("bug");
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  const send = async () => {
    if (!text.trim()) return;
    setSending(true);
    try {
      const res = await supportApi.send(kind, text);
      toast.success(res.message);
      setText("");
    } catch (err: any) {
      const d = err?.response?.data?.detail;
      toast.error(typeof d === "string" ? d : "Could not send. Try again.");
    } finally {
      setSending(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: 10, maxWidth: 520 }}>
      <select
        className="input"
        value={kind}
        onChange={(e) => setKind(e.target.value)}
        aria-label="What is this about?"
      >
        <option value="bug">Report a problem</option>
        <option value="question">Ask a question</option>
        <option value="more_credits">Ask for more credits</option>
        <option value="other">Something else</option>
      </select>
      <textarea
        className="input"
        rows={4}
        maxLength={2000}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="What happened, or what do you need?"
        aria-label="Your message"
      />
      <button className="btn btn-primary" onClick={send} disabled={sending || !text.trim()}>
        {sending ? "Sending..." : "Send message"}
      </button>
    </div>
  );
}
