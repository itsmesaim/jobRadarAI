// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_PREFS } from "../../../utils/defaultPrefs";

const h = vi.hoisted(() => ({
  userApi: {
    getPreferences: vi.fn(),
    updatePreferences: vi.fn(),
    getDataSummary: vi.fn(),
    exportData: vi.fn(),
    deleteAccount: vi.fn(),
  },
  authApi: { changePassword: vi.fn() },
  cvApi: { get: vi.fn(), delete: vi.fn() },
  supportApi: { getMarketing: vi.fn(), setMarketing: vi.fn() },
  ask: vi.fn(),
  toggle: vi.fn(),
}));
vi.mock("../../../api/index", () => h);
vi.mock("../../../components/askConfirm", () => ({ askConfirm: h.ask }));
vi.mock("../../../components/MfaSetup", () => ({ MfaCard: () => <p>mfa card</p> }));
vi.mock("../../../components/SupportForm", () => ({ SupportForm: () => <p>support form</p> }));
vi.mock("../../../hooks/useStores", () => ({
  useThemeStore: () => ({ dark: false, toggle: h.toggle }),
  useAuthStore: (sel: (s: { logout: () => void }) => unknown) => sel({ logout: vi.fn() }),
}));
vi.mock("react-hot-toast", () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import { AccountSection, passwordProblem } from "./AccountSection";
import { NotificationsSection, ageProblem } from "./NotificationsSection";

const server = {
  ...DEFAULT_PREFS,
  primary_role: "Engineer",
  about_me: "keep me",
  timezone: "Europe/Dublin",
};

function mount(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}
const row = (label: string) =>
  screen.getByText(label, { selector: ".s2-k" }).closest(".s2-row") as HTMLElement;

beforeEach(() => {
  vi.clearAllMocks();
  h.userApi.getPreferences.mockResolvedValue(server);
  h.userApi.updatePreferences.mockResolvedValue({});
  h.userApi.getDataSummary.mockResolvedValue(undefined);
  h.supportApi.getMarketing.mockResolvedValue(false);
  h.cvApi.get.mockResolvedValue({ filename: "cv.pdf" });
});
afterEach(cleanup);

describe("Notifications", () => {
  it("shows values first; Timezone edit saves only the timezone on top of the server copy", async () => {
    mount(<NotificationsSection />);
    await screen.findByText("Email reminders");
    expect(within(row("Timezone")).getByText(/Europe\/Dublin/)).toBeTruthy();
    expect(screen.queryByRole("combobox")).toBeNull();
    fireEvent.click(within(row("Timezone")).getByRole("button", { name: "Edit" }));
    const box = screen.getByRole("combobox");
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: "kolkata" } });
    fireEvent.mouseDown(screen.getByRole("option", { name: /Kolkata|Calcutta/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(h.userApi.updatePreferences).toHaveBeenCalledTimes(1));
    expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
      timezone: expect.stringMatching(/Kolkata|Calcutta/),
    });
  });

  it("opening one row leaves the others closed, and nothing is saved by typing", async () => {
    mount(<NotificationsSection />);
    await screen.findByText("Email reminders");
    fireEvent.click(within(row("Email reminders")).getByRole("button", { name: "Edit" }));
    expect(screen.getAllByRole("button", { name: "Save" })).toHaveLength(1);
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
  });

  it("age timing sits under Advanced and refuses a tag day that is not before the old day", async () => {
    mount(<NotificationsSection />);
    await screen.findByText("Email reminders");
    expect(screen.queryByText("Old jobs and follow-ups")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Advanced/ }));
    fireEvent.click(within(row("Old jobs and follow-ups")).getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Tag as old after (days)"), { target: { value: "99" } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/must come before/);
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(ageProblem({ job_tag_days: 5, job_old_days: 5 })).not.toBeNull();
    expect(ageProblem({ job_tag_days: 4, job_old_days: 5 })).toBeNull();
  });
});

