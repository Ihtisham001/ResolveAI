// Setup for the jsdom ("dom") Vitest project.
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Vitest globals are off, so React Testing Library cannot register its automatic cleanup:
// unmount rendered trees after every test explicitly.
afterEach(() => {
  cleanup();
});
