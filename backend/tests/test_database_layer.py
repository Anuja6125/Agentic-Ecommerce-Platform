from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.errors import ConflictError
from app.db.seed import seed_database
from app.domains.catalog.models import Inventory, ProductCategory
from app.domains.orders.models import Order
from app.domains.orders.repository import OrderRepository
from app.domains.payments.models import Payment
from app.domains.payments.repository import PaymentRepository
from app.domains.payments.schemas import PaymentCreateRequest
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _build_test_db_url(base_url: str, db_name: str = "agentic_commerce_test") -> str:
    prefix, _ = base_url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest.fixture(scope="session")
def test_database_url() -> str:
    base_settings = Settings()
    return _build_test_db_url(base_settings.database_url)


@pytest_asyncio.fixture(scope="session")
async def prepared_test_db(test_database_url: str) -> AsyncIterator[str]:
    """Create an isolated PostgreSQL test database and run Alembic migrations on it."""
    base_settings = Settings()
    admin_url = _build_test_db_url(base_settings.database_url, "postgres")
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")

    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = 'agentic_commerce_test'")
            )
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'agentic_commerce_test' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text("DROP DATABASE agentic_commerce_test"))
        await conn.execute(text("CREATE DATABASE agentic_commerce_test"))

    await admin_engine.dispose()

    # Run Alembic migrations against the isolated empty test database.
    env = os.environ.copy()
    env["DATABASE_URL"] = test_database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Alembic upgrade failed:\n{result.stdout}\n{result.stderr}"

    yield test_database_url

    # Clean up test database after the session completes.
    cleanup_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with cleanup_engine.connect() as conn:
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = 'agentic_commerce_test' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text("DROP DATABASE IF EXISTS agentic_commerce_test"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def db_client(prepared_test_db: str) -> AsyncIterator[AsyncClient]:
    """FastAPI AsyncClient wired exclusively to the isolated test database."""
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=prepared_test_db,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


@pytest_asyncio.fixture
async def db_session(prepared_test_db: str) -> AsyncIterator[AsyncSession]:
    """Direct AsyncSession against the isolated test database for repository/constraint tests."""
    engine = create_async_engine(prepared_test_db)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_database_connectivity_and_pgvector(db_session: AsyncSession) -> None:
    one = (await db_session.execute(text("SELECT 1"))).scalar_one()
    assert one == 1

    ext = (
        (
            await db_session.execute(
                text("SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pgcrypto')")
            )
        )
        .scalars()
        .all()
    )
    assert set(ext) == {"vector", "pgcrypto"}


@pytest.mark.asyncio
async def test_user_creation_and_preference_persistence(db_client: AsyncClient) -> None:
    suffix = uuid.uuid4().hex[:8]
    phone_digits = str(uuid.uuid4().int)[:8]
    create_res = await db_client.post(
        "/api/v1/users",
        json={
            "full_name": "Rohan Kulkarni",
            "email": f"rohan.{suffix}@example.in",
            "phone": f"+9198{phone_digits}",
            "preferred_language": "mr-IN",
            "profile": {
                "display_name": "Rohan",
                "preferred_city": "Pune",
                "preferred_pincode": "411004",
            },
            "addresses": [
                {
                    "label": "Home",
                    "recipient_name": "Rohan Kulkarni",
                    "recipient_phone": "+919811223344",
                    "address_line_1": "12 FC Road, Shivajinagar",
                    "city": "Pune",
                    "state": "Maharashtra",
                    "pincode": "411004",
                    "is_default": True,
                }
            ],
            "preferences": {
                "preferred_language": "mr-IN",
                "shoe_size": "UK 8",
                "clothing_sizes": {"top": "M", "bottom": "30"},
                "preferred_brands": ["Nike", "Sony"],
                "budget_min_inr": "500.00",
                "budget_max_inr": "8000.00",
            },
            "consents": [
                {"consent_type": "PERSONALIZATION", "granted": True, "source_channel": "web"}
            ],
        },
    )
    assert create_res.status_code == 201, create_res.text
    user = create_res.json()
    user_id = user["id"]
    assert user["full_name"] == "Rohan Kulkarni"
    assert len(user["addresses"]) == 1
    assert user["preferences"]["shoe_size"] == "UK 8"
    assert user["consents"][0]["consent_type"] == "PERSONALIZATION"

    # Update preferences and verify persistence across subsequent GET
    patch_res = await db_client.patch(
        f"/api/v1/users/{user_id}/preferences",
        json={
            "preferred_language": "hi-IN",
            "shoe_size": "UK 9",
            "preferred_brands": ["Adidas", "boAt"],
            "budget_max_inr": "12000.00",
        },
    )
    assert patch_res.status_code == 200, patch_res.text
    updated_pref = patch_res.json()
    assert updated_pref["shoe_size"] == "UK 9"
    assert updated_pref["preferred_brands"] == ["Adidas", "boAt"]
    assert Decimal(updated_pref["budget_max_inr"]) == Decimal("12000.00")

    get_res = await db_client.get(f"/api/v1/users/{user_id}")
    assert get_res.status_code == 200
    fetched = get_res.json()
    assert fetched["preferred_language"] == "hi-IN"
    assert fetched["preferences"]["shoe_size"] == "UK 9"
    assert fetched["preferences"]["preferred_brands"] == ["Adidas", "boAt"]


@pytest.mark.asyncio
async def test_merchant_product_variants_inventory_multimerchant_cart_and_order(
    db_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    suffix = uuid.uuid4().hex[:6]

    # 1. Create two distinct merchants (ONDC + DIRECT_D2C)
    m1_res = await db_client.post(
        "/api/v1/merchants",
        json={
            "code": f"ondc-seller-{suffix}",
            "name": "ONDC Sports Hub",
            "legal_name": "ONDC Sports Retail Pvt Ltd",
            "integration_type": "ONDC",
            "support_email": f"m1.{suffix}@example.in",
            "settings": {
                "free_delivery_threshold_inr": "1000.00",
                "standard_delivery_charge_inr": "49.00",
            },
        },
    )
    assert m1_res.status_code == 201, m1_res.text
    merchant_1 = m1_res.json()

    m2_res = await db_client.post(
        "/api/v1/merchants",
        json={
            "code": f"d2c-seller-{suffix}",
            "name": "Direct D2C Gear",
            "legal_name": "Direct D2C Gear India LLP",
            "integration_type": "DIRECT_D2C",
            "support_email": f"m2.{suffix}@example.in",
            "settings": {
                "free_delivery_threshold_inr": "500.00",
                "standard_delivery_charge_inr": "39.00",
            },
        },
    )
    assert m2_res.status_code == 201, m2_res.text
    merchant_2 = m2_res.json()

    list_m_res = await db_client.get("/api/v1/merchants")
    assert list_m_res.status_code == 200
    merchant_ids = {m["id"] for m in list_m_res.json()}
    assert merchant_1["id"] in merchant_ids
    assert merchant_2["id"] in merchant_ids

    # 2. Create category + product with 2 variants, multi-merchant prices & inventory
    category = ProductCategory(
        name=f"Test Footwear {suffix}",
        slug=f"test-footwear-{suffix}",
        description="Automated test category",
    )
    db_session.add(category)
    await db_session.commit()
    await db_session.refresh(category)

    prod_res = await db_client.post(
        "/api/v1/products",
        json={
            "category_id": str(category.id),
            "primary_merchant_id": merchant_1["id"],
            "slug": f"runner-pro-{suffix}",
            "name": "Runner Pro Marathon Shoes",
            "brand": "BharatRun",
            "description": "Lightweight cushioned marathon shoes engineered for Indian roads.",
            "gst_rate_pct": "18.00",
            "images": [
                {
                    "image_url": "https://cdn.example.in/runner-pro.jpg",
                    "alt_text": "Runner Pro",
                    "is_primary": True,
                }
            ],
            "attributes": [
                {"attribute_key": "Midsole", "attribute_value": "Nitro EVA"},
                {"attribute_key": "Weight", "attribute_value": "240g"},
            ],
            "variants": [
                {
                    "sku": f"BR-RUN-UK8-{suffix}",
                    "variant_name": "UK 8 / Carbon Black",
                    "size": "UK 8",
                    "color": "Black",
                    "prices": [
                        {
                            "merchant_id": merchant_1["id"],
                            "mrp": "4999.00",
                            "selling_price": "3499.00",
                        },
                        {
                            "merchant_id": merchant_2["id"],
                            "mrp": "4999.00",
                            "selling_price": "3299.00",
                        },
                    ],
                    "inventory": [
                        {
                            "merchant_id": merchant_1["id"],
                            "stock_quantity": 20,
                            "warehouse_code": "MUM-01",
                        },
                        {
                            "merchant_id": merchant_2["id"],
                            "stock_quantity": 15,
                            "warehouse_code": "BLR-01",
                        },
                    ],
                },
                {
                    "sku": f"BR-RUN-UK9-{suffix}",
                    "variant_name": "UK 9 / Electric Blue",
                    "size": "UK 9",
                    "color": "Blue",
                    "prices": [
                        {
                            "merchant_id": merchant_2["id"],
                            "mrp": "4999.00",
                            "selling_price": "3399.00",
                        }
                    ],
                    "inventory": [
                        {
                            "merchant_id": merchant_2["id"],
                            "stock_quantity": 10,
                            "warehouse_code": "BLR-01",
                        }
                    ],
                },
            ],
        },
    )
    assert prod_res.status_code == 201, prod_res.text
    product = prod_res.json()
    assert len(product["variants"]) == 2
    v1 = next(v for v in product["variants"] if v["size"] == "UK 8")
    v2 = next(v for v in product["variants"] if v["size"] == "UK 9")
    assert len(v1["prices"]) == 2
    assert len(v1["inventory_records"]) == 2

    # Verify GET /api/v1/products and GET /api/v1/products/{product_id}
    prod_get = await db_client.get(f"/api/v1/products/{product['id']}")
    assert prod_get.status_code == 200
    assert prod_get.json()["slug"] == f"runner-pro-{suffix}"

    prod_list = await db_client.get("/api/v1/products", params={"brand": "BharatRun"})
    assert prod_list.status_code == 200
    assert any(p["id"] == product["id"] for p in prod_list.json())

    # 3. Create shopper and universal multi-merchant cart
    user_res = await db_client.post(
        "/api/v1/users",
        json={
            "full_name": "Meera Iyer",
            "email": f"meera.{suffix}@example.in",
            "phone": f"+9197{suffix}4321",
        },
    )
    assert user_res.status_code == 201
    user_id = user_res.json()["id"]

    cart_res = await db_client.post("/api/v1/cart", json={"user_id": user_id})
    assert cart_res.status_code == 201
    cart = cart_res.json()
    assert cart["status"] == "ACTIVE"
    assert cart["currency"] == "INR"

    # Add item from Merchant 1 (₹3499.00 x 1)
    add1 = await db_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": merchant_1["id"],
            "product_variant_id": v1["id"],
            "quantity": 1,
        },
    )
    assert add1.status_code == 201, add1.text
    assert add1.json()["merchant_count"] == 1

    # Add item from Merchant 2 (₹3399.00 x 2) into the SAME universal cart
    add2 = await db_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": merchant_2["id"],
            "product_variant_id": v2["id"],
            "quantity": 2,
        },
    )
    assert add2.status_code == 201, add2.text
    multi_cart = add2.json()
    assert multi_cart["merchant_count"] == 2
    assert len(multi_cart["items"]) == 2
    assert Decimal(multi_cart["subtotal_amount"]) == Decimal("10297.00")
    assert Decimal(multi_cart["gst_amount"]) > Decimal("0.00")

    # Fetch cart via GET /api/v1/cart/{user_id}
    cart_get = await db_client.get(f"/api/v1/cart/{user_id}")
    assert cart_get.status_code == 200
    assert cart_get.json()["merchant_count"] == 2

    # 4. Create Order from the multi-merchant cart and verify inventory reservation + Order APIs
    order_repo = OrderRepository(db_session)
    order = await order_repo.create_order_from_cart(
        cart_id=uuid.UUID(multi_cart["id"]),
        idempotency_key=f"idem_order_{suffix}",
        notes="Multi-merchant checkout test",
    )
    assert order.status == "CREATED"
    assert len(order.items) == 2
    assert len(order.status_history) == 1
    assert order.total_amount == Decimal("10297.00")

    # Verify inventory was reserved for Merchant 2's variant
    inv_row = (
        await db_session.execute(
            text(
                "SELECT reserved_quantity FROM inventory "
                "WHERE product_variant_id = :vid AND merchant_id = :mid"
            ),
            {"vid": v2["id"], "mid": merchant_2["id"]},
        )
    ).scalar_one()
    assert inv_row == 2

    # Verify GET /api/v1/orders/{order_id} and GET /api/v1/users/{user_id}/orders
    order_get = await db_client.get(f"/api/v1/orders/{order.id}")
    assert order_get.status_code == 200
    assert order_get.json()["order_number"] == order.order_number
    assert len(order_get.json()["items"]) == 2

    user_orders = await db_client.get(f"/api/v1/users/{user_id}/orders")
    assert user_orders.status_code == 200
    assert any(o["id"] == str(order.id) for o in user_orders.json())

    # 5. Verify DELETE /api/v1/cart/items/{item_id} on a fresh cart
    fresh_add = await db_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": merchant_1["id"],
            "product_variant_id": v1["id"],
            "quantity": 1,
        },
    )
    assert fresh_add.status_code == 201
    item_id = fresh_add.json()["items"][0]["id"]
    del_res = await db_client.delete(f"/api/v1/cart/items/{item_id}")
    assert del_res.status_code == 200
    assert del_res.json()["items"] == []
    assert Decimal(del_res.json()["total_amount"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_payment_idempotency_and_db_constraints(db_session: AsyncSession) -> None:
    # Seed demo data to obtain a valid user + order in the isolated test DB
    counts = await seed_database(db_session)
    assert counts["merchants"] >= 3
    assert counts["products"] >= 30

    # Run seed a second time to verify repeatability / idempotency
    counts_again = await seed_database(db_session)
    assert counts_again == counts

    existing_order = (
        await db_session.execute(
            text("SELECT id, user_id FROM orders WHERE order_number = 'ORD-DEMO-2026-0001'")
        )
    ).first()
    assert existing_order is not None
    order_id, user_id = existing_order

    pay_repo = PaymentRepository(db_session)
    idem_key = f"idem_pay_{uuid.uuid4().hex[:12]}"

    created = await pay_repo.create_payment(
        PaymentCreateRequest(
            order_id=order_id,
            user_id=user_id,
            provider="RAZORPAY",
            payment_method="UPI",
            razorpay_order_id=f"order_rzp_{uuid.uuid4().hex[:10]}",
            idempotency_key=idem_key,
            amount=Decimal("2499.00"),
            currency="INR",
            upi_vpa_masked="te***@okaxis",
        )
    )
    assert created.status == "CREATED"
    assert created.currency == "INR"

    # Reusing the same idempotency_key must violate the unique DB constraint
    with pytest.raises(ConflictError):
        await pay_repo.create_payment(
            PaymentCreateRequest(
                order_id=order_id,
                user_id=user_id,
                provider="RAZORPAY",
                payment_method="UPI",
                idempotency_key=idem_key,
                amount=Decimal("2499.00"),
                currency="INR",
            )
        )

    # Verify DB-level CHECK constraint rejects invalid order status
    bad_order = Order(
        order_number=f"ORD-BAD-{uuid.uuid4().hex[:6]}",
        user_id=user_id,
        status="INVALID_STATUS_VALUE",
        currency="INR",
        subtotal_amount=Decimal("100.00"),
        total_amount=Decimal("100.00"),
    )
    db_session.add(bad_order)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Verify DB-level CHECK constraint rejects negative inventory reservation exceeding stock
    inv_sample = (await db_session.execute(text("SELECT id FROM inventory LIMIT 1"))).scalar_one()
    inv_obj = await db_session.get(Inventory, inv_sample)
    assert inv_obj is not None
    inv_obj.reserved_quantity = inv_obj.stock_quantity + 99
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Verify Payment never has UPI PIN or raw card number columns
    payment_columns = set(Payment.__table__.columns.keys())
    forbidden = {"upi_pin", "card_number", "cvv", "raw_card_number", "card_cvv"}
    assert payment_columns.isdisjoint(forbidden)
