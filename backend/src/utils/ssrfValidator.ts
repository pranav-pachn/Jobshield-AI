import axios, { AxiosRequestConfig, AxiosResponse } from "axios";
import dns from "dns";
import http from "http";
import https from "https";
import net from "net";
import { logger } from "./logger";

export interface ResolvedAddress {
  address: string;
  family: 4 | 6;
}

export type DnsLookupFn = (
  hostname: string,
  options: { all: true }
) => Promise<dns.LookupAddress[]>;

export interface SSRFValidationOptions {
  dnsLookup?: DnsLookupFn;
}

export interface SSRFValidationResult {
  isSafe: boolean;
  reason?: string;
  resolvedIp?: string;
  resolvedFamily?: 4 | 6;
  resolvedRecords?: ResolvedAddress[];
  hostname?: string;
  sanitizedUrl?: string;
}

export interface SafeHttpGetOptions extends AxiosRequestConfig {
  maxRedirects?: number;
  dnsLookup?: DnsLookupFn;
  requestFn?: <T = any>(
    url: string,
    config: AxiosRequestConfig
  ) => Promise<AxiosResponse<T>>;
}

export class SSRFBlockedError extends Error {
  public readonly url: string;
  constructor(message: string, url: string) {
    super(message);
    this.name = "SSRFBlockedError";
    this.url = url;
  }
}

function normalizeHostname(hostname: string): string {
  return hostname
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .split("%")[0]
    .replace(/\.+$/, "");
}

/**
 * Checks whether an IPv4 address is in a private, loopback, or reserved range.
 */
export function isPrivateIPv4(ip: string): boolean {
  const parts = ip.split(".");
  if (parts.length !== 4 || parts.some((p) => !/^\d+$/.test(p))) {
    return true;
  }

  const nums = parts.map((p) => Number(p));
  if (nums.some((p) => Number.isNaN(p) || p < 0 || p > 255)) {
    return true;
  }

  const [a, b, c] = nums;

  // 0.0.0.0/8 (Current network)
  if (a === 0) return true;
  // 10.0.0.0/8 (RFC 1918 private)
  if (a === 10) return true;
  // 100.64.0.0/10 (Carrier-grade NAT)
  if (a === 100 && b >= 64 && b <= 127) return true;
  // 127.0.0.0/8 (Loopback)
  if (a === 127) return true;
  // 169.254.0.0/16 (Link-local / AWS & GCP cloud metadata)
  if (a === 169 && b === 254) return true;
  // 172.16.0.0/12 (RFC 1918 private)
  if (a === 172 && b >= 16 && b <= 31) return true;
  // 192.0.0.0/24 (IETF protocol assignments)
  if (a === 192 && b === 0 && c === 0) return true;
  // 192.0.2.0/24 (TEST-NET-1)
  if (a === 192 && b === 0 && c === 2) return true;
  // 192.88.99.0/24 (6to4 Relay Anycast)
  if (a === 192 && b === 88 && c === 99) return true;
  // 192.168.0.0/16 (RFC 1918 private)
  if (a === 192 && b === 168) return true;
  // 198.18.0.0/15 (Benchmarking)
  if (a === 198 && (b === 18 || b === 19)) return true;
  // 198.51.100.0/24 (TEST-NET-2)
  if (a === 198 && b === 51 && c === 100) return true;
  // 203.0.113.0/24 (TEST-NET-3)
  if (a === 203 && b === 0 && c === 113) return true;
  // 224.0.0.0/4 (Multicast) and 240.0.0.0/4 (Reserved)
  if (a >= 224) return true;

  return false;
}

function parseIPv6Groups(ip: string): number[] | null {
  const clean = normalizeHostname(ip);
  if (!net.isIPv6(clean)) {
    return null;
  }

  let working = clean;
  const lastColon = working.lastIndexOf(":");
  const maybeV4 = working.slice(lastColon + 1);

  if (maybeV4.includes(".") && net.isIPv4(maybeV4)) {
    const octets = maybeV4.split(".").map((n) => Number(n));
    const high = ((octets[0] << 8) | octets[1]).toString(16);
    const low = ((octets[2] << 8) | octets[3]).toString(16);
    working = `${working.slice(0, lastColon + 1)}${high}:${low}`;
  }

  const halves = working.split("::");
  if (halves.length > 2) {
    return null;
  }

  const left = halves[0] ? halves[0].split(":").filter(Boolean) : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(":").filter(Boolean) : [];
  const missing = 8 - (left.length + right.length);

  if ((halves.length === 1 && left.length !== 8) || (halves.length === 2 && missing < 0)) {
    return null;
  }

  const fullStrings = halves.length === 2
    ? [...left, ...Array<string>(missing).fill("0"), ...right]
    : left;

  if (fullStrings.length !== 8) {
    return null;
  }

  return fullStrings.map((part) => parseInt(part, 16));
}

