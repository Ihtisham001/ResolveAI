import { describe, expect, it, vi } from "vitest";

import { ApiError, type ApiFetch } from "@/lib/api/client";

import { isTicketId, multipartBody, portalApi, ticketListPath } from "./api";
import { checkFiles, formatBytes, MAX_FILE_BYTES } from "./files";
import { describeError, statusFilter, STATUS_LABELS, statusTone, timeline } from "./format";
import { feedbackSchema, fieldErrors, newTicketSchema, reopenSchema, replySchema } from "./forms";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";

function problem(status: number, extra: Partial<ConstructorParameters<typeof ApiError>[0]> = {}) {
  return new ApiError({
    kind: "problem",
    status,
    code: null,
    title: "x",
    detail: null,
    requestId: "req-1",
    retryAfterSeconds: null,
    fieldErrors: [],
    ...extra,
  });
}

describe("ticketListPath", () => {
  it("sends limit, sort, every status, and the cursor", () => {
    const path = ticketListPath(
      { statuses: ["open", "pending"], q: "", sort: "-updated_at" },
      "abc",
    );
    const url = new URL(path, "https://x.test");
    expect(url.pathname).toBe("/portal/tickets");
    expect(url.searchParams.getAll("status")).toEqual(["open", "pending"]);
    expect(url.searchParams.get("sort")).toBe("-updated_at");
    expect(url.searchParams.get("cursor")).toBe("abc");
    expect(url.searchParams.get("limit")).toBe("20");
  });

  it("sends search text of 2+ characters only, trimmed and capped at 200", () => {
    const one = ticketListPath({ statuses: [], q: " a ", sort: "-created_at" }, null);
    expect(new URL(one, "https://x.test").searchParams.has("q")).toBe(false);
    const long = ticketListPath(
      { statuses: [], q: ` ${"z".repeat(300)} `, sort: "-created_at" },
      null,
    );
    expect(new URL(long, "https://x.test").searchParams.get("q")).toBe("z".repeat(200));
    const encoded = ticketListPath({ statuses: [], q: "a/b ../c", sort: "-created_at" }, null);
    expect(new URL(encoded, "https://x.test").searchParams.get("q")).toBe("a/b ../c");
  });
});

describe("ticket ids", () => {
  it.each([ID, ID.toUpperCase()])("accepts a UUID %s", (id) => expect(isTicketId(id)).toBe(true));
  it.each(["", "new", "../x", `${ID}/..`, "RA-000001", `${ID}?x`, null, 1])(
    "rejects %j before any request",
    async (id) => {
      expect(isTicketId(id)).toBe(false);
      const api = vi.fn() as unknown as ApiFetch;
      expect(() => portalApi.getTicket(api, id as string)).toThrow(TypeError);
      expect(() => portalApi.downloadAttachment(api, id as string)).toThrow(TypeError);
      expect(api).not.toHaveBeenCalled();
    },
  );
});

describe("portalApi", () => {
  it("follows the message cursor to the end, oldest first", async () => {
    const api = vi.fn(async (path: string) => {
      const cursor = new URL(path, "https://x.test").searchParams.get("cursor");
      return cursor === null
        ? { items: [{ id: "m1" }], next_cursor: "m1" }
        : { items: [{ id: "m2" }], next_cursor: null };
    });
    const messages = await portalApi.listMessages(api as unknown as ApiFetch, ID);
    expect(messages.map((m) => m.id)).toEqual(["m1", "m2"]);
    expect(api.mock.calls[0][0]).toBe(`/portal/tickets/${ID}/messages?limit=100`);
  });

  it("builds every mutation request", async () => {
    const api = vi.fn(async () => ({}));
    const fetchFn = api as unknown as ApiFetch;
    await portalApi.reopen(fetchFn, ID, "again");
    await portalApi.close(fetchFn, ID);
    await portalApi.rate(fetchFn, ID, { rating: 5 });
    await portalApi.downloadAttachment(fetchFn, ID);
    expect(api.mock.calls).toEqual([
      [`/portal/tickets/${ID}/reopen`, { method: "POST", body: { message: "again" } }],
      [`/portal/tickets/${ID}/close`, { method: "POST" }],
      [`/portal/tickets/${ID}/feedback`, { method: "POST", body: { rating: 5 } }],
      [`/portal/attachments/${ID}/download`, { responseType: "blob" }],
    ]);
  });

  it("puts text fields and files into one multipart body", () => {
    const files = [new File(["a"], "a.txt"), new File(["b"], "b.png")];
    const form = multipartBody({ body: "hello" }, files);
    expect(form.get("body")).toBe("hello");
    expect((form.getAll("files") as File[]).map((f) => f.name)).toEqual(["a.txt", "b.png"]);
  });
});

