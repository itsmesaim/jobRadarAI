// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  configure,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_PREFS } from "../../../utils/defaultPrefs";

// Slow only when the whole suite runs at once: wait longer instead of failing by the clock.
configure({ asyncUtilTimeout: 10_000 });
vi.setConfig({ testTimeout: 30_000 });

const h = vi.hoisted(() => ({
  userApi: {
    getPreferences: vi.fn(),
    updatePreferences: vi.fn(),
    tidyNotes: vi.fn(),
    checkBoard: vi.fn(),
    getSkillOverrides: vi.fn(),
    addSkillOverride: vi.fn(),
    deleteSkillOverride: vi.fn(),
    getAiModels: vi.fn(),
    requestModel: vi.fn(),
    regenerateCalibrationNotes: vi.fn(),
    getCalibration: vi.fn(() =>
      Promise.resolve({ feedback: [], rules: [], min_feedback: 3, updated_at: null }),
    ),
  },
  cvApi: { get: vi.fn(), upload: vi.fn() },
  crawlerApi: { status: vi.fn() },
  ask: vi.fn(),
}));
vi.mock("../../../api/index", () => h);
vi.mock("../../../components/askConfirm", () => ({ askConfirm: h.ask }));
vi.mock("react-hot-toast", () => {
  const t = Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() });
  return { default: t };
});

import toast from "react-hot-toast";
import { AiSection, pickValue, providerChanged } from "./AiSection";
import { DocumentsSection, toggleFlagship } from "./DocumentsSection";
import { JobSearchSection, modeSummary } from "./JobSearchSection";
import { ProfileSection, uploadProblem } from "./ProfileSection";