function groupsToIPv4(highGroup: number, lowGroup: number): string {
  return [
    (highGroup >> 8) & 0xff,
    highGroup & 0xff,
    (lowGroup >> 8) & 0xff,
    lowGroup & 0xff,
  ].join(".");
}

/**
 * Checks whether an IPv6 address is in a private, loopback, embedded-private, or reserved range.
 */
export function isPrivateIPv6(ip: string): boolean {
  const groups = parseIPv6Groups(ip);
  if (!groups) {
    return true; // Fail closed on unparseable IPv6
  }

  const [g0, g1, g2, g3, g4, g5, g6, g7] = groups;

  // :: (Unspecified) and ::1 (Loopback)
  if (g0 === 0 && g1 === 0 && g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0) {
    if (g6 === 0 && (g7 === 0 || g7 === 1)) {
      return true;
    }
    // Deprecated IPv4-compatible IPv6 ::w.x.y.z
    return isPrivateIPv4(groupsToIPv4(g6, g7));
  }

  // ::ffff:0:0/96 (IPv4-mapped IPv6, covers both ::ffff:127.0.0.1 and ::ffff:7f00:1)
  if (g0 === 0 && g1 === 0 && g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0xffff) {
    return isPrivateIPv4(groupsToIPv4(g6, g7));
  }

  // 64:ff9b::/96 (NAT64 well-known) and 64:ff9b:1::/48 (NAT64 local-use)
  if (g0 === 0x0064 && g1 === 0xff9b) {
    if (g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0) {
      return isPrivateIPv4(groupsToIPv4(g6, g7));
    }
    if (g2 === 1) {
      return true;
    }
  }

  // 100::/64 (Discard-only)
  if (g0 === 0x0100 && g1 === 0 && g2 === 0 && g3 === 0) {
    return true;
  }

  // 2001::/32 (Teredo tunneling) & 2001:db8::/32 (Documentation)
  if (g0 === 0x2001 && (g1 === 0 || g1 === 0x0db8)) {
    return true;
  }

  // 2002::/16 (6to4 embeds IPv4 in groups 1 and 2)
  if (g0 === 0x2002) {
    return isPrivateIPv4(groupsToIPv4(g1, g2));
  }

  // fc00::/7 (Unique local addresses)
  if ((g0 & 0xfe00) === 0xfc00) {
    return true;
  }

  // fe80::/10 (Link-local) and fec0::/10 (Deprecated site-local)
  if ((g0 & 0xffc0) === 0xfe80 || (g0 & 0xffc0) === 0xfec0) {
    return true;
  }

  // ff00::/8 (Multicast)
  if ((g0 & 0xff00) === 0xff00) {
    return true;
  }

  return false;
}

export function isBlockedIP(ip: string, family?: number): boolean {
  const clean = normalizeHostname(ip);
  if (family === 4 || net.isIPv4(clean)) {
    return isPrivateIPv4(clean);
  }
  if (family === 6 || net.isIPv6(clean)) {
    return isPrivateIPv6(clean);
  }
  return true;
}

const DEFAULT_DNS_LOOKUP: DnsLookupFn = (hostname, opts) =>
  dns.promises.lookup(hostname, opts);

/**
 * Validates a target URL against SSRF vulnerabilities:
 * - Checks protocols (strictly http/https) and rejects embedded URL credentials
 * - Checks domain blacklist (localhost, internal, cloud metadata)
 * - Normalizes IPv6 brackets/mapped addresses and blocks private/reserved IPv4/IPv6 ranges
 * - Resolves DNS and checks every returned A/AAAA record against private/reserved ranges
 */
