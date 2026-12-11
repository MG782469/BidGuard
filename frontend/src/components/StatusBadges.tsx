import { CheckCircle2, CircleAlert, CircleHelp, Clock, ShieldCheck, XCircle } from "lucide-react";
import type {
  BidDecision, BidStatus, RequirementState, RiskLevel, RuleStatus, TenderStatus, Tier, VerificationStatus,
} from "../api/types";
import { Badge } from "./ui";

const TENDER: Record<TenderStatus, { label: string; tone: Parameters<typeof Badge>[0]["tone"] }> = {
  Draft: { label: "Draft", tone: "neutral" },
  Extracting: { label: "AI extracting", tone: "accent" },
  RulesExtracted: { label: "Rules in review", tone: "info" },
  Published: { label: "Published", tone: "pass" },
  Closed: { label: "Closed", tone: "ink" },
};

export const TenderStatusBadge = ({ status }: { status: TenderStatus }) => (
  <Badge tone={TENDER[status].tone}>{TENDER[status].label}</Badge>
);

const BID: Record<BidStatus, { label: string; tone: Parameters<typeof Badge>[0]["tone"] }> = {
  Uploaded: { label: "Draft", tone: "neutral" },
  Extracting: { label: "Reading documents", tone: "accent" },
  Verifying: { label: "Verifying registries", tone: "accent" },
  Evaluating: { label: "Evaluating rules", tone: "accent" },
  UnderReview: { label: "Under review", tone: "info" },
  Decided: { label: "Decided", tone: "ink" },
  Failed: { label: "Processing failed", tone: "fail" },
};

export const BidStatusBadge = ({ status }: { status: BidStatus }) => <Badge tone={BID[status].tone}>{BID[status].label}</Badge>;

export const isProcessing = (status: BidStatus) => status === "Extracting" || status === "Verifying" || status === "Evaluating";

const DECISION: Record<BidDecision, { label: string; tone: Parameters<typeof Badge>[0]["tone"] }> = {
  Compliant: { label: "Compliant", tone: "pass" },
  NonCompliant: { label: "Non-compliant", tone: "fail" },
  NeedsClarification: { label: "Needs clarification", tone: "warn" },
};

export const DecisionBadge = ({ decision }: { decision: BidDecision }) => (
  <Badge tone={DECISION[decision].tone}>{DECISION[decision].label}</Badge>
);

export const decisionLabel = (d: BidDecision) => DECISION[d].label;

const STATE: Record<RequirementState, { label: string; tone: Parameters<typeof Badge>[0]["tone"]; icon: typeof CheckCircle2 }> = {
  VERIFIED: { label: "Verified", tone: "pass", icon: CheckCircle2 },
  NON_COMPLIANT: { label: "Non-compliant", tone: "fail", icon: XCircle },
  DISCREPANCY: { label: "Discrepancy", tone: "fail", icon: CircleAlert },
  MANUAL_REVIEW: { label: "Manual review", tone: "warn", icon: CircleHelp },
  PENDING: { label: "Pending", tone: "neutral", icon: Clock },
};

export const stateLabel = (s: RequirementState) => STATE[s].label;

export function StateChip({ state }: { state: RequirementState }) {
  const { tone, icon: Icon, label } = STATE[state];
  return (
    <Badge tone={tone} icon={<Icon className="size-3.5" aria-hidden />}>
      {label}
    </Badge>
  );
}

const TIER: Record<Tier, string> = {
  T1: "T1 · authoritative source",
  T2: "T2 · signed document",
  T3: "T3 · unsigned / OCR document",
  T4: "T4 · self-declared",
};

export function TierBadge({ tier }: { tier: Tier }) {
  return (
    <span title={`Evidence strength ${TIER[tier]}. Tiers never decide the outcome.`}>
      <Badge tone={tier === "T1" ? "pass" : tier === "T2" ? "info" : "neutral"} icon={<ShieldCheck className="size-3.5" aria-hidden />}>
        {tier}
      </Badge>
    </span>
  );
}

export const tierLabel = (t: Tier) => TIER[t];

export const RuleStatusBadge = ({ status }: { status: RuleStatus }) =>
  status === "AiDraft" ? <Badge tone="accent">AI draft</Badge> : <Badge tone="pass">Approved</Badge>;

const SOURCE_STATUS: Record<VerificationStatus, { label: string; tone: Parameters<typeof Badge>[0]["tone"] }> = {
  Match: { label: "Match", tone: "pass" },
  NameAmbiguous: { label: "Name ambiguous", tone: "warn" },
  Conflict: { label: "Conflict", tone: "fail" },
  NotFound: { label: "Not found", tone: "fail" },
  Unavailable: { label: "Source down", tone: "warn" },
};

export function VerificationBadge({ status }: { status: VerificationStatus }) {
  const { label, tone } = SOURCE_STATUS[status];
  const Icon = status === "Match" ? CheckCircle2 : CircleAlert;
  return (
    <Badge tone={tone} icon={<Icon className="size-3.5" aria-hidden />}>
      {label}
    </Badge>
  );
}

const RISK = { Low: "pass", Medium: "warn", High: "fail" } as const;

export const RiskBadge = ({ level }: { level: RiskLevel }) => <Badge tone={RISK[level]}>{level} risk</Badge>;
