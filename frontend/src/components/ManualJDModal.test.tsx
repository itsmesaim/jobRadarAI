// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import toast from "react-hot-toast";
import { ManualJDModal } from "./ManualJDModal";

const h = vi.hoisted(() => ({ fetch: vi.fn(), parse: vi.fn(), add: vi.fn() }));
vi.mock("../api/index", () => ({
  scrapeApi: { fetchJobFromUrl: h.fetch },
  jobsApi: { parseText: h.parse, addManual: h.add },
}));
vi.mock("react-hot-toast", () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

const nothing = { title: "", company: "", location: "", salary_text: "", visa: "" };
beforeEach(() => {
  vi.clearAllMocks();
  h.parse.mockResolvedValue(nothing);
  h.add.mockResolvedValue({
    message: "ok",
    id: "1",
    score: 8,
    verdict: "Good",
    matched_strengths: [],
    gaps: [],
  });
});
afterEach(cleanup);

function open() {
  const onClose = vi.fn();
  render(<ManualJDModal onClose={onClose} onAdded={() => {}} />);
  return onClose;
}

describe("Add a job dialog", () => {
  it("closes on Escape", () => {
    const onClose = open();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes on a click outside the card", () => {
    const onClose = open();
    fireEvent.click(screen.getByRole("dialog"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("stays open on a click inside the card", () => {
    const onClose = open();
    fireEvent.click(screen.getByText("Add a job"));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("other keys do nothing, and the listener is removed on unmount", () => {
    const onClose = vi.fn();
    const { unmount } = render(<ManualJDModal onClose={onClose} onAdded={() => {}} />);
    fireEvent.keyDown(window, { key: "a" });
    unmount();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("a long page from a link", () => {
  it("says that the end was cut", async () => {
    h.fetch.mockResolvedValue({ title: "Dev", text: "x".repeat(20000), truncated: true });
    open();
    fireEvent.click(screen.getByRole("tab", { name: /link/i }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "https://a.example/j" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(expect.stringContaining("20,000"), expect.anything()),
    );
  });
});

const A = "Alpha builds boats. ".repeat(20);
const B = "Beta builds trains. ".repeat(20);
const field = (name: RegExp) => screen.getByLabelText(name) as HTMLInputElement;
const type = (name: RegExp, value: string) => fireEvent.change(field(name), { target: { value } });
/** The whole text box now holds `text`, as after select all and paste. */
const paste = (text: string) => {
  const box = field(/whole job page/i);
  fireEvent.paste(box, { clipboardData: { getData: () => text } });
  fireEvent.change(box, { target: { value: text } });
};
const reads = (by: Record<string, object>) =>
  h.parse.mockImplementation(async (text: string) => ({
    ...nothing,
    ...Object.entries(by).find(([start]) => text.startsWith(start))?.[1],
  }));
const fetchLink = (url = "https://a.example/j") => {
  fireEvent.click(screen.getByRole("tab", { name: /link/i }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: url } });
  fireEvent.click(screen.getByRole("button", { name: "Fetch" }));
};
const score = () => fireEvent.click(screen.getByRole("button", { name: "Score this job" }));

describe("reading text again", () => {
  const alpha = {
    title: "Alpha Engineer",
    company: "Alpha Co",
    location: "Cork",
    salary_text: "€1",
  };
  const filled = () => [/^Role/, /^Company/, /^Location/].map((name) => field(name).value);

  const other = { title: "Beta Engineer", company: "Beta Co" };
  const both = ["Alpha Engineer", "My own name", "Cork"];

  it.each([
    ["finds other values", () => reads({ Beta: other }), ["Beta Engineer", "My own name", ""]],
    ["finds nothing", () => h.parse.mockResolvedValue(nothing), ["", "My own name", ""]],
    ["fails", () => h.parse.mockRejectedValue(new Error("down")), ["", "My own name", ""]],
  ])(
    "a new job over the whole text keeps only what was typed when it %s",
    async (_, then, want) => {
      reads({ Alpha: alpha });
      open();
      paste(A);
      await waitFor(() => expect(field(/^Role/).value).toBe("Alpha Engineer"));
      type(/^Company/, "My own name");
      then();
      paste(B);
      await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(2));
      await act(async () => {});
      expect(filled()).toEqual(want);
      score(); // the first job's pay must not be saved either
      if (want[0]) {
        await waitFor(() => expect(h.add).toHaveBeenCalled());
        expect(h.add.mock.calls[0][0].salary_text).toBe("");
      }
    },
  );

  it.each([
    ["finds other values", () => reads({ Alpha: other })],
    ["finds nothing", () => h.parse.mockResolvedValue(nothing)],
    ["fails", () => h.parse.mockRejectedValue(new Error("down"))],
  ])("editing the text never empties or changes a field when it %s", async (_, then) => {
    reads({ Alpha: alpha });
    open();
    paste(A);
    await waitFor(() => expect(field(/^Role/).value).toBe("Alpha Engineer"));
    type(/^Company/, "My own name");
    then();
    type(/whole job page/i, `${A} edited`);
    fireEvent.blur(field(/whole job page/i));
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(filled()).toEqual(both);
    type(/whole job page/i, "");
    fireEvent.blur(field(/whole job page/i));
    expect(filled()).toEqual(both);
  });

  it("the same text pasted again changes nothing", async () => {
    reads({ Alpha: alpha });
    open();
    paste(A);
    await waitFor(() => expect(field(/^Role/).value).toBe("Alpha Engineer"));
    paste(A);
    await act(() => new Promise((r) => setTimeout(r, 5)));
    expect(filled()).toEqual(["Alpha Engineer", "Alpha Co", "Cork"]);
  });

  it("a job too long for the box still counts as a new job", async () => {
    reads({ Alpha: alpha });
    open();
    paste(A);
    await waitFor(() => expect(field(/^Role/).value).toBe("Alpha Engineer"));
    const box = field(/whole job page/i);
    const long = "Beta builds trains. ".repeat(2100);
    fireEvent.paste(box, { clipboardData: { getData: () => long } });
    fireEvent.change(box, { target: { value: long.slice(0, 40000) } });
    await waitFor(() => expect(filled()).toEqual(["", "", ""]));
  });

  it("a second link keeps only what was typed", async () => {
    h.fetch.mockResolvedValueOnce({ title: "Barista", company: "Cafe", location: "Cork", text: A });
    h.fetch.mockResolvedValueOnce({ title: "Porter", company: "", location: "", text: B });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Role/).value).toBe("Barista"));
    type(/^Location/, "Sligo");
    fetchLink("https://a.example/2");
    await waitFor(() => expect(screen.queryByLabelText(/^Role/)).not.toBeNull());
    await waitFor(() => expect(filled()).toEqual(["Porter", "", "Sligo"]));
  });

  it("keeps what a linked page said when its text is edited", async () => {
    h.fetch.mockResolvedValue({ title: "Barista", company: "Cafe Uno", location: "Cork", text: A });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Role/).value).toBe("Barista"));
    reads({ Alpha: alpha });
    type(/whole job page/i, `${A} edited`);
    fireEvent.blur(field(/whole job page/i));
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(filled()).toEqual(["Barista", "Cafe Uno", "Cork"]);
  });

  it.each([
    ["follows the newest text", "", "Galway", "Galway"],
    ["is not kept for a new job that names none", "", "", ""],
    ["stays when the user typed it", "Sligo", "Galway", "Sligo"],
    ["stays when the user typed the same place again", "Cork", "Galway", "Cork"],
  ])("the location %s", async (_, typed, found, wanted) => {
    reads({ Alpha: alpha, Beta: { title: "Beta Engineer", company: "Beta Co", location: found } });
    open();
    paste(A);
    await waitFor(() => expect(field(/^Location/).value).toBe("Cork"));
    if (typed) {
      type(/^Location/, "");
      type(/^Location/, typed);
    }
    paste(B);
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(filled()).toEqual(["Beta Engineer", "Beta Co", wanted]);
  });

  it("the location in a page's job data wins over the same page's text", async () => {
    h.fetch.mockResolvedValue({ title: "Barista", company: "", location: "Cork", text: A });
    reads({ Alpha: { company: "Cafe Uno", location: "Galway" } });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Company/).value).toBe("Cafe Uno"));
    expect(field(/^Location/).value).toBe("Cork");
  });

  it("a typed location does not hold for the next job", async () => {
    reads({ Alpha: alpha, Beta: { location: "Galway" } });
    open();
    paste(A);
    await waitFor(() => expect(field(/^Role/).value).toBe("Alpha Engineer"));
    type(/^Location/, "Sligo");
    score();
    fireEvent.click(await screen.findByRole("button", { name: /another/i }));
    paste(A);
    await waitFor(() => expect(field(/^Location/).value).toBe("Cork"));
    paste(B);
    await waitFor(() => expect(field(/^Location/).value).toBe("Galway"));
  });

  it("a slow answer about the first text does not fill in the second", async () => {
    let first!: (v: object) => void;
    h.parse.mockImplementation((text: string) =>
      text.startsWith("Alpha")
        ? new Promise((r) => (first = r))
        : Promise.resolve({ ...nothing, title: "Beta Engineer" }),
    );
    open();
    paste(A);
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(1));
    paste(B);
    await waitFor(() => expect(field(/^Role/).value).toBe("Beta Engineer"));
    await act(async () => first({ ...nothing, ...alpha }));
    expect(filled()).toEqual(["Beta Engineer", "", ""]);
  });

  it("scoring waits for the job that was just pasted", async () => {
    let done!: (v: object) => void;
    open();
    h.parse.mockReturnValue(new Promise((r) => (done = r)));
    paste(B);
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(1));
    score();
    expect(h.add).not.toHaveBeenCalled();
    await act(async () => done({ ...nothing, title: "Beta Engineer", company: "Beta Co" }));
    await waitFor(() => expect(h.add).toHaveBeenCalled());
    expect(h.add.mock.calls[0][0]).toMatchObject({ title: "Beta Engineer", company: "Beta Co" });
  });
});