export async function validateUrlForSSRF(
  rawUrl: string,
  options: SSRFValidationOptions = {}
): Promise<SSRFValidationResult> {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { isSafe: false, reason: "URL cannot be empty" };
  }

  let parsed: URL;
  try {
    if (trimmed.includes("://")) {
      parsed = new URL(trimmed);
    } else {
      parsed = new URL(`https://${trimmed}`);
    }
  } catch {
    return { isSafe: false, reason: "Malformed URL" };
  }

  // 1. Restrict protocols strictly to HTTP and HTTPS
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return {
      isSafe: false,
      reason: `Disallowed protocol: ${parsed.protocol}. Only HTTP and HTTPS are permitted.`,
    };
  }

  // Reject embedded URL credentials (commonly abused in URL parser confusion)
  if (parsed.username || parsed.password) {
    return { isSafe: false, reason: "URLs with embedded credentials are prohibited." };
  }

  const cleanHost = normalizeHostname(parsed.hostname);
  if (!cleanHost) {
    return { isSafe: false, reason: "Missing hostname" };
  }

  // 2. Reject internal, loopback, and cloud metadata hostnames
  if (
    cleanHost === "localhost" ||
    cleanHost.endsWith(".localhost") ||
    cleanHost.endsWith(".local") ||
    cleanHost.endsWith(".internal") ||
    cleanHost.endsWith(".arpa") ||
    cleanHost === "metadata.google.internal" ||
    cleanHost === "metadata.goog" ||
    cleanHost === "169.254.169.254"
  ) {
    return {
      isSafe: false,
      reason: "Access to internal, loopback, or metadata endpoints is prohibited.",
    };
  }

  // 3. If hostname is directly an IPv4 or IPv6 literal, validate immediately
  if (net.isIPv4(cleanHost)) {
    if (isPrivateIPv4(cleanHost)) {
      return { isSafe: false, reason: `Private or reserved IP address blocked: ${cleanHost}` };
    }
    return {
      isSafe: true,
      hostname: cleanHost,
      resolvedIp: cleanHost,
      resolvedFamily: 4,
      resolvedRecords: [{ address: cleanHost, family: 4 }],
      sanitizedUrl: parsed.toString(),
    };
  }

  if (net.isIPv6(cleanHost)) {
    if (isPrivateIPv6(cleanHost)) {
      return { isSafe: false, reason: `Private or reserved IPv6 address blocked: ${cleanHost}` };
    }
    return {
      isSafe: true,
      hostname: cleanHost,
      resolvedIp: cleanHost,
      resolvedFamily: 6,
      resolvedRecords: [{ address: cleanHost, family: 6 }],
      sanitizedUrl: parsed.toString(),
    };
  }

  // 4. DNS resolution validation across all A/AAAA records
  const dnsLookup = options.dnsLookup || DEFAULT_DNS_LOOKUP;
  try {
    const lookupResults = await dnsLookup(cleanHost, { all: true });

    if (!lookupResults || lookupResults.length === 0) {
      return { isSafe: false, reason: `Domain could not be resolved: ${cleanHost}` };
    }

    const validatedRecords: ResolvedAddress[] = [];
    for (const record of lookupResults) {
      const { address, family } = record;
      if (family === 4 && isPrivateIPv4(address)) {
        logger.warn("[SSRF_VALIDATOR] Blocked DNS resolution to private IPv4", {
          hostname: cleanHost,
          address,
        });
        return {
          isSafe: false,
          reason: `Domain resolves to a prohibited internal IP address: ${address}`,
        };
      }
      if (family === 6 && isPrivateIPv6(address)) {
        logger.warn("[SSRF_VALIDATOR] Blocked DNS resolution to private IPv6", {
          hostname: cleanHost,
          address,
        });
        return {
          isSafe: false,
          reason: `Domain resolves to a prohibited internal IPv6 address: ${address}`,
        };
      }
      if (family !== 4 && family !== 6) {
        return {
          isSafe: false,
          reason: `Unsupported resolved address family: ${String(family)}`,
        };
      }
      validatedRecords.push({ address, family });
    }

    return {
      isSafe: true,
      hostname: cleanHost,
      resolvedIp: validatedRecords[0].address,
      resolvedFamily: validatedRecords[0].family,
      resolvedRecords: validatedRecords,
      sanitizedUrl: parsed.toString(),
    };
  } catch (error: any) {
    logger.warn("[SSRF_VALIDATOR] DNS resolution failed", {
      hostname: cleanHost,
      error: error?.message,
    });
    return { isSafe: false, reason: `DNS resolution failed: ${error?.message || "Unknown error"}` };
  }
}

/**
 * Builds a Node socket lookup function pinned to previously validated IP addresses.
 * Prevents DNS rebinding between URL validation and TCP connection time while preserving TLS SNI.
 */
