"use client";

import {
  Activity,
  Database,
  ExternalLink,
  Layers,
  RefreshCw,
  Server,
  ShieldCheck,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useSystemHealth } from "@/features/health/use-system-health";
import { getApiBaseUrl } from "@/lib/api-client";
import { useSessionStore } from "@/stores/session-store";
import type { IndicLocale } from "@/types/api";

const SUPPORTED_LOCALES: { code: IndicLocale; label: string }[] = [
  { code: "en-IN", label: "English (IN)" },
  { code: "hi-IN", label: "हिन्दी" },
  { code: "ta-IN", label: "தமிழ்" },
  { code: "te-IN", label: "తెలుగు" },
  { code: "bn-IN", label: "বাংলা" },
  { code: "mr-IN", label: "मराठी" },
  { code: "kn-IN", label: "ಕನ್ನಡ" },
];

function statusVariant(
  value: string | undefined
): "success" | "warning" | "destructive" | "secondary" {
  if (value === "ready" || value === "healthy") return "success";
  if (value === "degraded") return "warning";
  if (value === "unhealthy") return "destructive";
  return "secondary";
}

export function SystemHealthDashboard() {
  const { data, isLoading, isFetching, error, refetch } = useSystemHealth();
  const { locale, setLocale } = useSessionStore();
  const apiBaseUrl = getApiBaseUrl();

  const pg = data?.dependencies.postgresql;
  const redis = data?.dependencies.redis;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">MVP Foundation</Badge>
            <Badge variant="secondary">Modular Monolith (8 Modules)</Badge>
            <Badge variant="secondary">AWS Mumbai (ap-south-1)</Badge>
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight sm:text-3xl">
            Autonomous Agentic Commerce Platform
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Live infrastructure readiness, module boundaries, and OpenAPI
            contracts for India conversational commerce.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              void refetch();
            }}
            disabled={isFetching}
          >
            <RefreshCw
              className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`}
            />
            Refresh Health
          </Button>
          <a
            href={`${apiBaseUrl}/docs`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground shadow hover:bg-primary/90"
          >
            OpenAPI Docs
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm font-medium">
            Active Indic Locale (Zustand Session Store)
          </CardTitle>
          <CardDescription>
            Client-side session state prepared for the Omnichannel Gateway &
            Indic Multimodal Pipeline.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          {SUPPORTED_LOCALES.map((item) => (
            <Button
              key={item.code}
              type="button"
              size="sm"
              variant={locale === item.code ? "default" : "outline"}
              onClick={() => setLocale(item.code)}
            >
              {item.label}
            </Button>
          ))}
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-3">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">FastAPI Backend</CardTitle>
            <Server className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Badge
                variant={
                  error
                    ? "destructive"
                    : statusVariant(data?.status)
                }
              >
                {isLoading
                  ? "Checking..."
                  : error
                    ? "Unreachable"
                    : data?.status ?? "unknown"}
              </Badge>
              {data ? (
                <span className="text-xs text-muted-foreground">
                  v{data.version} · {data.environment}
                </span>
              ) : null}
            </div>
            <p className="text-xs text-muted-foreground">
              Endpoint: <code>{apiBaseUrl}/health</code>
            </p>
            {error ? (
              <p className="text-xs text-red-600">{error.message}</p>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">
              PostgreSQL + pgvector
            </CardTitle>
            <Database className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Badge variant={statusVariant(pg?.status)}>
                {pg?.status ?? (isLoading ? "Checking..." : "Unavailable")}
              </Badge>
              {pg ? (
                <span className="text-xs text-muted-foreground">
                  {pg.latency_ms} ms
                </span>
              ) : null}
            </div>
            <p className="text-xs text-muted-foreground">
              pgvector:{" "}
              {pg?.pgvector_enabled
                ? `enabled (v${pg.pgvector_version})`
                : "not verified"}
            </p>
            <p className="text-xs text-muted-foreground">
              Schemas: {pg?.schemas.length ? pg.schemas.join(", ") : "none"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-sm font-medium">
              Redis Session & Cache
            </CardTitle>
            <Activity className="h-4 w-4 text-muted-foreground" />
          </CardHeader>
          <CardContent className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Badge variant={statusVariant(redis?.status)}>
                {redis?.status ?? (isLoading ? "Checking..." : "Unavailable")}
              </Badge>
              {redis ? (
                <span className="text-xs text-muted-foreground">
                  {redis.latency_ms} ms
                </span>
              ) : null}
            </div>
            <p className="text-xs text-muted-foreground">
              Namespace: <code>{redis?.key_prefix ?? "agentic_commerce"}</code>
            </p>
          </CardContent>
        </Card>
      </div>

      <section className="space-y-3">
        <div className="flex items-center gap-2">
          <Layers className="h-5 w-5 text-primary" />
          <h2 className="text-lg font-semibold">
            Modular Monolith Domain Registry ({data?.module_count ?? 8} Modules)
          </h2>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          {(data?.modules ?? []).map((mod) => (
            <Card key={mod.module_id}>
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-base">
                    {mod.number}. {mod.name}
                  </CardTitle>
                  <Badge variant="outline">{mod.stage}</Badge>
                </div>
                <CardDescription className="flex flex-wrap gap-2 pt-1 text-xs">
                  <span>
                    API: <code>{mod.api_prefix}</code>
                  </span>
                  <span>
                    Schema: <code>{mod.database_schema ?? "stateless"}</code>
                  </span>
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs text-muted-foreground">
                <p>{mod.responsibility}</p>
                <div className="flex items-center gap-1.5 text-foreground/80">
                  <ShieldCheck className="h-3.5 w-3.5 text-primary" />
                  <span>
                    Future microservice target:{" "}
                    <code>{mod.extraction_target}</code>
                  </span>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>
    </div>
  );
}
