import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const me = vi.hoisted(() => ({
  permissions: ["tickets.read.all", "kb.read", "kb.manage"] as string[],
}));
const push = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  usePathname: () => "/app/kb",
  useRouter: () => ({ push, replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: me.permissions,
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type { KbArticle } from "@/lib/api/types";
import { articleChanges, titleProblem } from "@/lib/kb/api";

import { KnowledgePanel } from "@/components/workspace/knowledge-panel";
import type { KbSearchHit, StaffTicket } from "@/lib/api/types";

import { ArticlePage } from "./article-page";
import { KbListPage } from "./kb-list";
import { Markdown } from "./markdown";
import { NewArticlePage } from "./new-article";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const NOW = "2026-12-07T10:00:00Z";
const ADMIN = ["tickets.read.all", "kb.read", "kb.manage"];

function article(overrides: Partial<KbArticle> = {}): KbArticle {
  return {
    id: ID,
    title: "Refund policy",
    status: "draft",
    category: null,
    index_status: "not_indexed",
    version: 3,
    published_at: null,
    updated_at: NOW,
    updated_by: { id: "u-me", full_name: "Ada Admin" },
    body_markdown: "## Refunds\n\nWithin **30 days**.",
    author: { id: "u-me", full_name: "Ada Admin" },
    archived_at: null,
    created_at: NOW,
    ...overrides,
  };
}

function fakeApi(routes: Record<string, (options: ApiRequestOptions) => unknown>) {
  const calls: { key: string; options: ApiRequestOptions }[] = [];
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    calls.push({ key, options });
    const handler = routes[key] ?? routes[`${options.method ?? "GET"} ${path.split("?")[0]}`];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function renderWith(api: ApiFetch, ui: React.ReactNode) {
  return render(<DataProvider api={api}>{ui}</DataProvider>);
}

const conflict = () =>
  new ApiError({
    kind: "problem",
    status: 409,
    code: "conflict",
    title: "Conflict",
    detail: "The article was changed by someone else. Reload it and try again.",
    requestId: "req-1",
    retryAfterSeconds: null,
    fieldErrors: [],
  });

afterEach(() => {
  vi.restoreAllMocks();
  me.permissions = ADMIN;
});

describe("KbListPage", () => {
  it("shows managers every state with counts and a New article link", async () => {
    const { api, calls } = fakeApi({
      "GET /kb/articles": () => ({ items: [article()], next_cursor: null }),
      "GET /kb/article-counts": () => ({ draft: 1, published: 0, archived: 0 }),
    });
    renderWith(api, <KbListPage />);
    expect(await screen.findByText("Refund policy")).toBeDefined();
    expect(screen.getByRole("link", { name: /New article/ })).toBeDefined();
    expect(screen.getByTestId("kb-article-row").textContent).toContain("Draft");

    fireEvent.click(screen.getByRole("button", { name: /Drafts/ }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.key.startsWith("GET /kb/articles?") && c.key.includes("status=draft")),
      ).toBe(true),
    );
  });

  it("shows agents published articles without states or editing", async () => {
    me.permissions = ["tickets.read.all", "kb.read"];
    const { api, calls } = fakeApi({
      "GET /kb/articles": () => ({
        items: [article({ status: "published", published_at: NOW })],
        next_cursor: null,
      }),
    });
    renderWith(api, <KbListPage />);
    expect(await screen.findByText("Refund policy")).toBeDefined();
    expect(screen.queryByRole("link", { name: /New article/ })).toBeNull();
    expect(screen.queryByRole("group", { name: "Filter by state" })).toBeNull();
    expect(calls.some((c) => c.key === "GET /kb/article-counts")).toBe(false);
  });
});

describe("ArticlePage", () => {
  it("saves only the changed fields with If-Match and publishes", async () => {
    const { api, calls } = fakeApi({
      [`GET /kb/articles/${ID}`]: () => article(),
      "GET /ticket-categories": () => [],
      [`PATCH /kb/articles/${ID}`]: (o) => article({ ...(o.body as object), version: 4 }),
      [`POST /kb/articles/${ID}/publish`]: () =>
        article({ status: "published", published_at: NOW, version: 5 }),
    });
    renderWith(api, <ArticlePage articleId={ID} />);
    const title = await screen.findByLabelText("Title");
    fireEvent.change(title, { target: { value: "  Refunds and returns " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Saved.")).toBeDefined();
    const patch = calls.find((c) => c.key === `PATCH /kb/articles/${ID}`);
    expect(patch?.options.body).toEqual({ title: "Refunds and returns" });
    expect(patch?.options.headers).toEqual({ "If-Match": '"3"' });

    fireEvent.click(screen.getByRole("button", { name: /Publish/ }));
    expect(await screen.findByText(/Published: agents can read it now/)).toBeDefined();
    const publish = calls.find((c) => c.key === `POST /kb/articles/${ID}/publish`);
    expect(publish?.options.headers).toEqual({ "If-Match": '"4"' });
  });

  it("previews the Markdown and explains a conflicting change", async () => {
    let version = 3;
    const { api } = fakeApi({
      [`GET /kb/articles/${ID}`]: () => article({ version }),
      "GET /ticket-categories": () => [],
      [`PATCH /kb/articles/${ID}`]: () => {
        version = 4;
        throw conflict();
      },
    });
    renderWith(api, <ArticlePage articleId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: /Preview/ }));
    expect(screen.getByTestId("article-preview").querySelector("strong")?.textContent).toBe(
      "30 days",
    );
    fireEvent.click(screen.getByRole("button", { name: /Write/ }));
    fireEvent.change(screen.getByLabelText("Body (Markdown)"), { target: { value: "New text" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toBeDefined();
    expect(screen.getByRole("alert").textContent).toContain("Someone else changed this article");
    expect((screen.getByLabelText("Body (Markdown)") as HTMLTextAreaElement).value).toBe(
      "New text",
    );
  });

  it("renders the article read-only for agents", async () => {
    me.permissions = ["tickets.read.all", "kb.read"];
    const { api } = fakeApi({
      [`GET /kb/articles/${ID}`]: () => article({ status: "published", published_at: NOW }),
    });
    renderWith(api, <ArticlePage articleId={ID} />);
    expect(await screen.findByRole("heading", { name: "Refund policy" })).toBeDefined();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: /Publish/ })).toBeNull();
  });
});

describe("NewArticlePage", () => {
  it("needs a title, creates a draft and opens it", async () => {
    const { api, calls } = fakeApi({ "POST /kb/articles": () => article() });
    renderWith(api, <NewArticlePage />);
    fireEvent.click(screen.getByRole("button", { name: "Create draft" }));
    expect(await screen.findByText("Enter a title.")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Refund policy" } });
    fireEvent.click(screen.getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/app/kb/${ID}`));
    expect(calls.find((c) => c.key === "POST /kb/articles")?.options.body).toEqual({
      title: "Refund policy",
    });
  });
});

describe("Markdown", () => {
  it("never renders raw HTML or remote images, and isolates links", () => {
    const { container } = render(
      <Markdown
        source={
          "<script>alert(1)</script><b>bold</b>\n\n![x](https://track.example/p.gif)\n\n[site](https://example.com)"
        }
      />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    const link = container.querySelector("a");
    expect(link?.getAttribute("rel")).toBe("noopener noreferrer nofollow");
  });
});

describe("kb helpers", () => {
  it("sends only what changed and checks titles", () => {
    const saved = { title: "A", body_markdown: "b", category: null };
    expect(articleChanges(saved, { title: " A ", body: "b", categoryId: "" })).toEqual({});
    expect(articleChanges(saved, { title: "B", body: "c", categoryId: ID })).toEqual({
      title: "B",
      body_markdown: "c",
      category_id: ID,
    });
    expect(titleProblem("  ")).toBe("Enter a title.");
    expect(titleProblem("x".repeat(201))).toBe("Use at most 200 characters.");
    expect(titleProblem("ok")).toBeNull();
  });
});

function hit(overrides: Partial<KbSearchHit> = {}): KbSearchHit {
  return {
    article: { id: ID, title: "Refund policy", category: null },
    chunk_id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a99",
    heading_path: "Refunds",
    snippet: "We refund within 30 days.",
    score: 0.03,
    matched_by: ["meaning", "keywords"],
    similarity: 0.71,
    ...overrides,
  };
}

describe("KB search (P7-T2)", () => {
  it("searches published articles and shows passages with how they matched", async () => {
    const { api, calls } = fakeApi({
      "GET /kb/articles": () => ({ items: [], next_cursor: null }),
      "GET /kb/article-counts": () => ({ draft: 0, published: 1, archived: 0 }),
      "GET /kb/search": () => ({ query: "refund", mode: "hybrid", results: [hit()] }),
    });
    renderWith(api, <KbListPage />);
    fireEvent.change(await screen.findByLabelText("Search published articles"), {
      target: { value: "refund" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const passage = await screen.findByTestId("kb-passage");
    expect(passage.textContent).toContain("Refund policy");
    expect(passage.textContent).toContain("Refunds");
    expect(passage.textContent).toContain("Matched by similar meaning and same words");
    expect(calls.some((c) => c.key === "GET /kb/search?q=refund&limit=8")).toBe(true);
  });

  it("says when search could only match words", async () => {
    const { api } = fakeApi({
      "GET /kb/articles": () => ({ items: [], next_cursor: null }),
      "GET /kb/article-counts": () => ({ draft: 0, published: 0, archived: 0 }),
      "GET /kb/search": () => ({
        query: "refund",
        mode: "keyword_only",
        results: [hit({ matched_by: ["keywords"], similarity: null })],
      }),
    });
    renderWith(api, <KbListPage />);
    fireEvent.change(await screen.findByLabelText("Search published articles"), {
      target: { value: "refund" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByTestId("keyword-only")).toBeDefined();
  });

  it("shows the index state of published articles to managers", async () => {
    const { api } = fakeApi({
      "GET /kb/articles": () => ({
        items: [article({ status: "published", published_at: NOW, index_status: "queued" })],
        next_cursor: null,
      }),
      "GET /kb/article-counts": () => ({ draft: 0, published: 1, archived: 0 }),
    });
    renderWith(api, <KbListPage />);
    expect((await screen.findByTestId("kb-article-row")).textContent).toContain("Indexing…");
  });
});

describe("KnowledgePanel", () => {
  const TICKET = { id: ID, subject: "Where is my refund?" } as StaffTicket;

  it("lists the suggested articles for the ticket", async () => {
    const { api } = fakeApi({
      [`GET /tickets/${ID}/kb-suggestions`]: () => ({
        ticket_id: ID,
        query: "Where is my refund?",
        mode: "hybrid",
        results: [hit()],
      }),
    });
    renderWith(api, <KnowledgePanel ticket={TICKET} />);
    const passage = await screen.findByTestId("kb-passage");
    expect(passage.querySelector("a")?.getAttribute("href")).toBe(`/app/kb/${ID}`);
  });

  it("says when nothing matches", async () => {
    const { api } = fakeApi({
      [`GET /tickets/${ID}/kb-suggestions`]: () => ({
        ticket_id: ID,
        query: "x",
        mode: "hybrid",
        results: [],
      }),
    });
    renderWith(api, <KnowledgePanel ticket={TICKET} />);
    expect(await screen.findByTestId("knowledge-empty")).toBeDefined();
  });
});