export function createPinnedLookup(
  expectedHostname: string,
  resolvedRecords: ResolvedAddress[]
): net.LookupFunction {
  const expected = normalizeHostname(expectedHostname);

  return (hostname: string, options: any, callback: any) => {
    const cb = typeof options === "function" ? options : callback;
    const opts = typeof options === "function" ? {} : options || {};
    const requested = normalizeHostname(hostname);

    if (requested !== expected) {
      cb(new SSRFBlockedError(`Unexpected hostname lookup blocked: ${requested}`, requested));
      return;
    }

    let candidates = resolvedRecords;
    if (opts.family === 4 || opts.family === 6) {
      candidates = resolvedRecords.filter((r) => r.family === opts.family);
    }

    if (candidates.length === 0) {
      cb(new SSRFBlockedError(`No pinned ${opts.family ? `IPv${opts.family} ` : ""}address for ${expected}`, expected));
      return;
    }

    for (const rec of candidates) {
      if (isBlockedIP(rec.address, rec.family)) {
        cb(new SSRFBlockedError(`Blocked private/reserved IP at connection time: ${rec.address}`, expected));
        return;
      }
    }

    if (opts.all) {
      cb(null, candidates.map((r) => ({ address: r.address, family: r.family })));
      return;
    }

    cb(null, candidates[0].address, candidates[0].family);
  };
}

/**
 * Executes an HTTP/HTTPS GET request with connection-time IP pinning and per-hop redirect validation.
 * Eliminates DNS-rebinding TOCTOU windows and prevents redirects to internal/reserved destinations.
 */
export async function safeHttpGet<T = any>(
  rawUrl: string,
  options: SafeHttpGetOptions = {}
): Promise<{ response: AxiosResponse<T>; finalUrl: string }> {
  const {
    maxRedirects = 5,
    dnsLookup,
    requestFn,
    ...axiosConfig
  } = options;

  let currentUrl = rawUrl;
  const requester = requestFn || ((url: string, cfg: AxiosRequestConfig) => axios.get<T>(url, cfg));

  for (let hop = 0; hop <= maxRedirects; hop++) {
    const validation = await validateUrlForSSRF(currentUrl, { dnsLookup });
    if (!validation.isSafe || !validation.sanitizedUrl || !validation.hostname || !validation.resolvedRecords) {
      throw new SSRFBlockedError(
        validation.reason || "URL blocked by SSRF validator",
        currentUrl
      );
    }

    const pinnedLookup = createPinnedLookup(validation.hostname, validation.resolvedRecords);
    const httpAgent = new http.Agent({ lookup: pinnedLookup, keepAlive: false });
    const httpsAgent = new https.Agent({ lookup: pinnedLookup, keepAlive: false });

    let response: AxiosResponse<T>;
    try {
      response = await requester(validation.sanitizedUrl, {
        ...axiosConfig,
        maxRedirects: 0,
        httpAgent,
        httpsAgent,
        validateStatus: (status) => status >= 200 && status < 400,
      });
    } finally {
      httpAgent.destroy();
      httpsAgent.destroy();
    }

    // Defense-in-depth: verify connected peer IP if exposed by Node socket
    const remoteAddress = (response as any)?.request?.res?.socket?.remoteAddress;
    if (typeof remoteAddress === "string" && isBlockedIP(remoteAddress)) {
      throw new SSRFBlockedError(
        `Connection established to prohibited address ${remoteAddress}`,
        validation.sanitizedUrl
      );
    }

    if (response.status >= 300 && response.status < 400) {
      const rawLocation = response.headers?.location;
      const locationHeader = Array.isArray(rawLocation) ? rawLocation[0] : rawLocation;
      if (!locationHeader) {
        throw new Error(`Redirect response (${response.status}) missing Location header`);
      }
      if (hop >= maxRedirects) {
        throw new Error(`Exceeded maximum redirect limit (${maxRedirects})`);
      }

      let nextUrl: string;
      try {
        nextUrl = new URL(locationHeader, validation.sanitizedUrl).toString();
      } catch {
        throw new SSRFBlockedError(`Malformed redirect Location header: ${locationHeader}`, validation.sanitizedUrl);
      }

      currentUrl = nextUrl;
      continue;
    }

    return { response, finalUrl: validation.sanitizedUrl };
  }

  throw new Error(`Exceeded maximum redirect limit (${maxRedirects})`);
}
