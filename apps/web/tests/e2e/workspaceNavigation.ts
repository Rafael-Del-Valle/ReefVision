import type { Locator, Page } from "@playwright/test";

type Workspace =
  | "Overview"
  | "Media"
  | "Annotation"
  | "Models"
  | "Analysis"
  | "Workflows"
  | "Settings";

export function workspaceTab(page: Page, workspace: Workspace) {
  return page
    .getByRole("tablist", { name: "Workspaces", exact: true })
    .getByRole("tab", { name: workspace, exact: true });
}

export async function openDisclosure(scope: Page | Locator, name: string) {
  const summary = scope.locator("summary").filter({ hasText: name });
  if (
    !(await summary.evaluate((element) =>
      element.parentElement?.hasAttribute("open"),
    ))
  ) {
    await summary.click();
  }
}

export async function openProjectTool(
  page: Page,
  workspace: Workspace,
  tool: string,
) {
  const primary = workspaceTab(page, workspace);
  if ((await primary.getAttribute("aria-selected")) !== "true") {
    await primary.click();
  }
  const destination = page
    .getByRole("tablist", { name: workspace, exact: true })
    .getByRole("tab", { name: tool, exact: true });
  if ((await destination.getAttribute("aria-selected")) !== "true") {
    await destination.click();
  }
}
