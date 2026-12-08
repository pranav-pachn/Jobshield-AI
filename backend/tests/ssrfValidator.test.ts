import { AxiosRequestConfig, AxiosResponse } from "axios";
import {
  createPinnedLookup,
  isPrivateIPv4,
  isPrivateIPv6,
  safeHttpGet,
  SSRFBlockedError,
  validateUrlForSSRF,
} from "../src/utils/ssrfValidator";

describe("SSRF Validator & Outbound Request Pinning", () => {
  it("blocks localhost and loopback IPv4 addresses", async () => {
    expect((await validateUrlForSSRF("http://localhost:3000/internal")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://localhost./internal")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://127.0.0.1:8000/api")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://127.0.1.1")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://0.0.0.0/")).isSafe).toBe(false);
  });

  it("blocks AWS/GCP cloud metadata and private RFC 1918 / CGNAT IPv4 subnets", async () => {
    const metadata = await validateUrlForSSRF("http://169.254.169.254/latest/meta-data/");
    expect(metadata.isSafe).toBe(false);
    expect(metadata.reason).toMatch(/internal|prohibited|private|blocked/i);

    expect((await validateUrlForSSRF("http://metadata.google.internal/")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://10.0.0.1/admin")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://192.168.1.100/router")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://172.16.0.5:5000")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("http://100.64.0.1/")).isSafe).toBe(false);
    expect(isPrivateIPv4("224.0.0.1")).toBe(true);
    expect(isPrivateIPv4("93.184.216.34")).toBe(false);
  });

  it("blocks private, loopback, ULA, link-local, NAT64, and IPv4-mapped IPv6 literals", async () => {
    const blockedIPv6Urls = [
      "http://[::1]:8080/admin",
      "http://[0:0:0:0:0:0:0:1]/",
      "http://[::]/",
      "http://[::ffff:127.0.0.1]/",
      "http://[::ffff:7f00:1]/",
      "http://[::ffff:169.254.169.254]/latest/meta-data/",
      "http://[::ffff:10.0.0.1]/",
      "http://[fc00::1]/",
      "http://[fd12:3456:789a::1]/",
      "http://[fe80::1]/",
      "http://[ff02::1]/",
      "http://[2001:db8::1]/",
      "http://[64:ff9b::127.0.0.1]/",
      "http://[2002:7f00:1::1]/",
    ];

    for (const url of blockedIPv6Urls) {
      const res = await validateUrlForSSRF(url);
      expect(res.isSafe).toBe(false);
    }

    expect(isPrivateIPv6("2606:4700:4700::1111")).toBe(false);
    const publicV6 = await validateUrlForSSRF("https://[2606:4700:4700::1111]/jobs");
    expect(publicV6.isSafe).toBe(true);
    expect(publicV6.resolvedIp).toBe("2606:4700:4700::1111");
  });

  it("blocks non-HTTP protocols and embedded URL credentials", async () => {
    expect((await validateUrlForSSRF("file:///etc/passwd")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("ftp://ftp.example.com/test")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("gopher://example.com")).isSafe).toBe(false);
    expect((await validateUrlForSSRF("https://user:pass@example.com/jobs")).isSafe).toBe(false);
  });

  it("rejects domains when any DNS record resolves to a private IPv4 or IPv6 address", async () => {
    const mixedDns = jest.fn(async () => [
      { address: "93.184.216.34", family: 4 as const },
      { address: "::1", family: 6 as const },
    ]);

    const res = await validateUrlForSSRF("https://dualstack.example.com/jobs", {
      dnsLookup: mixedDns,
    });
    expect(res.isSafe).toBe(false);
    expect(res.reason).toMatch(/prohibited internal IPv6/i);
  });

  it("blocks unsafe redirect hops (IPv4, IPv6, metadata, non-HTTP) before connecting", async () => {
    const publicDns = jest.fn(async (hostname: string) => {
      if (hostname === "safe.example.com") {
        return [{ address: "93.184.216.34", family: 4 as const }];
      }
      if (hostname === "rebound-target.example.com") {
        return [{ address: "192.168.1.50", family: 4 as const }];
      }
      return [{ address: "93.184.216.35", family: 4 as const }];
    });

    const unsafeTargets = [
      "http://127.0.0.1/admin",
      "http://[::1]:8080/internal",
      "http://169.254.169.254/latest/meta-data/",
      "https://rebound-target.example.com/secret",
      "file:///etc/passwd",
    ];

    for (const target of unsafeTargets) {
      const requestFn = jest.fn(async () => ({
        status: 302,
        headers: { location: target },
        data: "",
      })) as unknown as <T>(url: string, cfg: AxiosRequestConfig) => Promise<AxiosResponse<T>>;

      await expect(
        safeHttpGet("https://safe.example.com/posting", {
          dnsLookup: publicDns,
          requestFn,
        })
      ).rejects.toThrow(SSRFBlockedError);

      // Must stop after hop 0 redirect response and never initiate a connection to the unsafe target
      expect(requestFn).toHaveBeenCalledTimes(1);
    }
  });

  it("follows safe multi-hop redirects and caps excessive redirect chains", async () => {
    const dnsLookup = jest.fn(async () => [{ address: "93.184.216.34", family: 4 as const }]);

    const requestFn = jest.fn(async (url: string) => {
      if (url === "https://jobs.example.com/start") {
        return { status: 302, headers: { location: "/step-2" }, data: "" };
      }
      if (url === "https://jobs.example.com/step-2") {
        return { status: 200, headers: { "content-type": "text/html" }, data: "<html>ok</html>" };
      }
      throw new Error(`Unexpected URL: ${url}`);
    }) as unknown as <T>(url: string, cfg: AxiosRequestConfig) => Promise<AxiosResponse<T>>;

    const { response, finalUrl } = await safeHttpGet("https://jobs.example.com/start", {
      dnsLookup,
      requestFn,
      maxRedirects: 3,
    });

    expect(response.status).toBe(200);
    expect(finalUrl).toBe("https://jobs.example.com/step-2");
    expect(requestFn).toHaveBeenCalledTimes(2);
    expect((requestFn as jest.Mock).mock.calls[0][1].maxRedirects).toBe(0);

    const loopRequestFn = jest.fn(async () => ({
      status: 302,
      headers: { location: "https://jobs.example.com/loop" },
      data: "",
    })) as unknown as <T>(url: string, cfg: AxiosRequestConfig) => Promise<AxiosResponse<T>>;

    await expect(
      safeHttpGet("https://jobs.example.com/loop", {
        dnsLookup,
        requestFn: loopRequestFn,
        maxRedirects: 2,
      })
    ).rejects.toThrow(/maximum redirect limit/i);
  });

  it("pins the validated IP at connection time to defeat DNS rebinding", async () => {
    let lookupCount = 0;
    const rebindingDns = jest.fn(async () => {
      lookupCount++;
      if (lookupCount === 1) {
        return [{ address: "93.184.216.34", family: 4 as const }];
      }
      // Attacker TTL=0 rebinding flip on any subsequent DNS resolution
      return [{ address: "127.0.0.1", family: 4 as const }];
    });

    const observedAddresses: string[] = [];
    const requestFn = jest.fn(async (_url: string, cfg: AxiosRequestConfig) => {
      const httpsAgent = cfg.httpsAgent as any;
      const lookup = httpsAgent?.options?.lookup;
      expect(typeof lookup).toBe("function");

      // Simulate Node http/https invoking custom lookup with { all: true } and single mode
      await new Promise<void>((resolve, reject) => {
        lookup("rebind.example.com", { all: true }, (err: Error | null, addrs: any[]) => {
          if (err) return reject(err);
          observedAddresses.push(addrs[0].address);
          resolve();
        });
      });

      await new Promise<void>((resolve, reject) => {
        lookup("rebind.example.com", {}, (err: Error | null, addr: string, fam: number) => {
          if (err) return reject(err);
          expect(fam).toBe(4);
          observedAddresses.push(addr);
          resolve();
        });
      });

      return { status: 200, headers: {}, data: "<html>safe</html>" };
    }) as unknown as <T>(url: string, cfg: AxiosRequestConfig) => Promise<AxiosResponse<T>>;

    await safeHttpGet("https://rebind.example.com/job", {
      dnsLookup: rebindingDns,
      requestFn,
    });

    // DNS was resolved exactly once; socket connection stayed pinned to the validated public IP
    expect(rebindingDns).toHaveBeenCalledTimes(1);
    expect(observedAddresses).toEqual(["93.184.216.34", "93.184.216.34"]);
  });

  it("rejects mismatched hostnames or private IPs inside createPinnedLookup", (done) => {
    const lookup = createPinnedLookup("trusted.example.com", [{ address: "93.184.216.34", family: 4 }]);
    lookup("evil.example.com", {}, (err) => {
      expect(err).toBeInstanceOf(SSRFBlockedError);
      done();
    });
  });
});
