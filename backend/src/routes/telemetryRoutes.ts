import crypto from "crypto";
import { Router, Request, Response, NextFunction } from "express";
import { LLMInvocation } from "../models/LLMInvocation";
import { logger } from "../utils/logger";
import { authMiddleware } from "../middleware/authMiddleware";

const router = Router();

function safeTokenEquals(a: string, b: string): boolean {
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

/**
 * Accepts either a configured internal service token (x-telemetry-token / Bearer)
 * from ai-service or a standard authenticated user JWT via authMiddleware.
 */
async function telemetryAuthMiddleware(req: Request, res: Response, next: NextFunction) {
  const configuredToken = (
    process.env.TELEMETRY_API_TOKEN ||
    process.env.INTERNAL_SERVICE_TOKEN ||
    ""
  ).trim();

  if (configuredToken) {
    const headerToken = typeof req.headers["x-telemetry-token"] === "string"
      ? req.headers["x-telemetry-token"].trim()
      : "";
    const bearerHeader = typeof req.headers.authorization === "string"
      ? req.headers.authorization.trim()
      : "";
    const bearerToken = bearerHeader.toLowerCase().startsWith("bearer ")
      ? bearerHeader.slice(7).trim()
      : "";

    const provided = headerToken || bearerToken;
    if (provided && safeTokenEquals(provided, configuredToken)) {
      return next();
    }
  }

  return authMiddleware(req, res, next);
}

router.use(telemetryAuthMiddleware);

// POST /api/telemetry/llm-invocation
// High-throughput fire-and-forget telemetry endpoint
router.post("/llm-invocation", async (req: Request, res: Response) => {
  try {
    const invocations = Array.isArray(req.body) ? req.body : [req.body];
    
    // We don't await this so we can immediately return 202 Accepted
    // This ensures telemetry ingestion is non-blocking for the AI service.
    LLMInvocation.insertMany(invocations).catch(error => {
      logger.error("Failed to insert async LLM invocations:", error);
    });

    res.status(202).json({ accepted: true, count: invocations.length });
  } catch (error) {
    logger.error("Error processing LLM telemetry payload:", error);
    res.status(500).json({ error: "Failed to process telemetry payload" });
  }
});

export const telemetryRoutes = router;