describe("a post pasted beside the user's own lines", () => {
  const box = () => field(/whole job page/i);
  /** The browser's own paste: `text` goes in below what is there. */
  const pasteUnder = async (text: string) => {
    fireEvent.paste(box(), { clipboardData: { getData: () => text } });
    fireEvent.change(box(), { target: { value: `${box().value}\n${text}` } });
    await act(() => new Promise((r) => setTimeout(r, 5)));
  };
  const leave = async () => {
    fireEvent.blur(box());
    await act(async () => {});
  };
  /** Labelled lines anywhere in the text, as the server's rules find them. */
  const rules = (title = "") =>
    h.parse.mockImplementation(async (text: string) => {
      const line = (re: RegExp) => text.match(re)?.[1] ?? "";
      return {
        ...nothing,
        title: line(/^Job title: (.+)$/m) || line(/^(\w+) at /m) || title,
        company: line(/^(?:Company|Employer): (.+)$/m) || line(/^\w+ at (.+)$/m),
        location: line(/^Location: (.+)$/m),
        salary_text: line(/^Pays (.+)$/m),
      };
    });
  const saved = async () => {
    score();
    await waitFor(() => expect(h.add).toHaveBeenCalled());
    return h.add.mock.calls[0][0];
  };
  const POST = A.trim();
  const LINES = "Company: Acme\nLocation: Sligo\nPays €70,000";
  const want = { title: "Nurse", company: "Acme", location: "Sligo", salary_text: "€70,000" };

  it("reads only the pasted text on paste, and the whole box when it is left", async () => {
    rules("Nurse");
    open();
    type(/whole job page/i, LINES);
    await pasteUnder(POST);
    expect(h.parse.mock.calls).toEqual([[POST]]);
    await leave();
    expect(h.parse.mock.calls[1]).toEqual([`${LINES}\n${POST}`]);
    expect(await saved()).toMatchObject(want);
  });

  it.each([
    ["above", `${LINES}\n${POST}`],
    ["below", `${POST}\n${LINES}`],
  ])("reads lines added %s a pasted post", async (_, text) => {
    rules("Nurse");
    open();
    paste(POST);
    await waitFor(() => expect(field(/^Role/).value).toBe("Nurse"));
    type(/whole job page/i, text);
    await leave();
    expect(await saved()).toMatchObject(want);
  });

  it.each(["Employer: Mater", "Matron at Mater"])("reads %s above a pasted post", async (line) => {
    rules();
    open();
    paste(POST);
    await leave();
    type(/whole job page/i, `${line}\n${POST}`);
    await leave();
    expect(field(/^Company/).value).toBe("Mater");
  });

  it.each(["https://mater.example/apply", "Pays €50,000"])(
    "reads a typed post when %s is pasted at its end",
    async (end) => {
      rules();
      open();
      type(/whole job page/i, `Nurse at Mater\n${POST}`);
      await pasteUnder(end);
      await leave();
      expect([field(/^Role/).value, field(/^Company/).value]).toEqual(["Nurse", "Mater"]);
      expect((await saved()).salary_text).toBe(end.startsWith("Pays") ? "€50,000" : "");
    },
  );

  it("never changes a typed field", async () => {
    rules("Nurse");
    open();
    type(/^Company/, "My Own Ltd");
    type(/^Location/, "Cork");
    type(/whole job page/i, LINES);
    await pasteUnder(POST);
    await leave();
    expect(await saved()).toMatchObject({ company: "My Own Ltd", location: "Cork" });
  });

  it("reads a post pasted in two short parts", async () => {
    open();
    await pasteUnder(`Nurse at Mater. ${"a".repeat(120)}`);
    await pasteUnder("b".repeat(120));
    await leave();
    expect(h.parse).toHaveBeenCalledTimes(1);
    expect(h.parse.mock.calls[0][0]).toMatch(/^Nurse at Mater/);
  });
});