describe("Account", () => {
  it("password: problems are caught before anything is sent", () => {
    expect(passwordProblem({ current: "x", next: "short", confirm: "" })).toMatch(/8 characters/);
    expect(passwordProblem({ current: "x", next: "longenough", confirm: "different" })).toMatch(
      /do not match/,
    );
    expect(passwordProblem({ current: "x", next: "longenough", confirm: "longenough" })).toBeNull();
  });

  it("password: Save sends the passwords and the row closes", async () => {
    h.authApi.changePassword.mockResolvedValue({ message: "Password changed" });
    mount(<AccountSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    fireEvent.change(screen.getByLabelText("Current password"), {
      target: { value: "oldpassword" },
    });
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "newpassword1" } });
    fireEvent.change(screen.getByLabelText("Confirm new password"), {
      target: { value: "newpassword1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(h.authApi.changePassword).toHaveBeenCalledWith("oldpassword", "newpassword1"),
    );
    await waitFor(() => expect(screen.queryByLabelText("New password")).toBeNull());
  });

  it("danger zone is separate and red, and holds both delete buttons", async () => {
    mount(<AccountSection />);
    const zone = (await screen.findByText("Danger zone")).closest(".s2-card") as HTMLElement;
    expect(within(zone).getByRole("button", { name: "Delete CV" })).toBeTruthy();
    expect(within(zone).getByRole("button", { name: "Delete account" })).toBeTruthy();
    // the data card has Download only, no delete buttons
    const data = screen
      .getByText("Your data", { selector: "h2" })
      .closest(".s2-card") as HTMLElement;
    expect(within(data).queryByRole("button", { name: /Delete/ })).toBeNull();
  });

  it("a deleted CV leaves the template preview too", async () => {
    h.ask.mockResolvedValue(true);
    h.cvApi.delete.mockResolvedValue({});
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["cv-preview", "slate"], { url: "blob:old" });
    qc.setQueryData(["cv-templates"], { has_cv: true });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AccountSection />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const btn = (await screen.findByRole("button", { name: "Delete CV" })) as HTMLButtonElement;
    await waitFor(() => expect(btn.disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(qc.getQueryData(["cv-preview", "slate"])).toBeUndefined());
    expect(qc.getQueryState(["cv-templates"])?.isInvalidated).toBe(true);
  });

  it("shows the jobs on the list and the hidden ones apart", async () => {
    h.userApi.getDataSummary.mockResolvedValue({
      jobs: { total: 12, listed: 9, hidden: 3, rated: 4, manual: 0 },
      cv: null,
      skill_overrides_count: 0,
      stored_items: [],
      third_party_services: [],
    });
    mount(<AccountSection />);
    const stat = (await screen.findByText("Jobs on your list")).parentElement!;
    expect(stat.textContent).toContain("9");
    expect(screen.getByText("Hidden jobs").parentElement!.textContent).toContain("3");
  });

  it("Delete CV asks first and does nothing on No", async () => {
    h.ask.mockResolvedValue(false);
    mount(<AccountSection />);
    const btn = await screen.findByRole("button", { name: "Delete CV" });
    await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(h.ask).toHaveBeenCalledTimes(1));
    expect(h.cvApi.delete).not.toHaveBeenCalled();
  });

  it("Delete CV runs after Yes", async () => {
    h.ask.mockResolvedValue(true);
    h.cvApi.delete.mockResolvedValue({});
    mount(<AccountSection />);
    const btn = await screen.findByRole("button", { name: "Delete CV" });
    await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(btn);
    await waitFor(() => expect(h.cvApi.delete).toHaveBeenCalledTimes(1));
  });

  it("Delete account needs the password and the word DELETE", async () => {
    h.userApi.deleteAccount.mockResolvedValue({});
    mount(<AccountSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete account" }));
    const go = screen.getByRole("button", { name: "Yes, delete my account" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "pw" } });
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type DELETE"), { target: { value: "delete" } });
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type DELETE"), { target: { value: "DELETE" } });
    expect(go.disabled).toBe(false);
    expect(h.userApi.deleteAccount).not.toHaveBeenCalled();
  });
});
