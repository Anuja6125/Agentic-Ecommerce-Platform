# Database API Reference

All endpoints are served under `/api/v1`, validated strictly with **Pydantic v2** (`extra="forbid"` on request payloads), and return standardized `ErrorResponse` payloads on `4xx`/`5xx` errors (`404 RESOURCE_NOT_FOUND`, `409 RESOURCE_CONFLICT`, `422 VALIDATION_ERROR`). Monetary amounts use exact `Decimal` serialization in **INR**.

---

## 1. Users

### `POST /api/v1/users`
Creates a shopper account along with optional profile, delivery addresses, preferences, and DPDP consent records.
- **Status**: `201 Created` (`409` on duplicate email or phone)
- **Request Body**:
```json
{
  "full_name": "Aarav Sharma",
  "email": "aarav.sharma@example.in",
  "phone": "+919820112233",
  "preferred_language": "en-IN",
  "profile": {
    "display_name": "Aarav",
    "preferred_city": "Mumbai",
    "preferred_pincode": "400050"
  },
  "addresses": [
    {
      "label": "Home",
      "recipient_name": "Aarav Sharma",
      "recipient_phone": "+919820112233",
      "address_line_1": "Flat 804, Sea View Residency, Pali Hill",
      "city": "Mumbai",
      "state": "Maharashtra",
      "pincode": "400050",
      "is_default": true
    }
  ],
  "preferences": {
    "shoe_size": "UK 9",
    "clothing_sizes": {"top": "L", "bottom": "32"},
    "preferred_brands": ["Nike", "Sony"],
    "budget_min_inr": "500.00",
    "budget_max_inr": "15000.00"
  },
  "consents": [
    {"consent_type": "PERSONALIZATION", "granted": true, "source_channel": "web"}
  ]
}
```

### `GET /api/v1/users/{user_id}`
Retrieves a shopper record including `profile`, `addresses`, `preferences`, and `consents`.
- **Status**: `200 OK` (`404` if not found)

### `PATCH /api/v1/users/{user_id}/preferences`
Partially updates persistent shopper preferences (language, clothing/shoe sizes, preferred/excluded brands, categories, product preferences, and INR budget range).
- **Status**: `200 OK`
- **Request Body**:
```json
{
  "preferred_language": "hi-IN",
  "shoe_size": "UK 9",
  "preferred_brands": ["Nike", "Puma", "boAt"],
  "budget_max_inr": "12000.00"
}
```

---

## 2. Merchants

### `POST /api/v1/merchants`
Registers a merchant with an integration connector (`ONDC`, `SHOPIFY`, `WOOCOMMERCE`, `DIRECT_D2C`, or `DEMO_MERCHANT`) and operational INR settings.
- **Status**: `201 Created` (`409` on duplicate `code` or `gstin`)
- **Request Body**:
```json
{
  "code": "bharat-electronics-ondc",
  "name": "Bharat Electronics & Lifestyle (ONDC)",
  "legal_name": "Bharat Retail Networks Pvt. Ltd.",
  "integration_type": "ONDC",
  "gstin": "27AABCB1234F1Z5",
  "support_email": "support@bharatelectronics.in",
  "settings": {
    "free_delivery_threshold_inr": "799.00",
    "standard_delivery_charge_inr": "49.00"
  }
}
```

### `GET /api/v1/merchants`
Lists merchants with optional query filters:
- `integration_type`: `ONDC | SHOPIFY | WOOCOMMERCE | DIRECT_D2C | DEMO_MERCHANT`
- `status`: `PENDING | ACTIVE | SUSPENDED | INACTIVE`
- `limit` (1–200, default 50), `offset` (default 0)

---

## 3. Products

### `POST /api/v1/products`
Creates a canonical product with optional variants, merchant-specific INR prices, inventory records, images, and filterable attributes.
- **Status**: `201 Created` (`404` invalid category, `409` duplicate slug or SKU)

### `GET /api/v1/products`
Lists active catalog products with full variant, pricing, and inventory details.
- **Query Filters**: `category_id`, `merchant_id`, `brand`, `search`, `min_price`, `max_price`, `limit`, `offset`.

### `GET /api/v1/products/{product_id}`
Retrieves a single product with `category`, `variants` (including per-merchant `prices` and `inventory_records`), `images`, `attributes`, and `reviews`.
- **Status**: `200 OK` (`404` if not found)

---

## 4. Universal Cart

### `POST /api/v1/cart`
Creates (or returns the existing) `ACTIVE` universal multi-merchant cart for a shopper.
- **Status**: `201 Created`
- **Request Body**:
```json
{
  "user_id": "00000000-0000-0000-0000-000000000000",
  "session_id": "sess_web_001",
  "currency": "INR"
}
```

### `GET /api/v1/cart/{user_id}`
Returns the shopper's active universal cart with `merchant_count`, line-item price snapshots, GST calculation, per-merchant delivery charges, applied coupons, and exact INR totals.
- **Status**: `200 OK` (`404` if no active cart exists)

### `POST /api/v1/cart/items`
Transaction-safely adds (or increments quantity of) a merchant-attributed product variant in the shopper's active universal cart using row locking, validating available stock in `inventory`, snapshotting the merchant's current `product_prices` record, and recalculating GST and per-merchant delivery charges.
- **Status**: `201 Created`
- **Request Body**:
```json
{
  "user_id": "00000000-0000-0000-0000-000000000000",
  "merchant_id": "00000000-0000-0000-0000-000000000000",
  "product_variant_id": "00000000-0000-0000-0000-000000000000",
  "quantity": 1
}
```

### `DELETE /api/v1/cart/items/{item_id}`
Removes a line item from the universal cart and recalculates GST, delivery charges, and totals atomically.
- **Status**: `200 OK` (`404` if item not found)

---

## 5. Orders

### `GET /api/v1/orders/{order_id}`
Retrieves full order details including `items`, `status_history`, `shipments`, `returns`, and `refund_requests`.
- **Status**: `200 OK` (`404` if not found)

### `GET /api/v1/users/{user_id}/orders`
Lists all orders placed by a shopper (optional `status`, `limit`, `offset` filters).
- **Status**: `200 OK` (`404` if user not found)
