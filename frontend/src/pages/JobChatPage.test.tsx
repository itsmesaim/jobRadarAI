// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_PREFS } from "../utils/defaultPrefs";

// Slow only when the whole suite runs at once: wait longer instead of failing by the clock.
configure({ asyncUtilTimeout: 10_000 });
vi.setConfig({ testTimeout: 30_000 });

const h = vi.hoisted(() => ({ getPreferences: vi.fn(), updatePreferences: vi.fn() }));
const extra = vi.hoisted(() => ({ job: {} as object }));
const chat = vi.hoisted(() => ({
  post: vi.fn(),
  pack: vi.fn(),
  downloadCv: vi.fn(),
  rate: vi.fn(),
  listing: vi.fn(async (): Promise<{ status?: string }> => ({})),
  status: vi.fn(async (): Promise<object> => ({})),
}));
const unfaked = vi.hoisted(() => [] as string[]);
vi.mock("../api/index", () => {
  const api = (answers: Record<string, unknown>) =>
    new Proxy(answers, {
      get: (t, m: string) =>
        m in t
          ? t[m]
          : async () => {
              unfaked.push(m); // pages catch errors, so the test is failed after it ends
              throw new Error(`the test does not fake ${m}()`);
            },
      has: () => true,
    });
  const job = {
    id: "j1",
    title: "Data Engineer",
    company: "Acme",
    matched_strengths: [],
    gaps: [],
  };
  return {
    jobsApi: api({
      get: async () => ({ ...job, ...extra.job }),
      getChat: async () => ({ messages: [] }),
      listingStatus: chat.listing,
      postChat: chat.post,
      streamApplyPack: chat.pack,
      rateOne: chat.rate,
      downloadApplyPackCv: chat.downloadCv,
      getPackReview: async () => ({ items: [], pending: 0, letter_words: 0, has_opening: true }),
      list: async () => ({ jobs: [] }),
    }),
    userApi: api({
      ...h,
      getAiModels: async () => ({ models: [{ provider: "openai", model: "nano", label: "Nano" }] }),
    }),
    cvApi: api({}),
    authApi: api({}),
    crawlerApi: api({ status: () => chat.status() }),
    supportApi: api({}),
    hasCv: () => true,
  };
});
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

import toast from "react-hot-toast";
import { JobChatPage } from "./JobChatPage";

window.HTMLElement.prototype.scrollTo = () => {};
window.matchMedia = () =>
  ({ matches: false, addEventListener() {}, removeEventListener() {} }) as never;
localStorage.setItem("jr-advanced", "1"); // the model pickers are an advanced option
afterEach(() => {
  cleanup();
  sessionStorage.clear();
  expect(unfaked.splice(0)).toEqual([]);
});

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/jobs/j1"]}>
        <Routes>
          <Route path="/jobs/:jobId" element={<JobChatPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
const picker = async () =>
  (await screen.findAllByLabelText(/Rating model/))[0] as HTMLSelectElement;

describe("job page model picker", () => {
  it("cannot be used before preferences have loaded", async () => {
    h.getPreferences.mockReturnValue(new Promise(() => {}));
    mount();
    expect((await picker()).disabled).toBe(true);
  });

  it("saves only the model that was picked", async () => {
    h.getPreferences.mockResolvedValue({ ...DEFAULT_PREFS, about_me: "keep me" });
    h.updatePreferences.mockResolvedValue({});
    mount();
    await screen.findAllByRole("option", { name: "Nano" });
    const select = await picker();
    await waitFor(() => expect(select.disabled).toBe(false));
    fireEvent.change(select, { target: { value: "openai::nano" } });
    await waitFor(() =>
      expect(h.updatePreferences).toHaveBeenCalledWith({
        rating_provider: "openai",
        rating_model: "nano",
      }),
    );
  });
});

describe("job page with not enough information", () => {
  it("says why there is no score", async () => {
    localStorage.setItem("jr-advanced", "0"); // the fit panel is the plain view
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = { score: null, insufficient_info: true, verdict: "The post names no stack." };
    mount();
    expect((await screen.findAllByText("Not enough info to score"))[0]).toBeTruthy();
    expect(screen.queryByText(/not rated yet/i)).toBeNull();
    extra.job = {};
  });
});

describe("job page for a post in another language", () => {
  it.each([true, false])("says the CV will be in English only when it is so (%s)", async (on) => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = { score: 7, verdict: "Good fit.", not_english: on };
    mount();
    await screen.findAllByText("Good fit.");
    expect(screen.queryAllByText(/CVs and letters in English only/).length > 0).toBe(on);
    extra.job = {};
  });
});

describe("job page with a pack that needs reading", () => {
  it("shows the pack warnings", async () => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    const warning = "We could not fact-check this pack. Read it before you send it.";
    extra.job = { apply_pack_ready: true, apply_pack_ats: { warnings: [warning] } };
    mount();
    expect((await screen.findAllByText(warning))[0]).toBeTruthy();
    extra.job = {};
  });
});