describe("checkFiles", () => {
  const file = (name: string, size = 10) => ({ name, size });

  it("accepts up to five supported files", () => {
    expect(
      checkFiles([file("a.png"), file("b.JPG"), file("c.jpeg"), file("d.pdf"), file("e.txt")]),
    ).toEqual([]);
  });

  it.each([
    [[file("a.exe")], /only PNG, JPEG, PDF and TXT/],
    [[file(".png")], /only PNG/],
    [[file("a.png", 0)], /empty/],
    [[file("a.png", MAX_FILE_BYTES + 1)], /larger than 5 MB/],
    [[1, 2, 3, 4, 5, 6].map((n) => file(`${n}.txt`)), /at most 5 files/],
    [[file("a.pdf", 5_000_000), file("b.pdf", 5_000_000)], /together are larger than 9 MB/],
  ])("reports problems %#", (files, message) => {
    expect(checkFiles(files).join(" ")).toMatch(message);
  });

  it("formats sizes", () => {
    expect([formatBytes(10), formatBytes(2048), formatBytes(5 * 1024 * 1024)]).toEqual([
      "10 B",
      "2 KB",
      "5.0 MB",
    ]);
  });
});

describe("format", () => {
  it("shows Pending as Waiting on you (D-3.1) and gives it the attention tone", () => {
    expect(STATUS_LABELS.pending).toBe("Waiting on you");
    expect(statusTone("pending")).toBe("attention");
    expect(statusTone("closed")).toBe("done");
    expect(statusTone("open")).toBe("active");
  });

  it("maps tabs and the status pick to the statuses to request", () => {
    expect(statusFilter("active", "")).toEqual(["open", "in_progress", "pending"]);
    expect(statusFilter("resolved", "")).toEqual(["resolved", "closed"]);
    expect(statusFilter("all", "")).toEqual([]);
    expect(statusFilter("active", "pending")).toEqual(["pending"]);
    expect(statusFilter("active", "closed")).toEqual(["open", "in_progress", "pending"]);
  });

  it("builds the timeline from the ticket's dates only", () => {
    const created = "2026-12-01T10:00:00Z";
    expect(timeline({ created_at: created, resolved_at: null, closed_at: null })).toEqual([
      { key: "created", label: "Submitted", at: created },
    ]);
    expect(
      timeline({
        created_at: created,
        resolved_at: "2026-12-02T10:00:00Z",
        closed_at: "2026-12-03T10:00:00Z",
      }).map((step) => step.key),
    ).toEqual(["created", "resolved", "closed"]);
  });

  it("describes errors with the request ID and server field messages", () => {
    const invalid = describeError(
      problem(422, { fieldErrors: [{ loc: ["body", "files", 0], msg: "Too big", type: "x" }] }),
    );
    expect(invalid).toEqual({
      message: "Please correct the highlighted fields.",
      requestId: "req-1",
      fields: { files: "Too big" },
    });
    expect(describeError(problem(413, { detail: "The file is larger than 5 MB." })).message).toBe(
      "The file is larger than 5 MB.",
    );
    expect(
      describeError(problem(409, { detail: "This ticket has already been rated." })).message,
    ).toBe("This ticket has already been rated.");
    expect(describeError(problem(404)).message).toBe("This ticket was not found.");
    expect(describeError(problem(429, { retryAfterSeconds: 7 })).message).toMatch(/7 s/);
    expect(describeError(new Error("boom")).requestId).toBeNull();
  });
});

describe("form rules", () => {
  it("mirrors the API's limits", () => {
    expect(
      fieldErrors(newTicketSchema, { subject: "Hi", description: "short", category_id: "" }),
    ).toEqual({
      subject: "Enter a subject of at least 5 characters.",
      description: "Describe the problem in at least 20 characters.",
    });
    expect(
      fieldErrors(newTicketSchema, {
        subject: "Broken charger",
        description: "It stopped working after two days.",
        category_id: "",
      }),
    ).toBeNull();
    expect(fieldErrors(replySchema, { body: "   " })).toEqual({ body: "Write a message." });
    expect(fieldErrors(reopenSchema, { message: "" })).not.toBeNull();
    expect(fieldErrors(feedbackSchema, { rating: 0, comment: "" })).toEqual({
      rating: "Choose a rating.",
    });
    expect(fieldErrors(feedbackSchema, { rating: 5, comment: "x".repeat(2001) })).toHaveProperty(
      "comment",
    );
    expect(fieldErrors(feedbackSchema, { rating: 3, comment: "" })).toBeNull();
  });
});
