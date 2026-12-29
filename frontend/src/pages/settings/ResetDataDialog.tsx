import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { RotateCcw } from "lucide-react";
import { userApi } from "../../api/index";
import { Overlay } from "../../components/Modal";
import { downloadMyData } from "../../utils/downloadMyData";

/** The sign-in and the look of the app stay; everything else starts again. */
function forgetThisBrowser() {
  for (const key of Object.keys(localStorage))
    if (key !== "token" && key !== "theme") localStorage.removeItem(key);
  sessionStorage.clear();
}

/** Password and the word RESET are both needed before the button works. */
export function ResetDataDialog({ onClose }: { onClose: () => void }) {
  const [password, setPassword] = useState("");
  const [word, setWord] = useState("");
  const reset = useMutation({
    mutationFn: () => userApi.resetData(password, word),
    onSuccess: () => {
      forgetThisBrowser();
      window.location.assign("/welcome"); // a full load, so nothing old stays in memory
    },
    onError: (err: { response?: { data?: { detail?: string } } }) =>
      toast.error(err.response?.data?.detail || "Could not reset your data"),
  });
  return (
    <Overlay onClick={onClose} onEscape={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="reset-data-title"
        onClick={(e) => e.stopPropagation()}
        className="card s2-dialog"
      >
        <h3 id="reset-data-title">
          <RotateCcw size={20} /> Reset my data?
        </h3>
        <p>
          This deletes your CV, every job (applied ones too), scores, chats, tailored CVs and
          letters, and your settings. No undo.
        </p>
        <p>
          Your account, sign-in, credits, usage, limits, email reminder choice and time zone stay.
          No credits are given back. You can reset once every 24 hours.
        </p>
        <button type="button" className="btn btn-secondary" onClick={() => void downloadMyData()}>
          Download my data first
        </button>
        <p className="s2-note">
          Enter your password and type <strong>RESET</strong> to confirm
        </p>
        <input
          className="input"
          type="password"
          aria-label="Your password"
          placeholder="Your password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <input
          className="input"
          aria-label="Type RESET"
          placeholder="RESET"
          value={word}
          onChange={(e) => setWord(e.target.value)}
        />
        <div className="s2-actions">
          <button
            type="button"
            className="btn btn-danger"
            disabled={word !== "RESET" || !password || reset.isPending}
            onClick={() => reset.mutate()}
          >
            {reset.isPending ? "Deleting..." : "Reset my data"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </Overlay>
  );
}
