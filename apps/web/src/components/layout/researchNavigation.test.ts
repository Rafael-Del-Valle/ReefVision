import { describe, expect, it } from "vitest";
import { WORKSPACE_INSPECTOR_VIEWS } from "./workspaceInspector";
import {
  researchWorkspaces,
  searchDestinations,
  workspaceFor,
} from "./researchNavigation";

describe("research navigation", () => {
  it("provides a reachable destination for every qualified workspace", () => {
    expect(researchWorkspaces.map((g) => g.label)).toEqual([
      "Overview",
      "Media",
      "Annotation",
      "Models",
      "Analysis",
      "Workflows",
      "Settings",
    ]);
    for (const view of WORKSPACE_INSPECTOR_VIEWS)
      expect(workspaceFor(view)).toBeDefined();
    const ids = researchWorkspaces.flatMap((g) => g.items.map((i) => i.id));
    expect(new Set(ids).size).toBe(ids.length);
  });
  it("finds tasks using research terms and resolves the old ecology shortcut", () => {
    expect(
      searchDestinations("skeleton").some((d) => d.id === "morphology"),
    ).toBe(true);
    expect(searchDestinations("best.pt").some((d) => d.id === "models")).toBe(
      true,
    );
    expect(workspaceFor("research_ecology")?.label).toBe("Analysis");
  });
});
