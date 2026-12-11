// Mirrors the BidGuard API DTOs (JSON camelCase, enums as strings).

export type UserRole = "Admin" | "Officer" | "Bidder";
export type OrganizationCategory = "MSE" | "Medium" | "Large";
export type TenderStatus = "Draft" | "Extracting" | "RulesExtracted" | "Published" | "Closed";
export type RuleCategory = "Eligibility" | "Technical" | "Financial" | "Document";
export type RuleStatus = "AiDraft" | "Approved";
export type ExemptionKind = "None" | "Emd" | "PriorExperienceTurnover";
/** The five requirement states from the deck. Tiers show evidence strength; they never decide the outcome. */
export type RequirementState = "VERIFIED" | "NON_COMPLIANT" | "DISCREPANCY" | "MANUAL_REVIEW" | "PENDING";
export const REQUIREMENT_STATES: RequirementState[] = ["VERIFIED", "NON_COMPLIANT", "DISCREPANCY", "MANUAL_REVIEW", "PENDING"];
export type Tier = "T1" | "T2" | "T3" | "T4";
export type RiskLevel = "Low" | "Medium" | "High";
export type BidStatus = "Uploaded" | "Extracting" | "Verifying" | "Evaluating" | "UnderReview" | "Decided" | "Failed";
export type BidDecision = "Compliant" | "NonCompliant" | "NeedsClarification";
export type ExtractionStatus = "Pending" | "Completed" | "Failed";
export type VerificationSource = "GST" | "MCA" | "Udyam" | "EPFO";
export type VerificationStatus = "Match" | "NameAmbiguous" | "Conflict" | "NotFound" | "Unavailable";
export type CredentialType =
  | "GST" | "Udyam" | "PAN" | "EPFO" | "ISO9001" | "OemAuthorization" | "ExperienceCertificate" | "DPIIT" | "Other";
export type NotificationType = "CredentialExpiring" | "BidEvaluated" | "RulesReady" | "BidDecided" | "ProcessingFailed";

export interface UserDto {
  id: string;
  email: string;
  fullName: string;
  role: UserRole;
  organizationId: string | null;
  isActive: boolean;
}

export interface AuthResult {
  accessToken: string;
  accessTokenExpiresAt: string;
  refreshToken: string;
  refreshTokenExpiresAt: string;
  user: UserDto;
}

export interface PagedResult<T> {
  items: T[];
  page: number;
  pageSize: number;
  total: number;
}

export interface TenderDto {
  id: string;
  gemBidNumber: string;
  title: string;
  category: string;
  estimatedValue: number;
  emdAmount: number;
  bidEndDate: string;
  status: TenderStatus;
  tenderDocumentId: string | null;
  freshnessDays: number;
  extractionEngine: string | null;
  failureReason: string | null;
  publishedAt: string | null;
  createdAt: string;
}

/** Compliance-as-Code expression tree. */
export type RuleExpression =
  | { all: RuleExpression[] }
  | { any: RuleExpression[] }
  | { not: RuleExpression }
  | { field: string; op: string; value?: unknown; source?: string };

export interface RuleDto {
  id: string;
  tenderId: string;
  code: string;
  title: string;
  category: RuleCategory;
  isMandatory: boolean;
  weight: number;
  expression: RuleExpression;
  sourceClause: string | null;
  sourcePage: number | null;
  exemptionKind: ExemptionKind | null;
  status: RuleStatus;
  asOf: string;
  draftedBy: string | null;
  approvedAt: string | null;
}

export interface RuleInput {
  code: string;
  title: string;
  category: RuleCategory;
  isMandatory: boolean;
  weight: number;
  expression: RuleExpression;
  sourceClause: string | null;
  sourcePage: number | null;
  exemptionKind: ExemptionKind | null;
}

export interface BidDto {
  id: string;
  tenderId: string;
  tenderTitle: string | null;
  gemBidNumber: string | null;
  organizationId: string;
  organizationName: string | null;
  isSimulation: boolean;
  status: BidStatus;
  submittedAt: string | null;
  overallScore: number | null;
  suggestedDecision: BidDecision | null;
  riskLevel: RiskLevel | null;
  riskReasons: string[];
  processingMs: number | null;
  decision: BidDecision | null;
  decisionRemarks: string | null;
  failureReason: string | null;
  createdAt: string;
}

