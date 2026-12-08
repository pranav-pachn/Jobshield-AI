import { EvaluationScorer } from "../src/evaluation/EvaluationScorer";
import { EvaluationCase, EvaluationResult } from "../src/evaluation/adapters/IEvaluationAdapter";

describe("EvaluationScorer", () => {
  it("calculates F1 correctly for a tiny known dataset", () => {
    // Truth: S S S F F F
    const cases: EvaluationCase[] = [
      { id: "1", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "2", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "3", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "4", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "5", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "6", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
    ];

    // Prediction: S S F F F F
    // Means:
    // 1: SCAM (TP)
    // 2: SCAM (TP)
    // 3: SAFE (FN)
    // 4: SAFE (TN)
    // 5: SAFE (TN)
    // 6: SAFE (TN)
    //
    // TP = 2
    // FN = 1
    // FP = 0
    // TN = 3
    // Precision = 2 / (2 + 0) = 1.0
    // Recall = 2 / (2 + 1) = 0.666...
    // F1 = 2 * (1.0 * 0.666...) / (1.0 + 0.666...) = 0.8
    const results: EvaluationResult[] = [
      { decision: "SCAM", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
      { decision: "SCAM", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
      { decision: "SAFE", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
      { decision: "SAFE", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
      { decision: "SAFE", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
      { decision: "SAFE", mode: "LIVE", confidence: 1, detected_signals: [], latencyMs: 10, cost: 0, isError: false },
    ];

    const metrics = EvaluationScorer.score(cases, results);
    
    expect(metrics.precision).toBe(1.0);
    expect(metrics.recall).toBeCloseTo(0.6667, 3);
    expect(metrics.f1).toBeCloseTo(0.8, 1);
    expect(metrics.errorRate).toBe(0);
    expect(metrics.fallbackRate).toBe(0);
    expect(metrics.explainabilityMetrics.unsupportedClaimRate).toBe(0);
  });

  it("counts provider errors once and does not treat them as abstentions", () => {
    const cases: EvaluationCase[] = [
      { id: "1", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "2", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "3", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
      { id: "4", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
    ];

    const results: EvaluationResult[] = [
      // Both isError=true and DEGRADED + PROVIDER_UNAVAILABLE: must count once
      { decision: "ABSTAIN", mode: "DEGRADED", reason: "PROVIDER_UNAVAILABLE", confidence: 0, detected_signals: [], latencyMs: 50, cost: 0, isError: true },
      // Degraded provider_error with isError=false: must also count once
      { decision: "ABSTAIN", mode: "DEGRADED", reason: "provider_error", confidence: 0, detected_signals: [], latencyMs: 50, cost: 0, isError: false },
      // Genuine abstention
      { decision: "ABSTAIN", mode: "LIVE", confidence: 0.4, detected_signals: [], latencyMs: 30, cost: 0, isError: false },
      // Correct SAFE
      { decision: "SAFE", mode: "LIVE", confidence: 0.9, detected_signals: [], latencyMs: 20, cost: 0, isError: false },
    ];

    const metrics = EvaluationScorer.score(cases, results);

    expect(metrics.errorRate).toBeCloseTo(0.5, 5); // 2 / 4, not 3 / 4 or 4 / 4
    expect(metrics.coverage).toBeCloseTo(0.5, 5); // 2 completed / 4 total
    expect(metrics.abstentionRate).toBeCloseTo(0.5, 5); // 1 genuine abstain / 2 completed
    expect(metrics.selectiveAccuracy).toBe(1.0);
  });

  it("computes fallbackRate and trace-based unsupportedClaimRate accurately", () => {
    const cases: EvaluationCase[] = [
      { id: "1", text: "...", label: "SCAM", category: "c1", difficulty: "HARD", expected_signals: ["fee", "telegram"], source_type: "synth" },
      { id: "2", text: "...", label: "SAFE", category: "c1", difficulty: "EASY", expected_signals: [], source_type: "synth" },
    ];

    const results: EvaluationResult[] = [
      {
        decision: "SCAM",
        mode: "LIVE",
        confidence: 0.9,
        detected_signals: ["registration fee", "unverified claim"],
        latencyMs: 100,
        cost: 0.01,
        isError: false,
        fallbackUsed: true,
        evidenceMetrics: { totalClaims: 4, supportedClaims: 3 },
        agentMetrics: {
          toolCalls: 2,
          uniqueToolsUsed: 2,
          maxStepsReached: false,
          stoppedEarly: false,
          executionSuccess: true,
          toolErrors: 0,
          invalidToolCalls: 0,
          fallbackUsed: true,
        },
      },
      {
        decision: "SAFE",
        mode: "LIVE",
        confidence: 0.95,
        detected_signals: [],
        latencyMs: 80,
        cost: 0.01,
        isError: false,
        evidenceMetrics: { totalClaims: 0, supportedClaims: 0 },
      },
    ];

    const metrics = EvaluationScorer.score(cases, results);

    expect(metrics.fallbackRate).toBeCloseTo(0.5, 5);
    expect(metrics.explainabilityMetrics.evidenceCoverage).toBeCloseTo(0.75, 5);
    expect(metrics.explainabilityMetrics.unsupportedClaimRate).toBeCloseTo(0.25, 5);
  });

  it("bounds signal-based fallback evidenceCoverage and unsupportedClaimRate to [0, 1]", () => {
    const cases: EvaluationCase[] = [
      { id: "1", text: "...", label: "SCAM", category: "c1", difficulty: "EASY", expected_signals: ["fee", "upfront"], source_type: "synth" },
    ];

    const results: EvaluationResult[] = [
      {
        decision: "SCAM",
        mode: "LIVE",
        confidence: 0.85,
        detected_signals: ["upfront fee"],
        latencyMs: 25,
        cost: 0,
        isError: false,
      },
    ];

    const metrics = EvaluationScorer.score(cases, results);

    expect(metrics.explainabilityMetrics.evidenceCoverage).toBe(1);
    expect(metrics.explainabilityMetrics.unsupportedClaimRate).toBe(0);
  });
});