describe("switching jobs while an answer is loading", () => {
  it("keeps the answer with the job it was asked about", async () => {
    let answer: (v: object) => void = () => {};
    chat.post.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/jobs/j1"]}>
          <Link to="/jobs/j2">other job</Link>
          <Routes>
            <Route path="/jobs/:jobId" element={<JobChatPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const box = await screen.findByPlaceholderText(/Ask a follow-up/);
    fireEvent.change(box, { target: { value: "what about the salary" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(chat.post).toHaveBeenCalledWith("j1", "what about the salary"));
    fireEvent.click(screen.getByText("other job"));
    answer({ messages: [{ role: "assistant", content: "Answer about j1" }] });
    await waitFor(
      () => expect(qc.getQueryData(["job-chat", "j1"])).toMatchObject({ messages: [{}] }),
      { timeout: 3000 },
    );
    expect(qc.getQueryData(["job-chat", "j2"])).toEqual({ messages: [] });
    expect(screen.queryByText("Answer about j1")).toBeNull();
  });
});

const refused = (status: number, detail: string) =>
  Object.assign(new Error(detail), { response: { status, data: { detail } } });
const ask = async (text: string) => {
  h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
  mount();
  const box = (await screen.findByPlaceholderText(/Ask a follow-up/)) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
  return box;
};

describe("a refused chat message", () => {
  it("shows the server's text, opens the credits window and keeps the question", async () => {
    const detail = "You have used all your AI credits today. They reset at midnight.";
    chat.post.mockRejectedValue(refused(429, detail));
    const box = await ask("what about the salary");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail), { timeout: 3000 });
    expect(await screen.findByText("You have used your AI credits for today")).toBeTruthy();
    expect(box.value).toBe("what about the salary");
    expect(screen.queryByText(/Couldn't finish that reply/)).toBeNull();
  });

  it("opens no window when waiting is the answer", async () => {
    const detail = "Too many requests. Please wait and try again.";
    chat.post.mockRejectedValue(refused(429, detail));
    await ask("what about the salary");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail), { timeout: 3000 });
    expect(screen.queryByText(/AI credits for today/)).toBeNull();
  });

  it("keeps the question after any other failure", async () => {
    chat.post.mockRejectedValue(new Error("offline"));
    const box = await ask("what about the salary");
    await screen.findByText(/Couldn't finish that reply/, {}, { timeout: 3000 });
    expect(box.value).toBe("what about the salary");
  });
});

describe("out of credits on Make my CV", () => {
  it("opens the credits window although the text has no 'limit'", async () => {
    localStorage.setItem("jr-advanced", "0");
    extra.job = { score: 8 };
    chat.pack.mockRejectedValue(
      refused(429, "Not enough credits for a tailored CV. You have 0 left."),
    );
    await ask("make my CV");
    const chips = await screen.findAllByRole("button", { name: "Make my CV and cover letter" });
    fireEvent.click(chips[chips.length - 1]);
    expect(await screen.findByText("You have used your AI credits for today")).toBeTruthy();
    extra.job = {};
  });
});

describe("what the chat box answers by itself", () => {
  it.each([
    "why did you rate this a 4?",
    "why did you not rate this?",
    "should I write a cover letter?",
    "Give me feedback on my CV please",
    "How do I apply my Python skills to this role?",
    "Where should I apply pressure in the interview?",
    "Can you rate this answer for me: I fixed the build",
  ])("sends %s to the server", async (text) => {
    chat.post.mockReset().mockResolvedValue({ messages: [] });
    await ask(text);
    await waitFor(() => expect(chat.post).toHaveBeenCalledWith("j1", text));
    expect(chat.rate).not.toHaveBeenCalled();
  });

  it("offers a button for an unrated job instead of spending a rating", async () => {
    localStorage.setItem("jr-advanced", "0");
    chat.post.mockReset();
    chat.rate.mockReset();
    await ask("rate this job");
    expect(await screen.findByRole("button", { name: "Rate this job" })).toBeTruthy();
    expect(chat.rate).not.toHaveBeenCalled();
    expect(chat.post).not.toHaveBeenCalled();
  });

  it.each([
    "Where do I apply for this job?",
    "how do I apply?",
    "apply link",
    "make my CV",
    "build a CV and cover letter please",
    "re-rate",
  ])("still answers %s itself", async (text) => {
    chat.post.mockReset();
    await ask(text);
    await screen.findByText(text);
    expect(chat.post).not.toHaveBeenCalled();
  });
});

describe("a saved reply that failed the fact check", () => {
  it("warns in plain words", async () => {
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    chat.post.mockResolvedValue({
      messages: [
        {
          role: "assistant",
          content: "You have 5 years of Go.",
          grounding: "warning",
          unsupported_claims: ["5 years of Go"],
        },
      ],
    });
    await ask("do I have Go?");
    const note = await screen.findByRole("note", {}, { timeout: 3000 });
    expect(note.textContent).toContain("not found in your CV or the job description");
  });
});

describe("text typed but not sent", () => {
  it("is still there when the page is opened again", async () => {
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    const first = mount();
    fireEvent.change(await screen.findByPlaceholderText(/Ask a follow-up/), {
      target: { value: "a long question" },
    });
    first.unmount();
    mount();
    const box = await screen.findByPlaceholderText(/Ask a follow-up/);
    expect((box as HTMLTextAreaElement).value).toBe("a long question");
  });

  it("is kept while the question is on its way, and dropped once answered", async () => {
    let answer: (v: object) => void = () => {};
    chat.post.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await ask("what about the salary");
    await waitFor(() => expect(chat.post).toHaveBeenCalled());
    expect(JSON.stringify(sessionStorage)).toContain("what about the salary");
    answer({ messages: [] });
    await waitFor(
      () => expect(JSON.stringify(sessionStorage)).not.toContain("what about the salary"),
      { timeout: 3000 },
    );
  });
});

describe("making a CV while the job link is checked", () => {
  it("says so at once and takes one click only", async () => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = { score: 8 };
    chat.listing.mockClear();
    let answer!: (v: { status?: string }) => void;
    chat.listing.mockReturnValueOnce(new Promise((r) => (answer = r)));
    chat.pack.mockReturnValue(new Promise(() => {}));
    mount();
    await screen.findAllByText("8/10");
    const button = (
      await screen.findAllByRole("button", { name: /Make my CV and cover letter/ })
    )[0] as HTMLButtonElement;
    fireEvent.click(button);
    fireEvent.click(button);
    expect(button.textContent).toContain("Checking the job is still open");
    expect(button.disabled).toBe(true);
    expect(chat.listing).toHaveBeenCalledTimes(1);
    answer({});
    await waitFor(() => expect(button.textContent).toContain("Writing your CV"));
    extra.job = {};
  });
});

describe("job page limits and loading", () => {
  it("shows a long message whole and will not send it", async () => {
    h.getPreferences.mockResolvedValue({ ...DEFAULT_PREFS });
    chat.post.mockClear();
    mount();
    const box = (await screen.findByPlaceholderText(/Ask a follow-up/)) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "x".repeat(4001) } });
    expect(box.value.length).toBe(4001);
    expect(screen.getByText(/4001\/4000/)).toBeTruthy();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(box.value.length).toBe(4001);
    expect(chat.post).not.toHaveBeenCalled();
  });

  it("does not warn that everything is used up while usage is unknown", async () => {
    h.getPreferences.mockResolvedValue({ ...DEFAULT_PREFS });
    chat.status.mockReturnValueOnce(new Promise(() => {}));
    mount();
    await screen.findByPlaceholderText(/Ask a follow-up/);
    expect(screen.queryByText(/0 searches left/)).toBeNull();
  });
});

