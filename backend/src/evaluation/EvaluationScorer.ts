import { EvaluationCase, EvaluationResult } from "./adapters/IEvaluationAdapter";

export interface EvaluationSummaryMetrics {
  precision: number;
  recall: number;
  f1: number;
  falsePositiveRate: number;
  falseNegativeRate: number;

  coverage: number;
  abstentionRate: number;
  selectiveAccuracy: number;

  avgLatencyMs: number;
  p50LatencyMs: number;
  p95LatencyMs: number;

  averageCost: number;
  totalCost: number;
  costPerCorrectDecision: number;
  totalTokens: number;
  avgTokens: number;

  fallbackRate: number;
  errorRate: number;

  explainabilityMetrics: {
    signalRecall: number;
    evidenceCoverage: number;
    unsupportedClaimRate: number;
  };

  agentMetrics?: {
    avgToolCalls: number;
    avgUniqueToolsUsed: number;
    maxStepsReachedRate: number;
    stoppedEarlyRate: number;
    executionSuccessRate: number;
    avgToolErrors: number;
    avgInvalidToolCalls: number;
  };
}

export class EvaluationScorer {
  static score(cases: EvaluationCase[], results: EvaluationResult[]): EvaluationSummaryMetrics {
    if (cases.length !== results.length) {
      throw new Error(`EvaluationScorer mismatch: ${cases.length} cases vs ${results.length} results`);
    }

    let tp = 0; // True Positive (Correct SCAM)
    let fp = 0; // False Positive (SAFE marked as SCAM)
    let tn = 0; // True Negative (Correct SAFE)
    let fn = 0; // False Negative (SCAM marked as SAFE)
    let abstentions = 0;
    let errors = 0;
    let fallbacks = 0;
    
    let totalLatency = 0;
    const latencies: number[] = [];
    let totalCost = 0;
    let totalTokens = 0;

    let signalMatches = 0;
    let signalExpected = 0;
    let totalDetectedSignals = 0;
    let supportedDetectedSignals = 0;

    let traceTotalClaims = 0;
    let traceSupportedClaims = 0;
    let traceCasesWithMetrics = 0;
    let retrievalCoverageSum = 0;
    let retrievalCoverageCount = 0;

    let totalToolCalls = 0;
    let totalUniqueTools = 0;
    let maxStepsCount = 0;
    let stoppedEarlyCount = 0;
    let successCount = 0;
    let totalToolErrors = 0;
    let totalInvalidToolCalls = 0;
    let agentCases = 0;

    for (let i = 0; i < cases.length; i++) {
      const gt = cases[i];
      const res = results[i];

      totalLatency += res.latencyMs;
      latencies.push(res.latencyMs);
      totalCost += res.cost;
      totalTokens += res.totalTokens || 0;

      if (res.fallbackUsed || res.agentMetrics?.fallbackUsed) {
        fallbacks++;
      }

      if (res.agentMetrics) {
        agentCases++;
        totalToolCalls += res.agentMetrics.toolCalls;
        totalUniqueTools += res.agentMetrics.uniqueToolsUsed;
        if (res.agentMetrics.maxStepsReached) maxStepsCount++;
        if (res.agentMetrics.stoppedEarly) stoppedEarlyCount++;
        if (res.agentMetrics.executionSuccess) successCount++;
        totalToolErrors += res.agentMetrics.toolErrors;
        totalInvalidToolCalls += res.agentMetrics.invalidToolCalls;
      }

      // Count each failed evaluation case once regardless of whether it arrived via isError or degraded provider failure
      const isProviderFailure =
        res.mode === "DEGRADED" &&
        (res.reason === "PROVIDER_UNAVAILABLE" || res.reason === "provider_error");
      const isCaseError = Boolean(res.isError || isProviderFailure);

      if (isCaseError) {
        errors++;
      } else if (res.decision === "ABSTAIN") {
        abstentions++;
      } else if (res.decision === "SCAM" && gt.label === "SCAM") {
        tp++;
      } else if (res.decision === "SCAM" && gt.label === "SAFE") {
        fp++;
      } else if (res.decision === "SAFE" && gt.label === "SAFE") {
        tn++;
      } else if (res.decision === "SAFE" && gt.label === "SCAM") {
        fn++;
      }

      // Explainability: Signal recall & evidence-backed claim coverage
      const expectedSignals = gt.expected_signals || [];
      if (expectedSignals.length > 0) {
        signalExpected += expectedSignals.length;
        for (const sig of expectedSignals) {
          const matched = res.detected_signals.some(ds => ds.includes(sig) || sig.includes(ds));
          if (matched) signalMatches++;
        }
      }

      for (const ds of res.detected_signals) {
        if (expectedSignals.some(sig => ds.includes(sig) || sig.includes(ds))) {
          supportedDetectedSignals++;
        }
      }
      totalDetectedSignals += res.detected_signals.length;

      if (res.evidenceMetrics) {
        const claimsInCase = Math.max(0, res.evidenceMetrics.totalClaims);
        const supportedInCase = Math.min(claimsInCase, Math.max(0, res.evidenceMetrics.supportedClaims));
        traceTotalClaims += claimsInCase;
        traceSupportedClaims += supportedInCase;
        traceCasesWithMetrics++;
      }

      if (res.retrievalMetrics) {
        retrievalCoverageSum += res.retrievalMetrics.evidenceCoverage;
        retrievalCoverageCount++;
      }
    }

    const total = cases.length;
    const completed = total - errors;

    const precision = tp + fp > 0 ? tp / (tp + fp) : 0;
    const recall = tp + fn > 0 ? tp / (tp + fn) : 0;
    const f1 = precision + recall > 0 ? 2 * ((precision * recall) / (precision + recall)) : 0;

    const actualNegatives = tn + fp;
    const falsePositiveRate = actualNegatives > 0 ? fp / actualNegatives : 0;
    const actualPositives = tp + fn;
    const falseNegativeRate = actualPositives > 0 ? fn / actualPositives : 0;

    const coverage = total > 0 ? completed / total : 0;
    const abstentionRate = completed > 0 ? abstentions / completed : 0;
    
    const decisionsMade = tp + fp + tn + fn;
    const selectiveAccuracy = decisionsMade > 0 ? (tp + tn) / decisionsMade : 0;

    latencies.sort((a, b) => a - b);
    const p50 = latencies[Math.floor(latencies.length * 0.5)] || 0;
    const p95 = latencies[Math.floor(latencies.length * 0.95)] || 0;

    const signalRecall = signalExpected > 0 ? signalMatches / signalExpected : 0;

    let evidenceCoverage = 0;
    let unsupportedClaimRate = 0;

    if (traceCasesWithMetrics > 0) {
      if (traceTotalClaims > 0) {
        evidenceCoverage = traceSupportedClaims / traceTotalClaims;
        unsupportedClaimRate = (traceTotalClaims - traceSupportedClaims) / traceTotalClaims;
      } else {
        evidenceCoverage = retrievalCoverageCount > 0 ? retrievalCoverageSum / retrievalCoverageCount : 0;
        unsupportedClaimRate = 0;
      }
    } else if (retrievalCoverageCount > 0) {
      evidenceCoverage = retrievalCoverageSum / retrievalCoverageCount;
      unsupportedClaimRate = totalDetectedSignals > 0
        ? (totalDetectedSignals - supportedDetectedSignals) / totalDetectedSignals
        : 0;
    } else {
      evidenceCoverage = totalDetectedSignals > 0 ? supportedDetectedSignals / totalDetectedSignals : 0;
      unsupportedClaimRate = totalDetectedSignals > 0
        ? (totalDetectedSignals - supportedDetectedSignals) / totalDetectedSignals
        : 0;
    }

    return {
      precision,
      recall,
      f1,
      falsePositiveRate,
      falseNegativeRate,
      coverage,
      abstentionRate,
      selectiveAccuracy,
      avgLatencyMs: total > 0 ? totalLatency / total : 0,
      p50LatencyMs: p50,
      p95LatencyMs: p95,
      averageCost: total > 0 ? totalCost / total : 0,
      totalCost,
      costPerCorrectDecision: (tp + tn) > 0 ? totalCost / (tp + tn) : 0,
      totalTokens,
      avgTokens: total > 0 ? totalTokens / total : 0,
      fallbackRate: total > 0 ? fallbacks / total : 0,
      errorRate: total > 0 ? errors / total : 0,
      explainabilityMetrics: {
        signalRecall,
        evidenceCoverage,
        unsupportedClaimRate,
      },
      agentMetrics: agentCases > 0 ? {
        avgToolCalls: totalToolCalls / agentCases,
        avgUniqueToolsUsed: totalUniqueTools / agentCases,
        maxStepsReachedRate: maxStepsCount / agentCases,
        stoppedEarlyRate: stoppedEarlyCount / agentCases,
        executionSuccessRate: successCount / agentCases,
        avgToolErrors: totalToolErrors / agentCases,
        avgInvalidToolCalls: totalInvalidToolCalls / agentCases
      } : undefined
    };
  }
}
