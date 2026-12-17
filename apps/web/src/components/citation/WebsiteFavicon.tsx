"use client";

import React, { useEffect, useMemo, useState } from "react";

import { cn } from "@/lib/utils";

function hashText(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  }
  return h >>> 0;
}

function extractHostname(urlOrHost: string | undefined): string | null {
  const raw = (urlOrHost || "").trim();
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.hostname || null;
    }
    return null;
  } catch {
    if (!/\s/.test(raw) && !raw.includes("/") && raw.includes(".")) {
      return raw.replace(/:\d+$/, "") || null;
    }
    return null;
  }
}

function isHttpUrl(url: string | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function buildFaviconCandidates(urlOrHost: string | undefined, explicitFavicon?: string): string[] {
  const out: string[] = [];
  const pushUnique = (candidate: string | undefined) => {
    if (!candidate) return;
    if (!out.includes(candidate)) out.push(candidate);
  };

  if (isHttpUrl(explicitFavicon)) {
    pushUnique(explicitFavicon.trim());
  }
  const hostname = extractHostname(urlOrHost);
  if (hostname) {
    const encoded = encodeURIComponent(hostname);
    pushUnique(`https://www.google.com/s2/favicons?domain=${encoded}&sz=64`);
    pushUnique(`https://icons.duckduckgo.com/ip3/${encoded}.ico`);
    pushUnique(`https://${hostname}/favicon.ico`);
  }
  return out;
}

function fallbackSiteName(urlOrHost: string | undefined): string {
  const host = (extractHostname(urlOrHost) || urlOrHost || "web").replace(/^www\./, "");
  const parts = host.split(".");
  return (parts.length > 1 ? parts[parts.length - 2] : parts[0]) || host;
}

export function WebsiteFavicon({
  url,
  host,
  favicon,
  size = 14,
  className,
}: {
  url?: string;
  host?: string;
  favicon?: string;
  size?: number;
  className?: string;
}) {
  const candidates = useMemo(() => buildFaviconCandidates(url || host, favicon), [url, host, favicon]);
  const candidateKey = candidates.join("|");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    setAttempt(0);
  }, [candidateKey]);

  if (attempt < candidates.length) {
    return (
      <span
        aria-hidden
        data-slot="website-favicon"
        className={cn(
          "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-white/90 dark:bg-neutral-800",
          className,
        )}
        style={{ width: size, height: size }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={candidates[attempt]}
          alt=""
          width={size}
          height={size}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          draggable={false}
          onError={() => setAttempt((prev) => prev + 1)}
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth === 0) setAttempt((prev) => prev + 1);
          }}
          className="size-full object-cover"
        />
      </span>
    );
  }

  const name = fallbackSiteName(url || host);
  const hue = hashText(name) % 360;
  return (
    <span
      aria-hidden
      data-slot="website-favicon-fallback"
      className={cn(
        "flex shrink-0 items-center justify-center overflow-hidden rounded-full font-bold uppercase leading-none text-white",
        className,
      )}
      style={{
        width: size,
        height: size,
        fontSize: Math.max(8, Math.round(size * 0.52)),
        background: `linear-gradient(135deg, oklch(0.72 0.15 ${hue}), oklch(0.58 0.17 ${(hue + 30) % 360}))`,
      }}
    >
      {name.charAt(0)}
    </span>
  );
}