describe("text pasted over a fetched link", () => {
  const LINK = "https://a.example/j";
  const NURSE = `Staff Nurse\nRole: varied and busy\n${B.trim()}`;
  const fromText = { title: "varied and busy", company: "Beta Co", location: "Galway" };
  const all = () =>
    [/^Role/, /^Company/, /^Location/, /^Link to the job/].map((name) => field(name).value);
  const wait = () => act(() => new Promise((r) => setTimeout(r, 5)));
  const fetched = async (said: object, url = LINK) => {
    h.fetch.mockResolvedValueOnce({ title: "", company: "", location: "", text: A, ...said });
    fetchLink(url);
    await waitFor(() => expect(screen.queryByLabelText(/^Role/)).not.toBeNull());
    await wait();
  };
  const nurse = { title: "Staff Nurse", company: "Mater", location: "Cork" };

  it("keeps title, company, place and link", async () => {
    reads({ "Staff Nurse": fromText });
    open();
    await fetched(nurse);
    for (const text of [NURSE, `${NURSE} More.`]) {
      paste(text);
      await wait();
      expect(all()).toEqual(["Staff Nurse", "Mater", "Cork", LINK]);
    }
    expect(h.parse).toHaveBeenCalledTimes(2);
  });

  it("keeps what was guessed from the page's text, and its pay until the paste is read", async () => {
    reads({ Alpha: { company: "Alpha Co", location: "Cork", salary_text: "€1" } });
    open();
    await fetched({ title: "Staff Nurse" });
    h.parse.mockRejectedValue(new Error("down"));
    paste(NURSE);
    await wait();
    expect(all()).toEqual(["Staff Nurse", "Alpha Co", "Cork", LINK]);
    expect(screen.getByText("€1")).toBeTruthy();
  });

  it("fills in what the link left empty, and clears only that for the next paste", async () => {
    reads({ "Staff Nurse": fromText });
    open();
    await fetched({ title: "Staff Nurse" });
    paste(NURSE);
    await wait();
    expect(all()).toEqual(["Staff Nurse", "Beta Co", "Galway", LINK]);
    paste(B);
    await wait();
    expect(all()).toEqual(["Staff Nurse", "", "", LINK]);
  });

  it("an added line still replaces what the link said, and stays", async () => {
    open();
    await fetched(nurse);
    type(/whole job page/i, `${A}\nCompany: Bon Secours`);
    fireEvent.blur(field(/whole job page/i));
    await wait();
    paste(NURSE);
    await wait();
    expect(all()).toEqual(["Staff Nurse", "Bon Secours", "Cork", LINK]);
    type(/whole job page/i, `${NURSE}\nLocation: Sligo`);
    fireEvent.blur(field(/whole job page/i));
    await wait();
    expect(all()).toEqual(["Staff Nurse", "Bon Secours", "Sligo", LINK]);
  });

  it("a different link replaces them, the same link does not empty them", async () => {
    open();
    await fetched(nurse);
    paste(NURSE);
    await wait();
    await fetched({});
    expect(all()).toEqual(["Staff Nurse", "Mater", "Cork", LINK]);
    await fetched({ title: "Porter" }, "https://a.example/2");
    expect(all()).toEqual(["Porter", "", "", "https://a.example/2"]);
  });
});

