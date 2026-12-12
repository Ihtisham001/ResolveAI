import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SlaTargets } from "./sla-targets";

describe("SlaTargets", () => {
  it("says a target was met late instead of calling it a running breach", () => {
    render(
      <SlaTargets
        sla={{
          first_response: {
            due_at: "2026-12-08T02:52:00Z",
            state: "breached",
            met_at: "2026-12-08T03:35:00Z",
          },
          resolution: { due_at: "2026-12-09T22:52:00Z", state: "breached", met_at: null },
        }}
      />,
    );
    const [first, resolution] = screen.getAllByRole("listitem");
    expect(first?.textContent).toMatch(/^First response: .+ · met late, /);
    expect(resolution?.textContent).toMatch(/^Resolution: .+ · breached$/);
  });
});
