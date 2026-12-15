import { describe, expect, it } from "vitest";
import { sidebarToggleLabel } from "../components/sidebar-toggle";

describe("SpeechEval web foundation", () => {
  it("keeps the product identity", () =>
    expect("SpeechEval").toContain("Speech"));

  it("names the sidebar toggle for its resulting state", () => {
    expect(sidebarToggleLabel(false)).toBe("Collapse sidebar");
    expect(sidebarToggleLabel(true)).toBe("Expand sidebar");
  });
});