describe("a line the user adds to the text", () => {
  const POST = `Porter\nCompany: car and phone\nLocation: near the station\n${A.trim()}`;
  const guessed = { title: "Porter", company: "car and phone", location: "near the station" };
  const LINES = "Company: Mater Hospital\nLocation: Galway";
  const names = () => [field(/^Company/).value, field(/^Location/).value];
  const leave = async () => {
    fireEvent.blur(field(/whole job page/i));
    await act(async () => {});
  };
  const start = async (how: string) => {
    h.parse.mockResolvedValue({ ...nothing, ...guessed });
    h.fetch.mockResolvedValue({ ...guessed, text: POST, guess_text: A, unread: [] });
    open();
    if (how === "link") fetchLink();
    else paste(POST);
    await waitFor(() => expect(screen.queryByLabelText(/^Company/)).not.toBeNull());
    await waitFor(() => expect(names()).toEqual(["car and phone", "near the station"]));
  };

  it.each([
    ["paste", "below"],
    ["paste", "above"],
    ["link", "below"],
    ["link", "above"],
  ])("replaces a guess (%s, %s)", async (how, where) => {
    await start(how);
    type(/whole job page/i, where === "below" ? `${POST}\n${LINES}` : `${LINES}\n${POST}`);
    await leave();
    expect(names()).toEqual(["Mater Hospital", "Galway"]);
    type(/whole job page/i, `${POST}\n${LINES.replace("Mater", "Bon Secours")}`);
    await leave();
    expect(names()).toEqual(["Bon Secours Hospital", "Galway"]);
  });

  it("never changes a field the user typed", async () => {
    await start("paste");
    type(/^Company/, "My Own Ltd");
    type(/^Location/, "Sligo");
    type(/whole job page/i, `${POST}\n${LINES}`);
    await leave();
    expect(names()).toEqual(["My Own Ltd", "Sligo"]);
  });

  it("does not count a line of the post, or an unfinished one", async () => {
    await start("paste");
    type(/^Company/, "");
    type(/whole job page/i, `${POST}\nCompany:\nGood pay`);
    h.parse.mockResolvedValue({ ...nothing, company: "Alpha Co" });
    await leave();
    await waitFor(() => expect(names()).toEqual(["Alpha Co", "near the station"]));
  });

  it("is not a line of a post that came in without a paste, until one is added", async () => {
    h.parse.mockResolvedValue({ ...nothing, company: "Alpha Co" });
    open();
    type(/whole job page/i, POST);
    await leave();
    await waitFor(() => expect(names()).toEqual(["Alpha Co", ""]));
    await leave();
    expect(names()).toEqual(["Alpha Co", ""]);
    type(/whole job page/i, `${POST}\n${LINES}`);
    await leave();
    expect(names()).toEqual(["Mater Hospital", "Galway"]);
  });

  it("is cleared with the rest when a new job is pasted over it", async () => {
    await start("paste");
    type(/whole job page/i, `${POST}\n${LINES}`);
    await leave();
    h.parse.mockResolvedValue(nothing);
    paste(B);
    await waitFor(() => expect(names()).toEqual(["", ""]));
  });

  it("may be pasted as one line, and is not taken from a longer paste", async () => {
    await start("paste");
    const add = (text: string) => {
      const box = field(/whole job page/i);
      fireEvent.paste(box, { clipboardData: { getData: () => text } });
      fireEvent.change(box, { target: { value: `${box.value}\n${text}` } });
    };
    add("Perks\nCompany: bonus each year");
    await act(() => new Promise((r) => setTimeout(r, 5)));
    expect(names()[0]).toBe("car and phone");
    add("Company: Mater Hospital");
    await waitFor(() => expect(names()[0]).toBe("Mater Hospital"));
  });
});

