import express from "express";
import request from "supertest";

jest.mock("../src/models/LLMInvocation", () => ({
  LLMInvocation: {
    insertMany: jest.fn().mockResolvedValue([]),
  },
}));

jest.mock("../src/middleware/auth", () => ({
  authMiddleware: jest.fn((_req: any, res: any) => res.status(401).json({ message: "Unauthorized" })),
  requireRole: jest.fn(() => (_req: any, _res: any, next: any) => next()),
}));

import { telemetryRoutes } from "../src/routes/telemetryRoutes";
import { LLMInvocation } from "../src/models/LLMInvocation";

describe("Telemetry Route Auth", () => {
  const app = express();
  app.use(express.json());
  app.use("/api/telemetry", telemetryRoutes);

  const originalTelemetryToken = process.env.TELEMETRY_API_TOKEN;

  afterEach(() => {
    jest.clearAllMocks();
    if (originalTelemetryToken === undefined) {
      delete process.env.TELEMETRY_API_TOKEN;
    } else {
      process.env.TELEMETRY_API_TOKEN = originalTelemetryToken;
    }
  });

  it("rejects unauthenticated requests with 401", async () => {
    process.env.TELEMETRY_API_TOKEN = "secret-service-token";
    const res = await request(app)
      .post("/api/telemetry/llm-invocation")
      .send([{ investigationId: "inv-1", requestId: "req-1", provider: "groq", model: "llama", latencyMs: 10, success: true, pricingVersion: "v1" }]);
    expect(res.status).toBe(401);
  });

  it("accepts requests with valid x-telemetry-token", async () => {
    process.env.TELEMETRY_API_TOKEN = "secret-service-token";
    const res = await request(app)
      .post("/api/telemetry/llm-invocation")
      .set("x-telemetry-token", "secret-service-token")
      .send([{ investigationId: "inv-1", requestId: "req-1", provider: "groq", model: "llama", latencyMs: 10, success: true, pricingVersion: "v1" }]);

    expect(res.status).toBe(202);
    expect(res.body.accepted).toBe(true);
    expect(LLMInvocation.insertMany).toHaveBeenCalledTimes(1);
  });

  it("rejects wrong service token with 401", async () => {
    process.env.TELEMETRY_API_TOKEN = "secret-service-token";
    const res = await request(app)
      .post("/api/telemetry/llm-invocation")
      .set("x-telemetry-token", "wrong-token")
      .send([]);

    expect(res.status).toBe(401);
  });
});
