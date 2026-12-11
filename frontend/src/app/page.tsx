import { CommerceWorkspaceShell } from "@/features/commerce/commerce-workspace-shell";
import { SystemHealthDashboard } from "@/features/health/system-health-dashboard";

export default function HomePage() {
  return (
    <main className="mx-auto max-w-6xl space-y-8 px-4 py-8 sm:px-6 lg:px-8">
      <SystemHealthDashboard />
      <CommerceWorkspaceShell />
    </main>
  );
}