describe("scoring while the text is still being read", () => {
  const never = () => h.parse.mockReturnValue(new Promise(() => {}));
  afterEach(() => vi.useRealTimers());

  it("does not wait when title and company are filled", async () => {
    never();
    open();
    paste(A);
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(1));
    type(/^Role/, "Porter");
    type(/^Company/, "Trust");
    score();
    await act(async () => {});
    expect(h.add).toHaveBeenCalledTimes(1);
  });

  it("gives up waiting after a few seconds", async () => {
    vi.useFakeTimers();
    never();
    open();
    paste(A);
    await act(() => vi.advanceTimersByTimeAsync(10));
    score();
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(toast.error).toHaveBeenCalledWith("Add the job title, company and job description");
    type(/^Role/, "Porter");
    type(/^Company/, "Trust");
    score();
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(h.add).toHaveBeenCalledTimes(1);
  });
});

describe("a job from a link", () => {
  it("fills in company and location, and the location can be changed", async () => {
    h.fetch.mockResolvedValue({
      title: "Engineer",
      company: "Northwind",
      location: "Dublin",
      text: A,
    });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Company/).value).toBe("Northwind"));
    expect(field(/^Location/).value).toBe("Dublin");
    type(/^Location/, "Cork");
    score();
    await waitFor(() => expect(h.add).toHaveBeenCalled());
    expect(h.add.mock.calls[0][0]).toMatchObject({
      title: "Engineer",
      company: "Northwind",
      location: "Cork",
      url: "https://a.example/j",
    });
  });

  // What only the page's job data says is shown, but the guessing does not get it.
  const PAGE = `Staff Nurse\nEmployer-paid health insurance\nAbout Us\n${A.trim()}`;
  const FLAT = PAGE.replace("Staff Nurse\n", "").replace(/\n/g, " ");
  const READ = { text: PAGE, guess_text: FLAT, unread: ["Staff Nurse"] };

  it("reads the text as one line, shows and saves it with its lines", async () => {
    h.fetch.mockResolvedValue({ title: "", page_title: "Northwind | Jobs", ...READ });
    h.parse.mockResolvedValue({ ...nothing, title: "Nurse", company: "Northwind" });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Company/).value).toBe("Northwind"));
    expect(h.parse.mock.calls).toEqual([[FLAT]]);
    expect(field(/whole job page/i).value).toBe(PAGE);
    score();
    await waitFor(() => expect(h.add).toHaveBeenCalled());
    expect(h.add.mock.calls[0][0]).toMatchObject({ jd_text: PAGE, guess_text: FLAT });
  });

  it.each([
    ["edited", PAGE.replace("Us", "Us all"), FLAT.replace("Us", "Us all")],
    ["added to", `${PAGE}\nCompany: Mater`, `${FLAT}\nCompany: Mater`],
  ])("is read as one line also when %s", async (_, now, wanted) => {
    h.fetch.mockResolvedValue({ title: "Nurse", company: "", ...READ });
    open();
    fetchLink();
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(1));
    type(/whole job page/i, now);
    fireEvent.blur(field(/whole job page/i));
    await waitFor(() => expect(h.parse).toHaveBeenCalledTimes(2));
    expect(h.parse.mock.calls[1][0]).toBe(wanted);
  });

  it("a post pasted over a page is read and saved as a paste", async () => {
    h.fetch.mockResolvedValue({ title: "Nurse", company: "Mater", ...READ });
    open();
    fetchLink();
    await waitFor(() => expect(field(/^Company/).value).toBe("Mater"));
    type(/^Role/, "My Role");
    type(/^Company/, "My Own Ltd");
    paste(PAGE.replace("Staff", "Senior"));
    await waitFor(() => expect(h.parse).toHaveBeenCalledWith(PAGE.replace("Staff", "Senior")));
    score();
    await waitFor(() => expect(h.add).toHaveBeenCalled());
    expect(h.add.mock.calls[0][0].guess_text).toBe("");
  });

  it("says why a page could not be used", async () => {
    h.fetch.mockRejectedValue({ response: { data: { detail: "That page asks you to sign in." } } });
    open();
    fetchLink();
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("That page asks you to sign in."));
  });
});