describe("the end of a CV build", () => {
  it("is one message, with the credits in it", async () => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = { score: 8 };
    chat.pack.mockReset().mockResolvedValue({ ats: null, credits_used: 5 });
    vi.mocked(toast).mockClear();
    vi.mocked(toast.success).mockClear();
    mount();
    await screen.findAllByText("8/10");
    fireEvent.click(
      (await screen.findAllByRole("button", { name: /Make my CV and cover letter/ }))[0],
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(toast.success).toHaveBeenCalledTimes(1);
    expect(vi.mocked(toast.success).mock.calls[0][0]).toMatch(/ready.*Used 5 credits/);
    expect(toast).not.toHaveBeenCalled();
    extra.job = {};
  });
});

describe("the score button in Tools", () => {
  it.each([
    [{ score: null }, "Score this job", "Score again"],
    [{ score: 8 }, "Score again", "Score this job"],
    [{ score: null, insufficient_info: true }, "Score again", "Score this job"],
  ])("for %j says %s", async (over, says, not) => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = over;
    mount();
    // An unscored job has the button in the fit panel too, with the same name.
    expect((await screen.findAllByRole("button", { name: says }))[0]).toBeTruthy();
    expect(screen.queryByRole("button", { name: not })).toBeNull();
    expect(screen.queryByText(/Use Score again/)).toBeNull();
    extra.job = {};
  });
});

