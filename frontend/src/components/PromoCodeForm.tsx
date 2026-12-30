import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { userApi } from "../api/index";
import { getErrorDetail } from "../api/client";
import { refreshCredits } from "../utils/credits";

export function PromoCodeForm() {
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const use = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      toast.success((await userApi.usePromoCode(code.trim())).message);
      setCode("");
      refreshCredits(qc);
    } catch (err) {
      toast.error(getErrorDetail(err) || "The code could not be checked. Try again.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="promo-code" onSubmit={use}>
      <input
        className="input"
        aria-label="Promo code"
        placeholder="Promo code"
        maxLength={40}
        value={code}
        onChange={(e) => setCode(e.target.value)}
      />
      <button className="btn btn-secondary" disabled={busy || !code.trim()}>
        Use code
      </button>
    </form>
  );
}
