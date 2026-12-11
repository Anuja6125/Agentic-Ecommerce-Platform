import { NextResponse } from "next/server";

export async function GET() {
  return NextResponse.json(
    {
      status: "healthy",
      service: "agentic-commerce-frontend",
      version: "0.1.0",
      api_url_configured: Boolean(
        process.env.INTERNAL_API_URL || process.env.NEXT_PUBLIC_API_URL
      ),
      timestamp: new Date().toISOString(),
    },
    { status: 200 }
  );
}
