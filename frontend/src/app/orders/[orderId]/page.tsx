import { Suspense } from "react";

import { OrderDetailView } from "@/features/orders/order-detail-view";

interface OrderDetailPageProps {
  params: Promise<{ orderId: string }>;
}

export default async function OrderDetailPage({ params }: OrderDetailPageProps) {
  const { orderId } = await params;
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-5xl px-4 py-12 text-sm text-muted-foreground">
          Loading order details...
        </main>
      }
    >
      <OrderDetailView orderId={orderId} />
    </Suspense>
  );
}
