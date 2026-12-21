export type SimulationArtifactView = {
  kind: string;
  digest: string;
  key: string;
  spec_key: string;
};

export type SimulationRunView = {
  spec_digest: string;
  result_digest: string;
  status:
    | "pending"
    | "running"
    | "completed"
    | "failed"
    | "cancelled"
    | "interrupted";
  completed_samples: number;
  total_samples: number;
  artifacts: SimulationArtifactView[];
  runtime: Record<string, string | number | boolean>;
  cost_usd: string | null;
  cost_cap_usd: string | null;
  cached: boolean;
};

export type BalanceAssertionView = {
  assertion_id: string;
  metric: string;
  cohort: string;
  percentile: string;
  dimension: string | null;
  status: "pass" | "warn" | "fail";
  severity: "blocking" | "warning";
  observed_value: string | null;
  sample_size: number;
  confidence_interval: [string, string] | null;
  baseline_result_digest: string | null;
  effect_size: string | null;
  relative_effect: string | null;
  approval_comment: string | null;
  publication_blocking: boolean;
  code: string;
  message: string;
};

export type AssertionReportView = {
  publication_blocked: boolean;
  digest: string;
  counts: Record<string, number>;
  blocking_failures: string[];
  warnings_unapproved: string[];
  results: BalanceAssertionView[];
};

export type ExperimentView = {
  experiment_id: string;
  hypothesis: string;
  owner: string;
  studio_id: string;
  game_id: string;
  layer: string;
  status: "draft" | "running" | "stopped" | "closed" | "decided";
  allowed_transitions: Array<"start" | "stop" | "close" | "decide">;
  analysis?: Record<string, unknown>;
};

export type MonetizationCatalogView = {
  products: Array<Record<string, unknown>>;
  ad_placements: Array<
    Record<string, unknown> & { kill_switch_action: "kill" }
  >;
  offers: Array<Record<string, unknown> & { kill_switch_action: "kill" }>;
  bounds: Record<string, string | number>;
};

export type ReleaseGateView = {
  studio_id: string;
  game_id: string;
  passed: boolean;
  blockers: Array<{
    code: string;
    category: string;
    detail: string;
    refs: string[];
  }>;
  warnings: Array<{
    code: string;
    category: string;
    detail: string;
    refs: string[];
  }>;
  evidence_digest: string;
  report_digest: string;
  generated_at: string;
  blocker_categories: string[];
  warning_categories: string[];
};

export const canPublish = (report: ReleaseGateView): boolean =>
  report.passed && report.blockers.length === 0;
