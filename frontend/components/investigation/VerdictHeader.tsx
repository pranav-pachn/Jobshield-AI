"use client";

import { DecisionPolicyResult, FinalDecisionOutput, InvestigationState } from "@/lib/investigationTypes";
import { ShieldCheck, ShieldAlert, Shield, Clock, HelpCircle } from "lucide-react";

interface VerdictHeaderProps {
  finalDecision?: FinalDecisionOutput;
  decisionPolicy?: DecisionPolicyResult;
  traceState?: InvestigationState;
  degradationReason?: string;
  policyRiskScore?: number;
  totalLatencyMs?: number;
}

export function VerdictHeader({
  finalDecision,
  decisionPolicy,
  traceState,
  degradationReason,
  policyRiskScore,
  totalLatencyMs,
}: VerdictHeaderProps) {
  if (!finalDecision && !decisionPolicy) {
    return (
      <div className="p-8 rounded-xl bg-surface border border-slate-800 text-center">
        <h2 className="text-xl font-serif text-slate-400">Verdict Unavailable</h2>
        <p className="text-slate-500 mt-2 text-sm font-sans">The investigation did not reach a final decision.</p>
      </div>
    );
  }

  const verdict = finalDecision?.verdict;
  const riskScore = finalDecision?.riskScore ?? policyRiskScore ?? 0;
  const confidence = finalDecision?.confidence ?? (decisionPolicy ? decisionPolicy.confidence / 100 : 0);
  const rawVerdict = String(verdict || decisionPolicy?.decision || "").toUpperCase();
  const policyDecision = decisionPolicy?.decision;
  const effectivePolicyRisk = policyRiskScore ?? decisionPolicy?.risk;
  const isIncomplete = traceState === "PARTIAL" || traceState === "DEGRADED";

  let bgColor = "bg-surface";
  let borderColor = "border-slate-800";
  let textColor = "text-slate-200";
  let Icon = Shield;
  let title = "Investigation Complete";
  let subtitle = "";
  let isHumanReview = false;

  const policyIsReview = policyDecision === "HUMAN_REVIEW" || isIncomplete;
  const policyIsScam = policyDecision === "SCAM";
  const policyIsSafe = policyDecision === "SAFE";

  const isHighRisk =
    !policyIsReview &&
    !policyIsSafe &&
    (policyIsScam ||
      rawVerdict === "SCAM" ||
      rawVerdict.includes("HIGH") ||
      rawVerdict.includes("FRAUD") ||
      rawVerdict === "CRITICAL" ||
      (typeof riskScore === "number" && riskScore >= 70));

  const isReview =
    policyIsReview ||
    rawVerdict === "HUMAN_REVIEW" ||
    rawVerdict.includes("REVIEW") ||
    rawVerdict.includes("SUSPICIOUS") ||
    rawVerdict.includes("MEDIUM") ||
    (typeof riskScore === "number" && riskScore >= 35 && riskScore < 70);

  const isSafe =
    !policyIsReview &&
    !policyIsScam &&
    (policyIsSafe ||
      rawVerdict === "SAFE" ||
      rawVerdict.includes("LOW") ||
      (typeof riskScore === "number" && riskScore < 35));

  if (isHighRisk) {
    bgColor = "bg-red-950/20";
    borderColor = "border-red-500/30";
    textColor = "text-red-400";
    Icon = ShieldAlert;
    title = typeof riskScore === "number" && riskScore >= 90 ? "Confirmed Scam" : "High Risk";
    subtitle = "JobShield identified multiple high-risk indicators associated with fraudulent recruitment.";
  } else if (isReview) {
    bgColor = "bg-amber-950/20";
    borderColor = "border-amber-500/40";
    textColor = "text-amber-400";
    Icon = HelpCircle;
    title = "Human Review Required";
    isHumanReview = true;
    subtitle = isIncomplete
      ? "Safety policy escalated this investigation to human review because one or more checks were incomplete or degraded."
      : "This investigation contains conflicting or incomplete evidence and should be reviewed before proceeding.";
  } else if (isSafe) {
    bgColor = "bg-emerald-950/20";
    borderColor = "border-emerald-500/30";
    textColor = "text-emerald-400";
    Icon = ShieldCheck;
    title = "Looks Safe";
    subtitle = "JobShield found no significant indicators of job fraud in this investigation.";
  } else {
    bgColor = "bg-slate-900/60";
    borderColor = "border-slate-700/60";
    textColor = "text-slate-300";
    Icon = Shield;
    title = "Investigation Complete";
    subtitle = "Analysis finished with an evaluated opportunity assessment.";
  }

  return (
    <section 
      aria-label="Investigation Verdict" 
      className={`p-4 sm:p-5 rounded-xl ${bgColor} border ${borderColor} flex flex-col items-center justify-center text-center shadow-md relative overflow-hidden transition-all`}
    >
      <div className="relative z-10 flex flex-col items-center max-w-xl w-full">
        <div className={`p-3 rounded-full ${bgColor} border ${borderColor} mb-2`}>
          <Icon className={`h-7 w-7 ${textColor}`} />
        </div>

        {(policyDecision || traceState) && (
          <div className="flex flex-wrap items-center justify-center gap-2 mb-2 text-[11px] font-mono">
            {policyDecision && (
              <span className="px-2 py-0.5 rounded bg-slate-900/80 border border-slate-700 text-slate-200">
                System Decision: {policyDecision}
              </span>
            )}
            {finalDecision && (
              <span className="px-2 py-0.5 rounded bg-slate-900/60 border border-slate-800 text-slate-300">
                Agent Assessment: {finalDecision.verdict} ({Math.round(finalDecision.riskScore)}/100)
              </span>
            )}
            {traceState && (
              <span className={`px-2 py-0.5 rounded border ${
                isIncomplete
                  ? "bg-amber-500/10 border-amber-500/30 text-amber-300"
                  : "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
              }`}>
                Completeness: {traceState}
              </span>
            )}
          </div>
        )}

        <h2 className={`font-serif text-3xl sm:text-4xl font-normal tracking-tight ${textColor}`}>
          {title}
        </h2>

        {subtitle && (
          <p className="text-slate-400 text-sm sm:text-base font-sans mt-2 max-w-md leading-relaxed">
            {subtitle}
          </p>
        )}

        {isHumanReview && (
          <div className="w-full mt-4 p-3 rounded-md bg-amber-500/10 border border-amber-500/20 text-amber-200 text-xs font-sans text-left space-y-1">
            <span className="font-semibold block">Policy Escalation Notice</span>
            <p>
              {finalDecision && (finalDecision.verdict === "CRITICAL" || finalDecision.verdict === "HIGH_RISK")
                ? `Preliminary agent synthesis flagged ${finalDecision.verdict} (${Math.round(finalDecision.riskScore)}/100 risk), while Decision Policy forced HUMAN_REVIEW due to ${decisionPolicy?.reason || degradationReason || "incomplete checks"}.`
                : "Review the contradiction signals, missing checks, and recruiter verification details below before proceeding."}
            </p>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-center gap-6 sm:gap-10 mt-4 pt-4 border-t border-slate-800/80 w-full max-w-lg">
          <div className="flex flex-col items-center">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              {finalDecision ? "Agent Risk Score" : "Risk Score"}
            </span>
            <div className="font-mono text-2xl font-semibold text-slate-100 tracking-tight">
              {Math.round(riskScore)}<span className="text-sm text-slate-500 font-normal">/100</span>
            </div>
          </div>

          {typeof effectivePolicyRisk === "number" && (
            <>
              <div className="h-8 w-px bg-slate-800" />
              <div className="flex flex-col items-center">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                  Policy Risk Score
                </span>
                <div className="font-mono text-2xl font-semibold text-slate-100 tracking-tight">
                  {Math.round(effectivePolicyRisk)}<span className="text-sm text-slate-500 font-normal">/100</span>
                </div>
              </div>
            </>
          )}

          <div className="h-8 w-px bg-slate-800" />

          <div className="flex flex-col items-center">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              Confidence
            </span>
            <div className="font-mono text-2xl font-semibold text-slate-100 tracking-tight">
              {Math.round((confidence > 1 ? confidence : confidence * 100))}<span className="text-sm text-slate-500 font-normal">%</span>
            </div>
          </div>
        </div>

        {typeof totalLatencyMs === "number" && totalLatencyMs > 0 && (
          <div className="flex flex-wrap items-center justify-center mt-3 pt-3 border-t border-slate-800/50 w-full">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-slate-800/60 text-slate-400 text-xs font-mono border border-slate-800">
              <Clock className="h-3 w-3" />
              {(totalLatencyMs / 1000).toFixed(2)}s
            </span>
          </div>
        )}
      </div>
    </section>
  );
}