const server = {
  ...DEFAULT_PREFS,
  primary_role: "Engineer",
  secondary_roles: ["Developer"],
  about_me: "keep me",
  about_me_from_cv: "from cv",
  link_github: "github.com/me",
  nationality: "Irish",
  showcase_projects: ["Alpha"],
  rating_provider: "",
  rating_model: "",
  key_skills: ["Python"],
  ats_boards: [],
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
const edit = (label: string) =>
  fireEvent.click(within(row(label)).getByRole("button", { name: /Edit|Answer/ }));
const save = () => fireEvent.click(screen.getByRole("button", { name: "Save" }));

beforeEach(() => {
  vi.clearAllMocks();
  h.userApi.getPreferences.mockResolvedValue(server);
  h.userApi.updatePreferences.mockResolvedValue({});
  h.userApi.getSkillOverrides.mockResolvedValue({ overrides: [] });
  h.userApi.getAiModels.mockResolvedValue({
    models: [
      { id: "a", provider: "deepseek", model: "flash", label: "DeepSeek Flash", is_default: true },
      { id: "b", provider: "openai", model: "nano", label: "GPT Nano" },
    ],
  });
  h.cvApi.get.mockResolvedValue({
    filename: "cv.pdf",
    structured: {
      skills: ["a"],
      projects: [{ name: "Alpha" }, { name: "Beta" }],
      experience: [{ title: "Dev", company: "Acme" }],
    },
  });
  h.crawlerApi.status.mockResolvedValue({
    daily_token_limit: 100,
    daily_tokens_used: 40,
    monthly_token_limit: 1000,
    monthly_tokens_used: 100,
  });
});
afterEach(cleanup);

describe("Profile", () => {
  it("counts the skills, not the groups they are in, as the Account page does", async () => {
    h.cvApi.get.mockResolvedValue({
      filename: "cv.pdf",
      structured: {
        skills: [
          { category: "Languages", items: ["Python", "TypeScript", "SQL"] },
          { category: "Tools", items: ["Docker", "Git"] },
        ],
        projects: [],
        experience: [],
      },
    });
    mount(<ProfileSection />);
    expect(await screen.findByText(/5 skills in 2 groups, 0 projects/)).toBeTruthy();
  });

  it("does not say there is no CV while it is still loading", async () => {
    h.cvApi.get.mockReturnValue(new Promise(() => {}));
    mount(<ProfileSection />);
    expect(await screen.findByText("Used to score jobs and write tailored CVs")).toBeTruthy();
    expect(screen.queryByText(/No CV yet/)).toBeNull();
  });

  it("checks a CV file before upload", () => {
    expect(uploadProblem({ name: "cv.pdf", size: 1000 })).toBeNull();
    expect(uploadProblem({ name: "cv.exe", size: 1000 })).toMatch(/Only PDF/);
    expect(uploadProblem({ name: "cv.pdf", size: 6 * 1024 * 1024 })).toBe("Max 5MB");
  });

  it("links save only the link fields, on top of the newest server copy", async () => {
    mount(<ProfileSection />);
    await screen.findByText("Links on your CV");
    edit("Links on your CV");
    fireEvent.change(screen.getByPlaceholderText("linkedin.com/in/your-name"), {
      target: { value: "linkedin.com/in/me" },
    });
    save();
    await waitFor(() => expect(h.userApi.updatePreferences).toHaveBeenCalledTimes(1));
    expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
      link_linkedin: "linkedin.com/in/me",
      link_github: "github.com/me",
      link_website: server.link_website,
    });
  });

  it("name and location can be corrected", async () => {
    h.userApi.getPreferences.mockResolvedValue({
      ...server,
      name: "Rley Tstr",
      cv_location: "Dubln",
    });
    mount(<ProfileSection />);
    expect(await screen.findByText("Rley Tstr · Dubln")).toBeTruthy();
    edit("Name and location");
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "" } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/at least 2/);
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Riley Tester" } });
    fireEvent.change(screen.getByLabelText(/^Location/), { target: { value: "Dublin" } });
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        name: "Riley Tester",
        cv_location: "Dublin",
      }),
    );
  });

  it("a new CV replaces the template preview, and says one thing", async () => {
    h.cvApi.upload.mockResolvedValue({ structured: { parse_warnings: ["Check the dates"] } });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["cv-preview", "slate"], { url: "blob:old" });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ProfileSection />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText("cv.pdf");
    const file = new File(["x"], "new.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("CV file"), { target: { files: [file] } });
    await waitFor(() => expect(qc.getQueryData(["cv-preview", "slate"])).toBeUndefined());
    const said = [...vi.mocked(toast).mock.calls, ...vi.mocked(toast.success).mock.calls];
    expect(said).toHaveLength(1);
    expect(said[0][0]).toMatch(/Check what we read/);
  });

  it("Tidy up only suggests: the notes change after Accept and Save, not before", async () => {
    h.userApi.tidyNotes.mockResolvedValue("Tidy notes");
    mount(<ProfileSection />);
    await screen.findByText("Your notes");
    edit("Your notes");
    fireEvent.click(screen.getByRole("button", { name: "Tidy up" }));
    expect(await screen.findByText("Tidy notes")).toBeTruthy();
    expect((screen.getByLabelText("Your notes") as HTMLTextAreaElement).value).toBe("keep me");
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect((screen.getByLabelText("Your notes") as HTMLTextAreaElement).value).toBe("Tidy notes");
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        about_me: "Tidy notes",
      }),
    );
  });

  it("an upload runs only when a file is chosen", async () => {
    h.cvApi.upload.mockResolvedValue({ structured: {} });
    mount(<ProfileSection />);
    await screen.findByText("cv.pdf");
    expect(h.cvApi.upload).not.toHaveBeenCalled();
    const file = new File(["x"], "new.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("CV file"), { target: { files: [file] } });
    await waitFor(() => expect(h.cvApi.upload).toHaveBeenCalledWith(file));
  });
});