describe("closing by accident", () => {
  it.each([
    ["the posting", () => type(/whole job page/i, "pasted")],
    ["a role", () => type(/^Role/, "Porter")],
    [
      "a link",
      () => {
        fireEvent.click(screen.getByRole("tab", { name: /link/i }));
        type(/link to the job/i, "https://a.example");
      },
    ],
  ])("keeps %s on a click outside and on Escape", (_, fill) => {
    const onClose = open();
    fill();
    fireEvent.click(screen.getByRole("dialog"));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes on a click outside once the job is scored", async () => {
    const onClose = open();
    type(/whole job page/i, "pasted");
    type(/^Role/, "Porter");
    type(/^Company/, "Trust");
    score();
    await screen.findByText("Your score");
    fireEvent.click(screen.getByRole("dialog"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

it("the score of an added job shows its work-rights note", async () => {
  h.add.mockResolvedValue({
    message: "ok",
    id: "1",
    score: 8,
    verdict: "Good",
    matched_strengths: [],
    gaps: [],
    work_rights_note: "Check you can work there.",
  });
  open();
  type(/whole job page/i, "pasted");
  type(/^Role/, "Porter");
  type(/^Company/, "Trust");
  score();
  expect(await screen.findByText("Check you can work there.")).toBeTruthy();
});
