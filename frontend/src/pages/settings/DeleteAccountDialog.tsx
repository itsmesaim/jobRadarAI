import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Skull } from "lucide-react";
import { userApi } from "../../api/index";
import { Overlay } from "../../components/Modal";
import { useAuthStore } from "../../hooks/useStores";

/** Password and the word DELETE are both needed before the button works. */
export function DeleteAccountDialog({ onClose }: { onClose: () => void }) {
  const logout = useAuthStore((s) => s.logout);
  const [password, setPassword] = useState("");
  const [word, setWord] = useState("");
  const del = useMutation({
    mutationFn: () => userApi.deleteAccount(password),
    onSuccess: () => {
      logout();
      window.location.href = "/login";
    },
    onError: (err: { response?: { data?: { detail?: string } } }) =>
      toast.error(
        err.response?.data?.detail === "Incorrect password."
          ? "Incorrect password."
          : "Failed to delete account",
      ),
  });
  return (
    <Overlay onClick={onClose} onEscape={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="del-acct-title"
        onClick={(e) => e.stopPropagation()}
        className="card s2-dialog"
      >
        <h3 id="del-acct-title">
          <Skull size={20} /> Delete everything?
        </h3>
        <p>
          This permanently deletes your account, CV, preferences, skill overrides, and all saved
          jobs. No undo. No backup.
        </p>
        <p className="s2-note">
          Enter your password and type <strong>DELETE</strong> to confirm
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
          aria-label="Type DELETE"
          placeholder="DELETE"
          value={word}
          onChange={(e) => setWord(e.target.value)}
        />
        <div className="s2-actions">
          <button
            type="button"
            className="btn btn-danger"
            disabled={word !== "DELETE" || !password || del.isPending}
            onClick={() => del.mutate()}
          >
            {del.isPending ? "Deleting..." : "Yes, delete my account"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </Overlay>
  );
}