export interface DocumentDto {
  id: string;
  fileName: string;
  contentType: string;
  sizeBytes: number;
  sha256: string;
  docType: string | null;
  extractionStatus: ExtractionStatus;
  ocrUsed: boolean;
  signed: boolean;
  injectionFlags: string[];
  createdAt: string;
}

export interface DocumentEvidence {
  kind: "document";
  key: string;
  value: string;
  confidence: number;
  documentId: string;
  fileName: string | null;
  page: number | null;
  boundingBox: number[] | null;
  tier: Tier;
  note?: string;
}

export interface RegistryEvidence {
  kind: "registry";
  source: VerificationSource;
  identifier: string;
  status: VerificationStatus;
  registeredName: string | null;
  nameScore: number | null;
  statusOnDate: string | null;
  asOfDate: string;
  checkedAt: string;
  fromCache: boolean;
  tier: Tier;
}

export interface ProfileEvidence {
  kind: "profile";
  key: string;
  value: string;
  tier: Tier;
}

export interface DerivedEvidence {
  kind: "derived";
  key: string;
  value: string | number;
  from: string[];
  tier: Tier;
}

export type Evidence = DocumentEvidence | RegistryEvidence | ProfileEvidence | DerivedEvidence;

export interface EvaluationDto {
  id: string;
  ruleId: string;
  ruleCode: string;
  ruleTitle: string;
  category: RuleCategory;
  isMandatory: boolean;
  weight: number;
  state: RequirementState;
  effectiveState: RequirementState;
  tier: Tier | null;
  flags: string[];
  exempted: boolean;
  asOfDate: string | null;
  explanation: string;
  evidence: Evidence[];
  officerOverride: RequirementState | null;
  overrideReason: string | null;
  sourceClause: string | null;
  sourcePage: number | null;
}

export interface VerificationDto {
  source: VerificationSource;
  identifier: string;
  status: VerificationStatus;
  registeredName: string | null;
  nameScore: number | null;
  statusOnDate: string | null;
  asOfDate: string | null;
  history: { status: string; from: string }[];
  fromCache: boolean;
  checkedAt: string;
}

export interface FixDto {
  ruleCode: string;
  ruleTitle: string;
  isMandatory: boolean;
  currentState: RequirementState;
  scoreGain: number;
  action: string;
}

export interface BidReportDto {
  bid: BidDto;
  tender: TenderDto;
  documents: DocumentDto[];
  verifications: VerificationDto[];
  evaluations: EvaluationDto[];
  stateCounts: Record<RequirementState, number>;
  fixes: FixDto[];
}

export interface CopilotCitation {
  chunkId: string;
  text: string;
  documentId: string | null;
  fileName: string | null;
  page: number | null;
  scope: "tender" | "bid" | "verdict";
}

export interface CopilotAnswer {
  answer: string;
  citations: CopilotCitation[];
  engine: string;
}

export interface CredentialDto {
  id: string;
  type: CredentialType;
  number: string;
  issuedOn: string | null;
  expiresOn: string | null;
}

export interface OrganizationDto {
  id: string;
  legalName: string;
  pan: string;
  gstin: string | null;
  udyamNumber: string | null;
  cin: string | null;
  epfoCode: string | null;
  category: OrganizationCategory;
  isStartup: boolean;
  dpiitNumber: string | null;
  credentials: CredentialDto[];
}

export interface NotificationDto {
  id: string;
  type: NotificationType;
  message: string;
  referenceId: string | null;
  isRead: boolean;
  createdAt: string;
}

export interface ComplianceStats {
  totalTenders: number;
  publishedTenders: number;
  totalBids: number;
  bidsByDecision: Record<string, number>;
  requirementsByState: Record<string, number>;
  sourceOutages: string[];
  circuitBreakers: Record<string, string>;
  topFailingRules: { ruleCode: string; ruleTitle: string; failures: number }[];
}

export interface AuditLogDto {
  sequence: number;
  timestamp: string;
  actorId: string | null;
  action: string;
  entityType: string;
  entityId: string;
  payloadJson: string;
  hash: string;
  prevHash: string;
}

export interface AuditChainStatus {
  isIntact: boolean;
  entriesChecked: number;
  firstBrokenEntryId: string | null;
  firstBrokenSequence: number | null;
}
