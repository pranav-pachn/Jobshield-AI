export type InvestigationState = 
  | "RECEIVED"
  | "PLANNING"
  | "INVESTIGATING"
  | "EVIDENCE_AGGREGATION"
  | "CONTRADICTION_ANALYSIS"
  | "FINAL_DECISION"
  | "COMPLETED"
  | "PARTIAL"
  | "DEGRADED"
  | "FAILED";

export interface DecisionPolicyResult {
  decision: "SAFE" | "HUMAN_REVIEW" | "SCAM" | "FAILED";
  policy_version: string;
  reason: string;
  risk: number;
  confidence: number;
}

export interface EvaluationDimension {
  score: number;
  label: string;
}

export interface EvidenceQuality {
  level: "Low" | "Medium" | "High";
  score: number;
}

export interface BetterEvaluation {
  content_risk:          EvaluationDimension;
  recruiter_trust:       EvaluationDimension;
  threat_match:          EvaluationDimension;
  historical_similarity: EvaluationDimension;
  overall_risk:          EvaluationDimension;
  evidence_quality:      EvidenceQuality;
  confidence:            number;
  sources_used:          number;
  contradictions:        number;
  missing_evidence:      number;
}

export interface InvestigationInput {
  jobText: string;
  recruiterName?: string;
  email?: string;
  emailDomain?: string;
  company?: string;
  companyDomain?: string;
  linkedinUrl?: string;
  phone?: string;
  jobUrl?: string;
  recruiterContext?: Record<string, unknown>;
  inputType?: "url" | "description" | "message" | "company" | "recruiter";
  jobTitle?: string;
  jobLocation?: string;
  salary?: string;
  employmentType?: string;
  sourcePlatform?: string;
}

export interface ExtractedJobData {
  jobTitle?: string;
  company?: string;
  companyDomain?: string;
  location?: string;
  salary?: string;
  employmentType?: string;
  experience?: string;
  description: string;
  recruiterName?: string;
  recruiterEmail?: string;
  recruiterPhone?: string;
  sourcePlatform?: string;
  originalUrl: string;
}

export interface JobExtractionResult {
  success: boolean;
  url: string;
  domain: string;
  platform: string;
  platformTrust: "High" | "Medium" | "Low";
  isBlockedOrRequiresAuth?: boolean;
  error?: string;
  extracted?: ExtractedJobData;
}

export interface Signal {
  signal: string;
  severity: "low" | "medium" | "high" | "critical";
  confidence: number;
  evidence: string;
}

export interface ThreatMatch {
  sourceId: string;
  similarity: number;
  evidenceQuality: string;
  relevance: "low" | "medium" | "high";
  agentConfidence: number;
  evidence: string;
}

export interface ContradictionDetail {
  description: string;
  agents: string[];
}

export interface EvidenceBundle {
  contentEvidence: Signal[];
  recruiterEvidence: Signal[];
  threatEvidence: ThreatMatch[];
  supportingSignals: number;
  contradictions: number;
  contradictionDetails: ContradictionDetail[];
  missingEvidence: string[];
  overallEvidenceConfidence: number;
  investigationMetadata: Record<string, unknown>;
}

export interface FinalDecisionOutput {
  verdict: "SAFE" | "LOW_RISK" | "MEDIUM_RISK" | "HIGH_RISK" | "CRITICAL";
  riskScore: number;
  confidence: number;
  why: string[];
  evidence: Record<string, unknown>[];
  contradictions: string[];
  recommendations: string[];
}

export interface AgentFailure {
  agent: string;
  status: "failed";
  reason: string;
  fallback: "insufficient_evidence" | "empty_results";
}

export interface ContentInvestigatorOutput {
  agent: "content_investigator";
  riskSignals: Signal[];
  riskScore: number;
  confidence: number;
}

export interface RecruiterInvestigatorOutput {
  agent: "recruiter_investigator";
  identitySignals: Signal[];
  consistencyScore: number;
  status: "success" | "insufficient_evidence" | "failed";
}

export interface ThreatIntelligenceOutput {
  agent: "threat_intelligence";
  matches: ThreatMatch[];
  confidence: number;
  status: "success" | "failed";
}

export interface ProviderAttempt {
  provider: string;
  model: string;
  status: 'SUCCESS' | 'RATE_LIMITED' | 'NO_CREDITS' | 'AUTH_FAILED' | 'MODEL_UNAVAILABLE' | 'TIMEOUT' | 'NETWORK_ERROR' | 'VALIDATION_FAILED' | 'MALFORMED_JSON' | 'EMPTY_RESPONSE' | 'UNKNOWN_ERROR';
  latencyMs: number;
  error?: string;
}

export interface AgentTrace {
  agentName: string;
  startedAt: string;
  completedAt: string;
  latencyMs: number;
  providerAttempts: ProviderAttempt[];
  inputTokens?: number;
  outputTokens?: number;
  status: string;
  output: unknown;
}

export interface DemoScenario {
  id: string;
  title: string;
  category: "SCAM" | "SAFE" | "HUMAN_REVIEW";
  description: string;
  input: InvestigationInput;
}

export interface InvestigationTrace {
  investigationId: string;
  executionMode?: "LIVE" | "DEMO";
  isSimulated?: boolean;
  state: 'RECEIVED' | 'PLANNING' | 'INVESTIGATING' | 'EVIDENCE_AGGREGATION' | 'FINAL_DECISION' | 'COMPLETED' | 'PARTIAL' | 'DEGRADED' | 'FAILED';
  degradationReason?: string;
  input: InvestigationInput;
  agentTraces: AgentTrace[];
  contentFindings?: ContentInvestigatorOutput | AgentFailure;
  recruiterFindings?: RecruiterInvestigatorOutput | AgentFailure;
  threatFindings?: ThreatIntelligenceOutput | AgentFailure;
  evidenceAggregation?: EvidenceBundle;
  finalDecision?: FinalDecisionOutput;
  createdAt: string;
  completedAt?: string;
  totalLatencyMs?: number;
  evaluation?: BetterEvaluation;
  decisionPolicy?: DecisionPolicyResult;
}
