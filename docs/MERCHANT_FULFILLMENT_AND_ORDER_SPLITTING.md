# Merchant Fulfillment Groups & Order Splitting

One explicit shopper checkout confirmation creates **one parent `Order`** and **N child `MerchantFulfillmentGroup` records** (`MFG-...`), each paired 1:1 with a per-merchant `Shipment`.

## 1. Parent / Child Split Model

```mermaid
erDiagram
    ORDERS ||--|{ MERCHANT_FULFILLMENT_GROUPS : "splits into (1 per merchant)"
    ORDERS ||--|{ ORDER_ITEMS : "contains"
    ORDERS ||--|{ SHIPMENTS : "tracks"
    MERCHANT_FULFILLMENT_GROUPS }o--|| MERCHANTS : "fulfilled by"
    MERCHANT_FULFILLMENT_GROUPS }o--o| SHIPMENTS : "linked shipment"
```

- **Exact Financial Reconciliation**:
  - Merchant-level coupon discounts are allocated down to `OrderItem.discount_amount` via `allocate_amount_proportionally` with penny reconciliation.
  - Each `MerchantFulfillmentGroup` persists `subtotal_amount`, `discount_amount`, `gst_amount`, `shipping_amount`, `payable_amount`, `platform_funded_discount`, `merchant_funded_discount`, `estimated_delivery_label`, and `return_window_days`.
  - `SUM(mfg.payable_amount) == parent_order.total_amount` down to ₹0.01.

## 2. Parent Order Status Aggregation Rules

Enforced in `PostPurchaseService._derive_order_status_from_shipments`:
- Only **active** (non-`CANCELLED`, non-`FAILED`) merchant fulfillment groups participate in delivery completion.
- The parent `Order` is marked **`DELIVERED`** **only when ALL active fulfillment groups are `DELIVERED`**. Delivering 1 of 3 merchant shipments keeps the parent order in `SHIPPED` / `OUT_FOR_DELIVERY`.
- **Partial Merchant Failure**: If one merchant fails acceptance (`status = "FAILED"`) while remaining merchants succeed (`CONFIRMED`), the failed merchant's items are marked `CANCELLED`, its shipment `FAILED`, and the parent order stays `PROCESSING` for healthy merchants (never silently cancelling the whole order).
- **Step 6 Compatibility**: Item-level cancellations (`POST /api/v1/orders/{order_id}/cancel`) update `MerchantFulfillmentGroup.status` to `PARTIALLY_CANCELLED` or `CANCELLED`, and partial refunds (`POST /api/v1/orders/{order_id}/refunds`) work seamlessly against the captured parent payment.
- **Inspection API**: `GET /api/v1/orders/{order_id}/fulfillment-groups?user_id=<UUID>` (ownership-verified).
