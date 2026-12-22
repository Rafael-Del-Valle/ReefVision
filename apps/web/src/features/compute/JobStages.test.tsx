import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import type { JobRecord } from "../../api/client";
import { JobStatusCard } from "../system/SystemPanel";
import { ComputeWorkspace } from "./ComputeWorkspace";

it.each([
  ["failed", "training", "Failed during training"],
  ["failed", "failed", "failed"],
  ["running", "preparing_dataset", "preparing dataset"],
  ["queued", "queued", "queued"],
])(
  "shows the recorded phase for a %s job in both views",
  (status, stage, expected) => {
    const job: JobRecord = {
      id: "training-job",
      project_id: "study",
      job_type: "training",
      status,
      progress_current: 0,
      progress_total: 1,
      request_json: {},
      result_json: { stage },
      error_message: status === "failed" ? "CUDA out of memory." : null,
      created_at: "2026-12-02T00:00:00Z",
      started_at: null,
      completed_at: null,
    };
    const cache = new QueryClient({
      defaultOptions: { queries: { staleTime: Infinity } },
    });
    cache.setQueryData(["compute-resources"], {
      cpu_slots: 1,
      gpu_slots: 1,
      cpu_in_use: 0,
      gpu_in_use: 0,
    });
    cache.setQueryData(["compute-jobs", "study", 0], {
      items: [{ job, pool: "gpu", admission: "inactive" }],
      total: 1,
    });
    const view = render(
      <QueryClientProvider client={cache}>
        <JobStatusCard job={job} title="Training history" />
        <ComputeWorkspace projectId="study" />
      </QueryClientProvider>,
    );
    expect(
      screen.getByText(expected, { selector: ".status-chip" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Progress.*·/)).toHaveTextContent(expected);
    view.unmount();
    cache.clear();
  },
);
