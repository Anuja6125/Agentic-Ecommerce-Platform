"use client";

import { useQuery } from "@tanstack/react-query";

import { fetchSystemHealth } from "@/features/health/api";

export function useSystemHealth() {
  return useQuery({
    queryKey: ["system-health"],
    queryFn: fetchSystemHealth,
    refetchInterval: 30_000,
  });
}