describe("job details in the plain view", () => {
  const rated = {
    score: 7,
    verdict: "Strong Python match.",
    location: "Dublin",
    salary_text: "EUR 70,000 per year",
    matched_strengths: ["Four years of Python"],
    gaps: ["[Essential] No Kafka", "[Preferred] No Terraform"],
    full_text: "About the role\nYou run our services.\n\nWhat we need\n- Python\n- Kafka",
  };
  beforeEach(() => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = rated;
  });
  afterEach(() => {
    extra.job = {};
  });

  it("says each thing about the fit once, not again in the chat", async () => {
    mount();
    for (const text of ["Strong Python match.", "Four years of Python", "No Kafka"])
      expect(await screen.findAllByText(text)).toHaveLength(1);
    expect(screen.queryByText(/\[Essential\]|\[Preferred\]/)).toBeNull();
    expect(screen.getAllByText("Must have")).toHaveLength(1);
  });

  it("shows the salary beside the company and place", async () => {
    mount();
    const pay = await screen.findByText("EUR 70,000 per year");
    expect(pay.parentElement?.textContent).toContain("Dublin");
  });

  it("shows the job post with its headings and lists", async () => {
    mount();
    expect(await screen.findByRole("heading", { name: "What we need" })).toBeTruthy();
    expect(screen.getByText("Kafka").tagName).toBe("LI");
  });

  it("scores an unscored job from the fit panel", async () => {
    extra.job = { full_text: rated.full_text };
    chat.rate.mockReset().mockResolvedValue({});
    mount();
    const panel = (await screen.findByText(/Scoring compares this job/)).parentElement!;
    fireEvent.click(panel.querySelector("button")!);
    await waitFor(() => expect(chat.rate).toHaveBeenCalled());
  });
});

describe("a score made with an older CV", () => {
  it("says so and offers to score again", async () => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    chat.rate.mockReset().mockResolvedValue({ score: 8 });
    extra.job = { score: 7, verdict: "Good fit.", score_outdated: true };
    mount();
    expect((await screen.findAllByText(/Scored with your old CV/))[0]).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Score again" })[0]);
    await waitFor(() => expect(chat.rate).toHaveBeenCalledTimes(1));
    extra.job = {};
  });
});

describe("asking chat for the CV as a file", () => {
  it.each([
    [false, "Make my CV and cover letter", "Download CV"],
    [true, "Download CV", "Make my CV and cover letter"],
  ])("offers the right button (pack ready: %s)", async (ready, shown, hidden) => {
    localStorage.setItem("jr-advanced", "0");
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = { score: 8, verdict: "Good fit.", apply_pack_ready: ready };
    const reply = { role: "assistant", content: "Use the button below." };
    chat.post.mockReset().mockResolvedValue({
      reply: reply.content,
      action: "confirm_pack",
      messages: [{ role: "user", content: "give me my CV as a PDF" }, reply],
    });
    mount();
    const box = await screen.findByPlaceholderText(/Ask a follow-up/);
    fireEvent.change(box, { target: { value: "give me my CV as a PDF" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await screen.findByText("Use the button below.");
    const chips = () => document.querySelector(".job-chat-inline-chips")?.textContent ?? "";
    await waitFor(() => expect(chips()).toContain(shown));
    expect(chips()).not.toContain(hidden);
    extra.job = {};
  });
});

it("shows which lines were left out of the CV after a download", async () => {
  localStorage.setItem("jr-advanced", "0");
  h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
  extra.job = { score: 8, verdict: "Good fit.", apply_pack_ready: true };
  chat.downloadCv.mockResolvedValue({
    overflow: false,
    warnings: [],
    leftOut: ["Ran the on-call rota", "Wrote the runbook"],
  });
  mount();
  fireEvent.click((await screen.findAllByRole("button", { name: "Download CV" }))[0]);
  expect(await screen.findByText(/Ran the on-call rota/)).toBeTruthy();
  expect(screen.getByText(/Wrote the runbook/)).toBeTruthy();
  expect(screen.getByText(/2 lines were left out to fit one page/)).toBeTruthy();
  extra.job = {};
});

describe("job page: work rights and thin posts", () => {
  const show = (job: object, advanced = "0") => {
    localStorage.setItem("jr-advanced", advanced);
    h.getPreferences.mockResolvedValue(DEFAULT_PREFS);
    extra.job = job;
    mount();
  };
  afterEach(() => {
    extra.job = {};
  });

  it.each(["0", "1"])("shows the work-rights note (advanced: %s)", async (advanced) => {
    show({ score: 8, verdict: "Good", work_rights_note: "Check you can work there." }, advanced);
    expect((await screen.findAllByText(/Check you can work there\./))[0]).toBeTruthy();
  });

  it("lets the user paste the full text over a thin post", async () => {
    show({ score: null, needs_full_text: true, full_text: "Short." });
    expect(await screen.findByText("Paste the full description")).toBeTruthy();
  });

  it("does not offer it for a full post", async () => {
    show({ score: 8, verdict: "Good", needs_full_text: false, full_text: "Long." });
    await screen.findByText("The job post");
    expect(screen.queryByText("Paste the full description")).toBeNull();
  });
});