describe("Job search", () => {
  it("summarises work mode", () => {
    expect(modeSummary({ remote: true, hybrid: true, onsite: false })).toBe("remote, hybrid");
    expect(modeSummary({ remote: false, hybrid: false, onsite: false })).toBe("No preference");
  });

  it("role row saves role and also-search together, nothing else", async () => {
    mount(<JobSearchSection />);
    await screen.findByText("Key skills");
    edit("Role");
    fireEvent.change(screen.getByDisplayValue("Engineer"), { target: { value: "Data Engineer" } });
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        primary_role: "Data Engineer",
        secondary_roles: ["Developer"],
      }),
    );
  });

  it("auto-scoring is on by default and can be switched off on its own", async () => {
    mount(<JobSearchSection />);
    await screen.findByText("Key skills");
    expect(within(row("Auto-scoring")).getByText(/^On/)).toBeTruthy();
    edit("Auto-scoring");
    fireEvent.click(screen.getByRole("checkbox"));
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({ auto_score: false }),
    );
  });

  it("a stuck save ends with a clear error and keeps what was typed", async () => {
    const slow = "This is taking too long. Try again.";
    h.userApi.updatePreferences.mockRejectedValue(
      Object.assign(new Error(slow), { response: { status: 408, data: { detail: slow } } }),
    );
    mount(<JobSearchSection />);
    await screen.findByText("Key skills");
    edit("Role");
    const input = screen.getByRole("textbox", { name: "Primary role" }) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Data Engineer" } });
    save();
    expect((await screen.findByRole("alert")).textContent).toBe(slow);
    expect(input.value).toBe("Data Engineer");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
  });

  it("the rare options sit under Advanced and a bad board link is refused", async () => {
    h.userApi.checkBoard.mockResolvedValue({ ok: false, message: "Not a careers board" });
    mount(<JobSearchSection />);
    await screen.findByText("Key skills");
    expect(screen.queryByText("Company career pages")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Advanced/ }));
    edit("Company career pages");
    fireEvent.change(screen.getByPlaceholderText(/greenhouse/), {
      target: { value: "https://nope.example" },
    });
    fireEvent.keyDown(screen.getByPlaceholderText(/greenhouse/), { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toBe("Not a careers board");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("CV and documents", () => {
  it("flagship picks keep their order and toggle off", () => {
    expect(toggleFlagship(["A"], "B")).toEqual(["A", "B"]);
    expect(toggleFlagship(["A", "B"], "A")).toEqual(["B"]);
    expect(toggleFlagship(["A"], "  ")).toEqual(["A"]);
    const full = Array.from({ length: 12 }, (_, i) => `p${i}`);
    expect(toggleFlagship(full, "extra")).toEqual(full);
  });

  it("flagship text typed but not added is saved too", async () => {
    mount(<DocumentsSection />);
    await screen.findByText("Flagship work");
    edit("Flagship work");
    fireEvent.change(await screen.findByPlaceholderText(/Not on the list/), {
      target: { value: "Side project" },
    });
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        showcase_projects: ["Alpha", "Side project"],
      }),
    );
  });

  it("flagship save sends the picked order only", async () => {
    mount(<DocumentsSection />);
    await screen.findByText("Flagship work");
    edit("Flagship work");
    fireEvent.click(await screen.findByRole("button", { name: /Beta/ }));
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        showcase_projects: ["Alpha", "Beta"],
      }),
    );
  });
});

describe("AI and credits", () => {
  it("a provider change is detected, and the default is the empty pick", () => {
    expect(
      providerChanged({ provider: "", model: "" }, { provider: "openai", model: "nano" }),
    ).toBe(true);
    expect(
      providerChanged({ provider: "openai", model: "a" }, { provider: "openai", model: "b" }),
    ).toBe(false);
    expect(pickValue({ provider: "", model: "" })).toBe("__default__");
  });

  it("shows credits left and keeps the models under Advanced", async () => {
    mount(<AiSection />);
    expect(await screen.findByText("AI credits today")).toBeTruthy();
    expect(screen.getAllByText(/ left$/).length).toBeGreaterThan(0);
    expect(screen.queryByText("Rating model")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Advanced/ }));
    expect(screen.getByText("Rating model")).toBeTruthy();
  });

  it("switching provider asks first; No saves nothing", async () => {
    h.ask.mockResolvedValue(false);
    mount(<AiSection />);
    fireEvent.click(await screen.findByRole("button", { name: /Advanced/ }));
    edit("Rating model");
    fireEvent.click(await screen.findByRole("button", { name: /GPT Nano/ }));
    save();
    await waitFor(() => expect(h.ask).toHaveBeenCalledTimes(1));
    expect(h.userApi.updatePreferences).not.toHaveBeenCalled();
    expect((await screen.findByRole("alert")).textContent).toBe("Not switched.");
  });

  it("switching provider saves after Yes, changing only that model's fields", async () => {
    h.ask.mockResolvedValue(true);
    mount(<AiSection />);
    fireEvent.click(await screen.findByRole("button", { name: /Advanced/ }));
    edit("Rating model");
    fireEvent.click(await screen.findByRole("button", { name: /GPT Nano/ }));
    save();
    await waitFor(() =>
      expect(h.userApi.updatePreferences).toHaveBeenCalledWith({
        rating_provider: "openai",
        rating_model: "nano",
      }),
    );
  });
});

describe("a model that is gone", () => {
  it.each([
    ["nano", /We use GPT Nano now/],
    ["", /without asking you/],
  ])("tells the user what happens (now=%s)", async (now, text) => {
    h.userApi.getPreferences.mockResolvedValue({
      ...server,
      rating_provider: "openai",
      rating_model: "old",
    });
    h.userApi.getAiModels.mockImplementation((purpose: string) =>
      Promise.resolve({
        models: [{ id: "b", provider: "openai", model: "nano", label: "GPT Nano" }],
        replaced: purpose === "rating" ? { now } : null,
      }),
    );
    mount(<AiSection />);
    expect((await screen.findByRole("status")).textContent).toMatch(text);
  });
});
