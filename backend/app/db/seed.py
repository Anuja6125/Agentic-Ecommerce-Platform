from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.db.base import utc_now
from app.domains.agents.models import AgentDefinition
from app.domains.cart.models import Coupon
from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductAttribute,
    ProductCategory,
    ProductImage,
    ProductPrice,
    ProductReview,
    ProductVariant,
)
from app.domains.merchants.models import Merchant, MerchantIntegration, MerchantSetting
from app.domains.orders.models import Order, OrderItem, OrderStatusHistory, Shipment
from app.domains.payments.models import Payment
from app.domains.users.models import (
    User,
    UserAddress,
    UserConsent,
    UserPreference,
    UserProfile,
)
from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
from app.modules.hybrid_catalog_search.search_engine import ensure_product_embedding

logger = logging.getLogger(__name__)

TWO_PLACES = Decimal("0.01")


def _discount_pct(mrp: Decimal, selling_price: Decimal) -> Decimal:
    if mrp <= Decimal("0.00"):
        return Decimal("0.00")
    return (((mrp - selling_price) / mrp) * Decimal("100")).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


MERCHANTS_DATA: list[dict[str, Any]] = [
    {
        "code": "bharat-electronics-ondc",
        "name": "Bharat Electronics & Lifestyle (ONDC)",
        "legal_name": "Bharat Retail Networks Pvt. Ltd.",
        "integration_type": "ONDC",
        "gstin": "27AABCB1234F1Z5",
        "support_email": "support@bharatelectronics.in",
        "support_phone": "+912240011223",
        "website_url": "https://bharatelectronics.example.in",
        "rating": Decimal("4.65"),
        "warehouse_code": "MUM-WH1",
        "warehouse_pincode": "400001",
        "free_delivery_threshold": Decimal("799.00"),
        "delivery_charge": Decimal("49.00"),
        "price_multiplier": Decimal("0.98"),
    },
    {
        "code": "desistyle-d2c",
        "name": "DesiStyle Direct D2C",
        "legal_name": "DesiStyle Commerce India Pvt. Ltd.",
        "integration_type": "DIRECT_D2C",
        "gstin": "29AABCD5678G1Z2",
        "support_email": "care@desistyle.in",
        "support_phone": "+918041234567",
        "website_url": "https://desistyle.example.in",
        "rating": Decimal("4.75"),
        "warehouse_code": "BLR-WH1",
        "warehouse_pincode": "560001",
        "free_delivery_threshold": Decimal("499.00"),
        "delivery_charge": Decimal("39.00"),
        "price_multiplier": Decimal("1.00"),
    },
    {
        "code": "metro-mart-shopify",
        "name": "MetroMart India Store",
        "legal_name": "MetroMart Omnichannel Retail LLP",
        "integration_type": "SHOPIFY",
        "gstin": "07AABCM9012H1Z8",
        "support_email": "hello@metromart.in",
        "support_phone": "+911145678900",
        "website_url": "https://metromart.example.in",
        "rating": Decimal("4.45"),
        "warehouse_code": "DEL-WH1",
        "warehouse_pincode": "110001",
        "free_delivery_threshold": Decimal("599.00"),
        "delivery_charge": Decimal("59.00"),
        "price_multiplier": Decimal("0.95"),
    },
]

CATEGORIES_DATA: list[dict[str, Any]] = [
    {
        "slug": "footwear",
        "name": "Footwear",
        "description": "Running shoes, sneakers, sandals, and ethnic footwear",
        "display_order": 1,
    },
    {
        "slug": "apparel",
        "name": "Apparel & Fashion",
        "description": "Everyday Indian casualwear, activewear, and ethnic attire",
        "display_order": 2,
    },
    {
        "slug": "electronics",
        "name": "Consumer Electronics",
        "description": "Audio gear, wearables, chargers, and smart accessories",
        "display_order": 3,
    },
    {
        "slug": "home-kitchen",
        "name": "Home & Kitchen",
        "description": "Indian cookware, appliances, flasks, and home essentials",
        "display_order": 4,
    },
    {
        "slug": "personal-care",
        "name": "Personal Care & Grooming",
        "description": "Skincare, grooming electronics, and wellness essentials",
        "display_order": 5,
    },
]

# 30 products (6 per category), each with 2 variants => 60 variants across multiple merchants
PRODUCTS_CATALOG: list[dict[str, Any]] = [
    # --- Footwear (6) ---
    {
        "category": "footwear",
        "slug": "nike-air-zoom-pegasus-41",
        "name": "Nike Air Zoom Pegasus 41 Running Shoes",
        "brand": "Nike",
        "hsn": "640411",
        "gst": Decimal("18.00"),
        "mrp": Decimal("11895.00"),
        "price": Decimal("9499.00"),
        "variants": [
            ("NK-PEG41-UK8-BLK", "UK 8 / Phantom Black", "UK 8", "Black"),
            ("NK-PEG41-UK9-BLK", "UK 9 / Phantom Black", "UK 9", "Black"),
        ],
        "attrs": {"Sole": "ReactX Foam", "Usage": "Road Running", "Closure": "Lace-Up"},
    },
    {
        "category": "footwear",
        "slug": "adidas-ultraboost-light-shoes",
        "name": "Adidas Ultraboost Light Running Shoes",
        "brand": "Adidas",
        "hsn": "640411",
        "gst": Decimal("18.00"),
        "mrp": Decimal("14999.00"),
        "price": Decimal("11299.00"),
        "variants": [
            ("AD-UBL-UK8-WHT", "UK 8 / Cloud White", "UK 8", "White"),
            ("AD-UBL-UK9-NVY", "UK 9 / Core Navy", "UK 9", "Navy"),
        ],
        "attrs": {"Midsole": "Light BOOST", "Outsole": "Continental Rubber", "Weight": "293g"},
    },
    {
        "category": "footwear",
        "slug": "puma-velocity-nitro-3",
        "name": "Puma Velocity Nitro 3 Running Shoes",
        "brand": "Puma",
        "hsn": "640411",
        "gst": Decimal("18.00"),
        "mrp": Decimal("10999.00"),
        "price": Decimal("7499.00"),
        "variants": [
            ("PM-VN3-UK8-GRY", "UK 8 / Cool Grey", "UK 8", "Grey"),
            ("PM-VN3-UK9-BLU", "UK 9 / Electric Blue", "UK 9", "Blue"),
        ],
        "attrs": {"Cushioning": "NITRO Foam", "Grip": "PUMAGRIP", "Drop": "10mm"},
    },
    {
        "category": "footwear",
        "slug": "campus-first-mesh-running",
        "name": "Campus First Breathable Mesh Running Shoes",
        "brand": "Campus",
        "hsn": "640411",
        "gst": Decimal("12.00"),
        "mrp": Decimal("1899.00"),
        "price": Decimal("1299.00"),
        "variants": [
            ("CM-FST-UK8-NVY", "UK 8 / Navy Orange", "UK 8", "Navy"),
            ("CM-FST-UK9-BLK", "UK 9 / Jet Black", "UK 9", "Black"),
        ],
        "attrs": {"Upper": "Knitted Mesh", "Insole": "Memory Tech", "Origin": "India"},
    },
    {
        "category": "footwear",
        "slug": "skechers-go-walk-flex",
        "name": "Skechers Go Walk Flex Slip-On Walking Shoes",
        "brand": "Skechers",
        "hsn": "640419",
        "gst": Decimal("18.00"),
        "mrp": Decimal("5999.00"),
        "price": Decimal("4399.00"),
        "variants": [
            ("SK-GWF-UK6-PNK", "UK 6 / Mauve Pink", "UK 6", "Pink"),
            ("SK-GWF-UK7-BLK", "UK 7 / Charcoal Black", "UK 7", "Black"),
        ],
        "attrs": {"Insole": "Air-Cooled Goga Mat", "Washable": "Machine Washable"},
    },
    {
        "category": "footwear",
        "slug": "woodland-nubuck-outdoor-boots",
        "name": "Woodland Nubuck Leather Outdoor Boots",
        "brand": "Woodland",
        "hsn": "640391",
        "gst": Decimal("18.00"),
        "mrp": Decimal("4695.00"),
        "price": Decimal("3599.00"),
        "variants": [
            ("WL-NBK-UK8-KHK", "UK 8 / Khaki", "UK 8", "Khaki"),
            ("WL-NBK-UK9-CAM", "UK 9 / Camel Brown", "UK 9", "Camel"),
        ],
        "attrs": {"Material": "Nubuck Leather", "Sole": "Thermoplastic Rubber"},
    },
    # --- Apparel & Fashion (6) ---
    {
        "category": "apparel",
        "slug": "fabindia-cotton-handloom-kurta",
        "name": "Fabindia Cotton Handloom Straight Kurta",
        "brand": "Fabindia",
        "hsn": "620520",
        "gst": Decimal("12.00"),
        "mrp": Decimal("2499.00"),
        "price": Decimal("1999.00"),
        "variants": [
            ("FI-KRT-M-IND", "Size M / Indigo Blue", "M", "Indigo"),
            ("FI-KRT-L-IND", "Size L / Indigo Blue", "L", "Indigo"),
        ],
        "attrs": {"Fabric": "100% Handloom Cotton", "Fit": "Regular", "Care": "Hand Wash"},
    },
    {
        "category": "apparel",
        "slug": "levis-511-slim-stretch-jeans",
        "name": "Levi's 511 Slim Fit Stretch Denim Jeans",
        "brand": "Levi's",
        "hsn": "620342",
        "gst": Decimal("12.00"),
        "mrp": Decimal("3599.00"),
        "price": Decimal("2699.00"),
        "variants": [
            ("LV-511-32-DKB", "Waist 32 / Dark Indigo", "32", "Dark Indigo"),
            ("LV-511-34-BLK", "Waist 34 / Pitch Black", "34", "Black"),
        ],
        "attrs": {"Fit": "Slim", "Stretch": "2% Elastane", "Rise": "Mid Rise"},
    },
    {
        "category": "apparel",
        "slug": "allen-solly-oxford-casual-shirt",
        "name": "Allen Solly Solid Cotton Oxford Shirt",
        "brand": "Allen Solly",
        "hsn": "620520",
        "gst": Decimal("12.00"),
        "mrp": Decimal("2299.00"),
        "price": Decimal("1649.00"),
        "variants": [
            ("AS-OXF-M-SKY", "Size M / Sky Blue", "M", "Sky Blue"),
            ("AS-OXF-L-WHT", "Size L / Crisp White", "L", "White"),
        ],
        "attrs": {"Fabric": "100% Cotton Oxford", "Sleeve": "Full Sleeve"},
    },
    {
        "category": "apparel",
        "slug": "biba-printed-anarkali-kurta-set",
        "name": "Biba Floral Printed Cotton Anarkali Kurta Set",
        "brand": "Biba",
        "hsn": "620442",
        "gst": Decimal("12.00"),
        "mrp": Decimal("4599.00"),
        "price": Decimal("3299.00"),
        "variants": [
            ("BB-ANK-S-MRN", "Size S / Maroon Gold", "S", "Maroon"),
            ("BB-ANK-M-MRN", "Size M / Maroon Gold", "M", "Maroon"),
        ],
        "attrs": {"Fabric": "Pure Cotton", "Set Contents": "Kurta, Palazzo, Dupatta"},
    },
    {
        "category": "apparel",
        "slug": "puma-drycell-training-tshirt",
        "name": "Puma dryCELL Moisture-Wicking Training T-Shirt",
        "brand": "Puma",
        "hsn": "610990",
        "gst": Decimal("5.00"),
        "mrp": Decimal("1499.00"),
        "price": Decimal("949.00"),
        "variants": [
            ("PM-DRY-M-BLK", "Size M / Puma Black", "M", "Black"),
            ("PM-DRY-L-OLV", "Size L / Olive Green", "L", "Olive"),
        ],
        "attrs": {"Technology": "dryCELL", "Neck": "Crew Neck"},
    },
    {
        "category": "apparel",
        "slug": "w-for-woman-viscose-festive-kurta",
        "name": "W for Woman Embroidered Festive Kurta",
        "brand": "W",
        "hsn": "620640",
        "gst": Decimal("12.00"),
        "mrp": Decimal("2999.00"),
        "price": Decimal("2199.00"),
        "variants": [
            ("WW-FST-S-TEL", "Size S / Teal", "S", "Teal"),
            ("WW-FST-M-TEL", "Size M / Teal", "M", "Teal"),
        ],
        "attrs": {"Fabric": "Viscose Blend", "Occasion": "Festive"},
    },
    # --- Consumer Electronics (6) ---
    {
        "category": "electronics",
        "slug": "sony-wh-1000xm5-anc-headphones",
        "name": "Sony WH-1000XM5 Wireless ANC Headphones",
        "brand": "Sony",
        "hsn": "851830",
        "gst": Decimal("18.00"),
        "mrp": Decimal("34990.00"),
        "price": Decimal("26990.00"),
        "variants": [
            ("SN-XM5-BLK", "Standard / Midnight Black", "Standard", "Black"),
            ("SN-XM5-SLV", "Standard / Platinum Silver", "Standard", "Silver"),
        ],
        "attrs": {"Battery Life": "30 Hours", "ANC": "Multi-Noise Sensor", "Bluetooth": "5.2"},
    },
    {
        "category": "electronics",
        "slug": "boat-nirvana-ion-anc-earbuds",
        "name": "boAt Nirvana Ion ANC True Wireless Earbuds",
        "brand": "boAt",
        "hsn": "851830",
        "gst": Decimal("18.00"),
        "mrp": Decimal("9990.00"),
        "price": Decimal("2499.00"),
        "variants": [
            ("BT-NIRV-BLK", "Standard / Crystal Black", "Standard", "Black"),
            ("BT-NIRV-WHT", "Standard / Quartz White", "Standard", "White"),
        ],
        "attrs": {"Playback": "120 Hours Total", "ANC": "32dB Active", "Water Resistance": "IPX4"},
    },
    {
        "category": "electronics",
        "slug": "noise-colorfit-pro-5-smartwatch",
        "name": "Noise ColorFit Pro 5 AMOLED Smartwatch",
        "brand": "Noise",
        "hsn": "851762",
        "gst": Decimal("18.00"),
        "mrp": Decimal("8999.00"),
        "price": Decimal("3999.00"),
        "variants": [
            ("NS-CFP5-BLK", "44mm / Elite Black", "44mm", "Black"),
            ("NS-CFP5-OLV", "44mm / Forest Green", "44mm", "Olive"),
        ],
        "attrs": {"Display": "1.85-inch AMOLED", "Calling": "Bluetooth Calling"},
    },
    {
        "category": "electronics",
        "slug": "oneplus-bullets-wireless-z2-anc",
        "name": "OnePlus Bullets Wireless Z2 ANC Neckband",
        "brand": "OnePlus",
        "hsn": "851830",
        "gst": Decimal("18.00"),
        "mrp": Decimal("2499.00"),
        "price": Decimal("1999.00"),
        "variants": [
            ("OP-BWZ2-BLK", "Standard / Grand Green", "Standard", "Green"),
            ("OP-BWZ2-GRN", "Standard / Booming Black", "Standard", "Black"),
        ],
        "attrs": {"Driver": "12.4mm Dynamic", "Fast Charge": "10 min for 20 hrs"},
    },
    {
        "category": "electronics",
        "slug": "anker-65w-gan-prime-charger",
        "name": "Anker 65W 3-Port GaN Fast USB-C Charger",
        "brand": "Anker",
        "hsn": "850440",
        "gst": Decimal("18.00"),
        "mrp": Decimal("4999.00"),
        "price": Decimal("3299.00"),
        "variants": [
            ("AK-GAN65-BLK", "65W / Matte Black", "65W", "Black"),
            ("AK-GAN65-WHT", "65W / Frost White", "65W", "White"),
        ],
        "attrs": {"Output": "65W PD 3.0", "Ports": "2x USB-C + 1x USB-A", "Plug": "Indian 2-Pin"},
    },
    {
        "category": "electronics",
        "slug": "logitech-mx-master-3s-mouse",
        "name": "Logitech MX Master 3S Wireless Ergonomic Mouse",
        "brand": "Logitech",
        "hsn": "847160",
        "gst": Decimal("18.00"),
        "mrp": Decimal("10995.00"),
        "price": Decimal("8795.00"),
        "variants": [
            ("LG-MX3S-GRP", "Standard / Graphite", "Standard", "Graphite"),
            ("LG-MX3S-GRY", "Standard / Pale Grey", "Standard", "Grey"),
        ],
        "attrs": {"DPI": "8000 DPI", "Clicks": "Quiet Clicks", "Connectivity": "Logi Bolt + BT"},
    },
    # --- Home & Kitchen (6) ---
    {
        "category": "home-kitchen",
        "slug": "prestige-svachh-triply-cooker-5l",
        "name": "Prestige Svachh Tri-Ply Stainless Steel Pressure Cooker 5L",
        "brand": "Prestige",
        "hsn": "732393",
        "gst": Decimal("12.00"),
        "mrp": Decimal("4595.00"),
        "price": Decimal("3499.00"),
        "variants": [
            ("PR-TP5L-SLV", "5 Litre / Silver Steel", "5L", "Silver"),
            ("PR-TP3L-SLV", "3 Litre / Silver Steel", "3L", "Silver"),
        ],
        "attrs": {"Material": "Tri-Ply Stainless Steel", "Base": "Induction & Gas Compatible"},
    },
    {
        "category": "home-kitchen",
        "slug": "milton-thermosteel-flask-1000ml",
        "name": "Milton Thermosteel Flip Lid Vacuum Flask",
        "brand": "Milton",
        "hsn": "961700",
        "gst": Decimal("18.00"),
        "mrp": Decimal("1399.00"),
        "price": Decimal("999.00"),
        "variants": [
            ("ML-TS1L-SLV", "1000ml / Classic Silver", "1000ml", "Silver"),
            ("ML-TS1L-BLK", "1000ml / Matte Black", "1000ml", "Black"),
        ],
        "attrs": {"Insulation": "24 Hours Hot & Cold", "Steel Grade": "304 Food Grade"},
    },
    {
        "category": "home-kitchen",
        "slug": "philips-digital-air-fryer-4l",
        "name": "Philips Digital RapidAir Air Fryer 4.1L",
        "brand": "Philips",
        "hsn": "851660",
        "gst": Decimal("18.00"),
        "mrp": Decimal("11995.00"),
        "price": Decimal("8499.00"),
        "variants": [
            ("PH-AF41-BLK", "4.1 Litre / Gloss Black", "4.1L", "Black"),
            ("PH-AF62-BLK", "6.2 Litre / Gloss Black", "6.2L", "Black"),
        ],
        "attrs": {"Power": "1400W", "Presets": "7 Digital Presets"},
    },
    {
        "category": "home-kitchen",
        "slug": "borosil-glass-lunch-box-set",
        "name": "Borosil Klip-N-Store Borosilicate Glass Lunch Box Set",
        "brand": "Borosil",
        "hsn": "701349",
        "gst": Decimal("18.00"),
        "mrp": Decimal("1695.00"),
        "price": Decimal("1249.00"),
        "variants": [
            ("BR-LB3-BLU", "Set of 3 / Blue Bag", "3-Piece", "Blue"),
            ("BR-LB4-GRY", "Set of 4 / Grey Bag", "4-Piece", "Grey"),
        ],
        "attrs": {"Microwave Safe": "Yes", "Material": "100% Borosilicate Glass"},
    },
    {
        "category": "home-kitchen",
        "slug": "atomberg-renesa-bldc-ceiling-fan",
        "name": "Atomberg Renesa 1200mm BLDC Energy Saving Ceiling Fan",
        "brand": "Atomberg",
        "hsn": "841451",
        "gst": Decimal("18.00"),
        "mrp": Decimal("5290.00"),
        "price": Decimal("3699.00"),
        "variants": [
            ("AT-RN12-WHT", "1200mm / Matte White", "1200mm", "White"),
            ("AT-RN12-BRN", "1200mm / Earth Brown", "1200mm", "Brown"),
        ],
        "attrs": {"Power Consumption": "28W", "Control": "Smart Remote"},
    },
    {
        "category": "home-kitchen",
        "slug": "hawkins-fututura-nonstick-tawa",
        "name": "Hawkins Futura Hard Anodised Flat Dosa Tawa",
        "brand": "Hawkins",
        "hsn": "761510",
        "gst": Decimal("12.00"),
        "mrp": Decimal("1450.00"),
        "price": Decimal("1195.00"),
        "variants": [
            ("HK-TW28-BLK", "28 cm / Hard Anodised Black", "28cm", "Black"),
            ("HK-TW30-BLK", "30 cm / Hard Anodised Black", "30cm", "Black"),
        ],
        "attrs": {"Thickness": "4.88mm", "Surface": "Hard Anodised Aluminium"},
    },
    # --- Personal Care & Grooming (6) ---
    {
        "category": "personal-care",
        "slug": "minimalist-niacinamide-10-serum",
        "name": "Minimalist 10% Niacinamide + Zinc Face Serum",
        "brand": "Minimalist",
        "hsn": "330499",
        "gst": Decimal("18.00"),
        "mrp": Decimal("599.00"),
        "price": Decimal("539.00"),
        "variants": [
            ("MN-NIA-30ML", "30 ml / Dropper Bottle", "30ml", "Clear"),
            ("MN-NIA-50ML", "50 ml / Value Pack", "50ml", "Clear"),
        ],
        "attrs": {"Skin Type": "All Skin Types", "Key Active": "10% Niacinamide + 1% Zinc"},
    },
    {
        "category": "personal-care",
        "slug": "philips-oneblade-hybrid-trimmer",
        "name": "Philips OneBlade Hybrid Beard Trimmer & Shaver",
        "brand": "Philips",
        "hsn": "851020",
        "gst": Decimal("18.00"),
        "mrp": Decimal("2499.00"),
        "price": Decimal("1899.00"),
        "variants": [
            ("PH-OB-STD", "Standard Kit / Lime Grey", "Standard", "Lime Grey"),
            ("PH-OB-PRO", "Pro Kit + 2 Blades / Black", "Pro", "Black"),
        ],
        "attrs": {"Runtime": "45 Minutes", "Usage": "Wet & Dry"},
    },
    {
        "category": "personal-care",
        "slug": "kama-ayurveda-pure-rose-water",
        "name": "Kama Ayurveda Pure Kannauj Rose Water Toner",
        "brand": "Kama Ayurveda",
        "hsn": "330499",
        "gst": Decimal("18.00"),
        "mrp": Decimal("1550.00"),
        "price": Decimal("1395.00"),
        "variants": [
            ("KA-RW-100ML", "100 ml / Spray Bottle", "100ml", "Amber"),
            ("KA-RW-200ML", "200 ml / Spray Bottle", "200ml", "Amber"),
        ],
        "attrs": {"Origin": "Kannauj, India", "Ingredient": "100% Steam-Distilled Rose"},
    },
    {
        "category": "personal-care",
        "slug": "cetaphil-gentle-skin-cleanser",
        "name": "Cetaphil Gentle Skin Hydrating Cleanser",
        "brand": "Cetaphil",
        "hsn": "340130",
        "gst": Decimal("18.00"),
        "mrp": Decimal("745.00"),
        "price": Decimal("635.00"),
        "variants": [
            ("CT-GSC-250ML", "250 ml / Flip Cap", "250ml", "White"),
            ("CT-GSC-500ML", "500 ml / Pump Bottle", "500ml", "White"),
        ],
        "attrs": {"Formula": "Soap & Fragrance Free", "Dermatologist Tested": "Yes"},
    },
    {
        "category": "personal-care",
        "slug": "derma-co-hyaluronic-sunscreen-spf50",
        "name": "The Derma Co 1% Hyaluronic Sunscreen Aqua Gel SPF 50",
        "brand": "The Derma Co",
        "hsn": "330499",
        "gst": Decimal("18.00"),
        "mrp": Decimal("499.00"),
        "price": Decimal("424.00"),
        "variants": [
            ("DC-SUN-50G", "50 g / Pump Tube", "50g", "White"),
            ("DC-SUN-80G", "80 g / Value Pack", "80g", "White"),
        ],
        "attrs": {"Protection": "SPF 50 PA++++", "Finish": "No White Cast"},
    },
    {
        "category": "personal-care",
        "slug": "forest-essentials-soundarya-cream",
        "name": "Forest Essentials Soundarya Radiance Cream with 24K Gold",
        "brand": "Forest Essentials",
        "hsn": "330499",
        "gst": Decimal("18.00"),
        "mrp": Decimal("5600.00"),
        "price": Decimal("5200.00"),
        "variants": [
            ("FE-SND-30G", "30 g / Travel Jar", "30g", "Gold"),
            ("FE-SND-50G", "50 g / Signature Jar", "50g", "Gold"),
        ],
        "attrs": {"SPF": "SPF 25", "Key Ingredient": "24K Gold Bhasma & Saffron"},
    },
]

DEMO_USERS_DATA: list[dict[str, Any]] = [
    {
        "full_name": "Aarav Sharma",
        "email": "aarav.sharma@example.in",
        "phone": "+919820112233",
        "preferred_language": "en-IN",
        "profile": {
            "display_name": "Aarav",
            "gender": "male",
            "preferred_city": "Mumbai",
            "preferred_pincode": "400050",
            "bio": "Marathon runner and audio gear enthusiast based in Bandra, Mumbai.",
        },
        "addresses": [
            {
                "label": "Home",
                "recipient_name": "Aarav Sharma",
                "recipient_phone": "+919820112233",
                "address_line_1": "Flat 804, Sea View Residency, Pali Hill",
                "address_line_2": "Bandra West",
                "landmark": "Near Pali Market",
                "city": "Mumbai",
                "state": "Maharashtra",
                "pincode": "400050",
                "is_default": True,
            },
            {
                "label": "Work",
                "recipient_name": "Aarav Sharma",
                "recipient_phone": "+919820112233",
                "address_line_1": "Level 11, One BKC Tower B",
                "address_line_2": "Bandra Kurla Complex",
                "landmark": "Opposite Jio World Centre",
                "city": "Mumbai",
                "state": "Maharashtra",
                "pincode": "400051",
                "is_default": False,
            },
        ],
        "preferences": {
            "preferred_language": "en-IN",
            "preferred_currency": "INR",
            "clothing_sizes": {"top": "L", "bottom": "32", "ethnic": "L"},
            "shoe_size": "UK 9",
            "preferred_brands": ["Nike", "Sony", "Fabindia", "Anker"],
            "excluded_brands": [],
            "preferred_categories": ["footwear", "electronics"],
            "product_preferences": {"fit": "regular", "delivery_priority": "fastest"},
            "budget_min_inr": Decimal("500.00"),
            "budget_max_inr": Decimal("15000.00"),
        },
        "consents": [
            ("PERSONALIZATION", True),
            ("ORDER_NOTIFICATIONS", True),
            ("VOICE_PROCESSING", True),
            ("AUTONOMOUS_CHECKOUT", False),
        ],
    },
    {
        "full_name": "Priya Nair",
        "email": "priya.nair@example.in",
        "phone": "+919845667788",
        "preferred_language": "hi-IN",
        "profile": {
            "display_name": "Priya",
            "gender": "female",
            "preferred_city": "Bengaluru",
            "preferred_pincode": "560038",
            "bio": (
                "Product designer shopping for skincare, ethnic wear, and smart kitchen appliances."
            ),
        },
        "addresses": [
            {
                "label": "Home",
                "recipient_name": "Priya Nair",
                "recipient_phone": "+919845667788",
                "address_line_1": "No. 42, 12th Main Road, HAL 2nd Stage",
                "address_line_2": "Indiranagar",
                "landmark": "Near CMH Metro Station",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pincode": "560038",
                "is_default": True,
            },
        ],
        "preferences": {
            "preferred_language": "hi-IN",
            "preferred_currency": "INR",
            "clothing_sizes": {"top": "S", "bottom": "28", "ethnic": "M"},
            "shoe_size": "UK 6",
            "preferred_brands": ["Biba", "Minimalist", "Philips", "Skechers"],
            "excluded_brands": [],
            "preferred_categories": ["apparel", "personal-care", "home-kitchen"],
            "product_preferences": {"cruelty_free": True, "natural_ingredients": True},
            "budget_min_inr": Decimal("300.00"),
            "budget_max_inr": Decimal("20000.00"),
        },
        "consents": [
            ("PERSONALIZATION", True),
            ("ORDER_NOTIFICATIONS", True),
            ("MARKETING_WHATSAPP", True),
            ("DATA_ANALYTICS", True),
        ],
    },
]

COUPONS_DATA: list[dict[str, Any]] = [
    {
        "code": "WELCOME10",
        "description": "10% instant discount up to INR 500 on orders above INR 999",
        "merchant_code": None,
        "scope": "CART",
        "category_slug": None,
        "discount_type": "PERCENTAGE",
        "discount_value": Decimal("10.00"),
        "max_discount_amount": Decimal("500.00"),
        "min_order_amount": Decimal("999.00"),
        "usage_limit": 1000,
        "per_user_limit": 5,
        "funding_source": "PLATFORM",
        "merchant_funding_pct": Decimal("0.00"),
        "is_stackable": True,
        "stack_group": "CART_PROMO",
    },
    {
        "code": "FESTIVE250",
        "description": "Flat INR 250 off on multi-merchant cart orders above INR 1,499",
        "merchant_code": None,
        "scope": "CART",
        "category_slug": None,
        "discount_type": "FLAT",
        "discount_value": Decimal("250.00"),
        "max_discount_amount": Decimal("250.00"),
        "min_order_amount": Decimal("1499.00"),
        "usage_limit": 500,
        "per_user_limit": 3,
        "funding_source": "PLATFORM",
        "merchant_funding_pct": Decimal("0.00"),
        "is_stackable": True,
        "stack_group": "CART_PROMO",
    },
    {
        "code": "ONDC150",
        "description": "Flat INR 150 off on Bharat Electronics ONDC items above INR 1,999",
        "merchant_code": "bharat-electronics-ondc",
        "scope": "MERCHANT",
        "category_slug": None,
        "discount_type": "FLAT",
        "discount_value": Decimal("150.00"),
        "max_discount_amount": Decimal("150.00"),
        "min_order_amount": Decimal("1999.00"),
        "usage_limit": 300,
        "per_user_limit": 3,
        "funding_source": "MERCHANT",
        "merchant_funding_pct": Decimal("100.00"),
        "is_stackable": True,
        "stack_group": "MERCHANT_PROMO",
    },
    {
        "code": "FREEDEL49",
        "description": "Flat INR 49 delivery waiver on orders above INR 299",
        "merchant_code": None,
        "scope": "CART",
        "category_slug": None,
        "discount_type": "FLAT",
        "discount_value": Decimal("49.00"),
        "max_discount_amount": Decimal("49.00"),
        "min_order_amount": Decimal("299.00"),
        "usage_limit": 2000,
        "per_user_limit": 10,
        "funding_source": "PLATFORM",
        "merchant_funding_pct": Decimal("0.00"),
        "is_stackable": True,
        "stack_group": "DELIVERY_PROMO",
    },
    {
        "code": "D2C100",
        "description": "Flat INR 100 merchant offer on DesiStyle Direct D2C items above INR 799",
        "merchant_code": "desistyle-d2c",
        "scope": "MERCHANT",
        "category_slug": None,
        "discount_type": "FLAT",
        "discount_value": Decimal("100.00"),
        "max_discount_amount": Decimal("100.00"),
        "min_order_amount": Decimal("799.00"),
        "usage_limit": 400,
        "per_user_limit": 3,
        "funding_source": "MERCHANT",
        "merchant_funding_pct": Decimal("100.00"),
        "is_stackable": True,
        "stack_group": "MERCHANT_PROMO_D2C",
    },
    {
        "code": "FOOTWEAR5",
        "description": "5% shared platform+merchant discount up to INR 200 on Footwear items",
        "merchant_code": None,
        "scope": "PRODUCT",
        "category_slug": "footwear",
        "discount_type": "PERCENTAGE",
        "discount_value": Decimal("5.00"),
        "max_discount_amount": Decimal("200.00"),
        "min_order_amount": Decimal("500.00"),
        "usage_limit": 500,
        "per_user_limit": 4,
        "funding_source": "SHARED",
        "merchant_funding_pct": Decimal("50.00"),
        "is_stackable": True,
        "stack_group": "PRODUCT_PROMO",
    },
    {
        "code": "EXPIRED99",
        "description": "Expired seasonal offer for deterministic rejection testing",
        "merchant_code": None,
        "scope": "CART",
        "category_slug": None,
        "discount_type": "FLAT",
        "discount_value": Decimal("99.00"),
        "max_discount_amount": Decimal("99.00"),
        "min_order_amount": Decimal("100.00"),
        "usage_limit": 100,
        "per_user_limit": 1,
        "funding_source": "PLATFORM",
        "merchant_funding_pct": Decimal("0.00"),
        "is_stackable": False,
        "stack_group": None,
        "expired_days_ago": 10,
    },
]

AGENT_DEFINITIONS_DATA: list[dict[str, str]] = [
    {
        "name": "discovery_agent",
        "display_name": "Product Discovery Agent",
        "description": (
            "Executes hybrid pgvector + lexical catalog discovery with preference filtering."
        ),
        "agent_type": "DISCOVERY",
    },
    {
        "name": "comparison_agent",
        "display_name": "Cross-Merchant Comparison Agent",
        "description": (
            "Compares prices, GST, ratings, and delivery SLAs across ONDC, D2C, and Shopify."
        ),
        "agent_type": "COMPARISON",
    },
    {
        "name": "cart_guardrail_agent",
        "display_name": "Cart & Guardrail Agent",
        "description": (
            "Manages multi-merchant universal cart mutations through deterministic guardrails."
        ),
        "agent_type": "CART_GUARDRAIL",
    },
    {
        "name": "checkout_agent",
        "display_name": "Checkout Orchestration Agent",
        "description": (
            "Coordinates address selection, coupon optimization, and idempotent order creation."
        ),
        "agent_type": "CHECKOUT",
    },
    {
        "name": "order_tracking_agent",
        "display_name": "Order Tracking Agent",
        "description": "Provides real-time shipment status updates across merchants.",
        "agent_type": "ORDER_TRACKING",
    },
    {
        "name": "returns_agent",
        "display_name": "Returns & Refund Agent",
        "description": (
            "Automates return eligibility checks, reverse pickup scheduling, and refund tracking."
        ),
        "agent_type": "RETURNS",
    },
]


async def seed_database(session: AsyncSession) -> dict[str, int]:
    """Idempotently populate demo merchants, categories, 30 products, users, and coupons."""
    counts: dict[str, int] = {}

    # 1. Seed Merchants + Integrations + Settings
    merchants_by_code: dict[str, Merchant] = {}
    for m_data in MERCHANTS_DATA:
        existing = (
            await session.execute(select(Merchant).where(Merchant.code == m_data["code"]))
        ).scalar_one_or_none()
        if existing is None:
            merchant = Merchant(
                code=m_data["code"],
                name=m_data["name"],
                legal_name=m_data["legal_name"],
                integration_type=m_data["integration_type"],
                gstin=m_data["gstin"],
                support_email=m_data["support_email"],
                support_phone=m_data["support_phone"],
                website_url=m_data["website_url"],
                rating=m_data["rating"],
                status="ACTIVE",
                is_verified=True,
            )
            session.add(merchant)
            await session.flush()

            session.add(
                MerchantIntegration(
                    merchant_id=merchant.id,
                    integration_type=m_data["integration_type"],
                    external_merchant_id=f"EXT-{m_data['code'].upper()}",
                    base_url=m_data["website_url"],
                    auth_scheme=(
                        "BECKN_SIGNATURE" if m_data["integration_type"] == "ONDC" else "API_KEY"
                    ),
                    status="ACTIVE",
                    config_json={"region": "ap-south-1", "demo": True},
                )
            )
            session.add(
                MerchantSetting(
                    merchant_id=merchant.id,
                    default_currency="INR",
                    default_gst_rate_pct=Decimal("18.00"),
                    free_delivery_threshold_inr=m_data["free_delivery_threshold"],
                    standard_delivery_charge_inr=m_data["delivery_charge"],
                    return_window_days=7,
                    settlement_cycle_days=2,
                    platform_commission_pct=Decimal("5.00"),
                    serviceable_pincodes_json=[
                        "400001",
                        "400050",
                        "400051",
                        "560001",
                        "560038",
                        "110001",
                    ],
                )
            )
            merchants_by_code[m_data["code"]] = merchant
        else:
            merchants_by_code[m_data["code"]] = existing

    # 2. Seed 5 Categories
    categories_by_slug: dict[str, ProductCategory] = {}
    for c_data in CATEGORIES_DATA:
        existing = (
            await session.execute(
                select(ProductCategory).where(ProductCategory.slug == c_data["slug"])
            )
        ).scalar_one_or_none()
        if existing is None:
            cat = ProductCategory(
                slug=c_data["slug"],
                name=c_data["name"],
                description=c_data["description"],
                display_order=c_data["display_order"],
                is_active=True,
            )
            session.add(cat)
            await session.flush()
            categories_by_slug[c_data["slug"]] = cat
        else:
            categories_by_slug[c_data["slug"]] = existing

    # 3. Seed 2 Demo Users with Profiles, Addresses, Preferences, and Consents
    users_by_email: dict[str, User] = {}
    now = utc_now()
    for u_data in DEMO_USERS_DATA:
        existing = (
            await session.execute(select(User).where(User.email == u_data["email"]))
        ).scalar_one_or_none()
        if existing is None:
            user = User(
                full_name=u_data["full_name"],
                email=u_data["email"],
                phone=u_data["phone"],
                preferred_language=u_data["preferred_language"],
                is_active=True,
            )
            session.add(user)
            await session.flush()

            session.add(UserProfile(user_id=user.id, **u_data["profile"]))
            for addr in u_data["addresses"]:
                session.add(UserAddress(user_id=user.id, **addr))
            session.add(UserPreference(user_id=user.id, **u_data["preferences"]))
            for consent_type, granted in u_data["consents"]:
                session.add(
                    UserConsent(
                        user_id=user.id,
                        consent_type=consent_type,
                        consent_version="v1.0",
                        granted=granted,
                        granted_at=now if granted else None,
                        revoked_at=None if granted else now,
                        source_channel="web",
                    )
                )
            users_by_email[u_data["email"]] = user
        else:
            users_by_email[u_data["email"]] = existing

    # 4. Seed 30 Products, 60 Variants, Multi-Merchant Prices, Inventory, Specs & Reviews
    merchant_list = [merchants_by_code[m["code"]] for m in MERCHANTS_DATA]
    merchant_meta = {m["code"]: m for m in MERCHANTS_DATA}
    aarav = users_by_email["aarav.sharma@example.in"]
    priya = users_by_email["priya.nair@example.in"]

    first_seeded_product_variant: tuple[Product, ProductVariant, Merchant] | None = None

    for idx, p_data in enumerate(PRODUCTS_CATALOG):
        category = categories_by_slug[p_data["category"]]
        primary_merchant = merchant_list[idx % len(merchant_list)]

        product = (
            await session.execute(select(Product).where(Product.slug == p_data["slug"]))
        ).scalar_one_or_none()

        if product is None:
            product = Product(
                category_id=category.id,
                primary_merchant_id=primary_merchant.id,
                slug=p_data["slug"],
                name=p_data["name"],
                brand=p_data["brand"],
                short_description=(
                    f"Authentic {p_data['brand']} {p_data['name']} across verified Indian sellers."
                ),
                description=(
                    f"{p_data['name']} by {p_data['brand']}. Supplied with GST invoice, "
                    "pan-India serviceable delivery, and multi-merchant price transparency in INR."
                ),
                hsn_code=p_data["hsn"],
                gst_rate_pct=p_data["gst"],
                average_rating=Decimal("4.50"),
                review_count=2,
                is_active=True,
                metadata_json={"country_of_origin": "India", "demo_seed": True},
            )
            session.add(product)
            await session.flush()

            session.add(
                ProductImage(
                    product_id=product.id,
                    image_url=f"https://cdn.agenticcommerce.example.in/products/{p_data['slug']}/main.jpg",
                    alt_text=p_data["name"],
                    display_order=0,
                    is_primary=True,
                )
            )
            for attr_key, attr_val in p_data["attrs"].items():
                session.add(
                    ProductAttribute(
                        product_id=product.id,
                        attribute_key=attr_key,
                        attribute_value=attr_val,
                        attribute_group="Specifications",
                        is_filterable=True,
                    )
                )

            # Seed 2 verified shopper reviews per product
            session.add(
                ProductReview(
                    product_id=product.id,
                    user_id=aarav.id,
                    merchant_id=primary_merchant.id,
                    rating=5 if idx % 2 == 0 else 4,
                    title="Great value and fast delivery",
                    comment=(
                        f"Genuine {p_data['brand']} quality. "
                        "Arrived neatly packed with GST invoice."
                    ),
                    is_verified_purchase=True,
                    helpful_count=3 + (idx % 5),
                )
            )
            session.add(
                ProductReview(
                    product_id=product.id,
                    user_id=priya.id,
                    merchant_id=merchant_list[(idx + 1) % len(merchant_list)].id,
                    rating=4 if idx % 3 == 0 else 5,
                    title="Matches specifications accurately",
                    comment=(
                        f"Really happy with the {p_data['name']}. Smooth multi-merchant comparison."
                    ),
                    is_verified_purchase=True,
                    helpful_count=2 + (idx % 4),
                )
            )

        # Variants + Multi-Merchant Prices + Inventory
        # Each variant is offered by 2 or 3 merchants at DIFFERENT INR prices!
        for v_idx, (sku, variant_name, size, color) in enumerate(p_data["variants"]):
            variant = (
                await session.execute(select(ProductVariant).where(ProductVariant.sku == sku))
            ).scalar_one_or_none()
            if variant is None:
                variant = ProductVariant(
                    product_id=product.id,
                    sku=sku,
                    variant_name=variant_name,
                    size=size,
                    color=color,
                    weight_grams=250 + (idx * 25),
                    barcode=f"8901234{idx:02d}{v_idx:02d}9",
                    attributes_json={"size": size, "color": color},
                    is_active=True,
                )
                session.add(variant)
                await session.flush()

            # Offer on 2 merchants (or all 3 for first 10 products) with different INR prices
            offer_merchants = (
                merchant_list
                if idx < 10
                else [merchant_list[idx % 3], merchant_list[(idx + 1) % 3]]
            )
            for m_obj in offer_merchants:
                m_cfg = merchant_meta[m_obj.code]
                existing_price = (
                    await session.execute(
                        select(ProductPrice).where(
                            ProductPrice.product_variant_id == variant.id,
                            ProductPrice.merchant_id == m_obj.id,
                        )
                    )
                ).scalar_one_or_none()
                if existing_price is None:
                    mrp = p_data["mrp"]
                    adjusted_price = (p_data["price"] * m_cfg["price_multiplier"]).quantize(
                        TWO_PLACES, rounding=ROUND_HALF_UP
                    )
                    if adjusted_price > mrp:
                        adjusted_price = mrp
                    session.add(
                        ProductPrice(
                            product_variant_id=variant.id,
                            merchant_id=m_obj.id,
                            currency="INR",
                            mrp=mrp,
                            selling_price=adjusted_price,
                            discount_pct=_discount_pct(mrp, adjusted_price),
                            gst_inclusive=True,
                            is_active=True,
                        )
                    )

                existing_inv = (
                    await session.execute(
                        select(Inventory).where(
                            Inventory.product_variant_id == variant.id,
                            Inventory.merchant_id == m_obj.id,
                        )
                    )
                ).scalar_one_or_none()
                if existing_inv is None:
                    session.add(
                        Inventory(
                            product_variant_id=variant.id,
                            merchant_id=m_obj.id,
                            stock_quantity=25 + ((idx + v_idx) % 40),
                            reserved_quantity=0,
                            reorder_level=5,
                            warehouse_code=m_cfg["warehouse_code"],
                            warehouse_pincode=m_cfg["warehouse_pincode"],
                            last_synced_at=now,
                        )
                    )

            if first_seeded_product_variant is None:
                first_seeded_product_variant = (product, variant, offer_merchants[0])

    # 5. Seed Sample Coupons
    for c_data in COUPONS_DATA:
        existing_coupon = (
            await session.execute(select(Coupon).where(Coupon.code == c_data["code"]))
        ).scalar_one_or_none()
        valid_until = (
            now - timedelta(days=int(c_data["expired_days_ago"]))
            if c_data.get("expired_days_ago")
            else None
        )
        if existing_coupon is None:
            m_id = (
                merchants_by_code[c_data["merchant_code"]].id if c_data["merchant_code"] else None
            )
            session.add(
                Coupon(
                    code=c_data["code"],
                    description=c_data["description"],
                    merchant_id=m_id,
                    scope=c_data.get("scope", "CART"),
                    category_slug=c_data.get("category_slug"),
                    discount_type=c_data["discount_type"],
                    discount_value=c_data["discount_value"],
                    max_discount_amount=c_data["max_discount_amount"],
                    min_order_amount=c_data["min_order_amount"],
                    currency="INR",
                    valid_until=valid_until,
                    usage_limit=c_data["usage_limit"],
                    per_user_limit=c_data.get("per_user_limit"),
                    funding_source=c_data.get("funding_source", "PLATFORM"),
                    merchant_funding_pct=c_data.get("merchant_funding_pct", Decimal("0.00")),
                    is_stackable=bool(c_data.get("is_stackable", False)),
                    stack_group=c_data.get("stack_group"),
                    is_active=True,
                )
            )
        else:
            existing_coupon.scope = c_data.get("scope", existing_coupon.scope)
            existing_coupon.category_slug = c_data.get("category_slug")
            existing_coupon.per_user_limit = c_data.get("per_user_limit")
            existing_coupon.funding_source = c_data.get(
                "funding_source", existing_coupon.funding_source
            )
            existing_coupon.merchant_funding_pct = c_data.get(
                "merchant_funding_pct", existing_coupon.merchant_funding_pct
            )
            existing_coupon.is_stackable = bool(c_data.get("is_stackable", False))
            existing_coupon.stack_group = c_data.get("stack_group")
            if valid_until is not None:
                existing_coupon.valid_until = valid_until

    # 6. Seed Agent Definitions
    for a_data in AGENT_DEFINITIONS_DATA:
        existing_agent = (
            await session.execute(
                select(AgentDefinition).where(AgentDefinition.name == a_data["name"])
            )
        ).scalar_one_or_none()
        if existing_agent is None:
            session.add(AgentDefinition(**a_data, is_active=True))

    # 7. Seed 1 Sample Order + Payment for Aarav Sharma (idempotent by order_number)
    sample_order_num = "ORD-DEMO-2026-0001"
    existing_order = (
        await session.execute(select(Order).where(Order.order_number == sample_order_num))
    ).scalar_one_or_none()
    if existing_order is None and first_seeded_product_variant is not None:
        p_obj, v_obj, m_obj = first_seeded_product_variant
        aarav_addr = (
            await session.execute(
                select(UserAddress).where(
                    UserAddress.user_id == aarav.id, UserAddress.is_default.is_(True)
                )
            )
        ).scalar_one_or_none()
        price_row = (
            await session.execute(
                select(ProductPrice).where(
                    ProductPrice.product_variant_id == v_obj.id,
                    ProductPrice.merchant_id == m_obj.id,
                )
            )
        ).scalar_one()

        unit_price = price_row.selling_price
        taxable = unit_price / (Decimal("1") + (p_obj.gst_rate_pct / Decimal("100")))
        gst_amt = (unit_price - taxable).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        order = Order(
            order_number=sample_order_num,
            user_id=aarav.id,
            shipping_address_id=aarav_addr.id if aarav_addr else None,
            shipping_address_snapshot={
                "recipient_name": aarav.full_name,
                "city": "Mumbai",
                "state": "Maharashtra",
                "pincode": "400050",
                "country": "India",
            },
            status="CONFIRMED",
            currency="INR",
            subtotal_amount=unit_price,
            discount_amount=Decimal("0.00"),
            gst_amount=gst_amt,
            delivery_charge=Decimal("0.00"),
            total_amount=unit_price,
            idempotency_key="idem_seed_order_demo_0001",
            notes="Demo seeded order for API verification",
        )
        session.add(order)
        await session.flush()

        session.add(
            OrderItem(
                order_id=order.id,
                merchant_id=m_obj.id,
                product_id=p_obj.id,
                product_variant_id=v_obj.id,
                product_name_snapshot=p_obj.name,
                sku_snapshot=v_obj.sku,
                quantity=1,
                unit_price=unit_price,
                gst_rate_pct=p_obj.gst_rate_pct,
                gst_amount=gst_amt,
                line_total=unit_price,
                currency="INR",
                item_status="CONFIRMED",
            )
        )
        session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=None,
                to_status="CREATED",
                changed_by_type="SYSTEM",
                reason="Seeded demo order created",
            )
        )
        session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status="CREATED",
                to_status="CONFIRMED",
                changed_by_type="SYSTEM",
                reason="Demo UPI payment captured",
            )
        )
        session.add(
            Shipment(
                order_id=order.id,
                merchant_id=m_obj.id,
                tracking_number="BLUEDART-IN-99887766",
                carrier_name="Blue Dart Express",
                status="PACKED",
            )
        )
        session.add(
            Payment(
                order_id=order.id,
                user_id=aarav.id,
                provider="RAZORPAY",
                payment_method="UPI",
                razorpay_order_id="order_demo_seed_0001",
                provider_payment_id="pay_demo_seed_0001",
                transaction_reference="TXN-DEMO-SEED-0001",
                idempotency_key="idem_seed_payment_demo_0001",
                amount=unit_price,
                currency="INR",
                status="CAPTURED",
                upi_vpa_masked="aa***@okhdfcbank",
                captured_at=now,
            )
        )

    # 7b. Populate cached pgvector embeddings for all seeded products (skips unchanged hashes)
    embedding_provider = EmbeddingProvider(Settings())
    all_products_rows = (
        (await session.execute(select(Product).where(Product.deleted_at.is_(None)))).scalars().all()
    )
    for prod_row in all_products_rows:
        cat_row = await session.get(ProductCategory, prod_row.category_id)
        attr_rows = (
            (
                await session.execute(
                    select(ProductAttribute).where(ProductAttribute.product_id == prod_row.id)
                )
            )
            .scalars()
            .all()
        )
        await ensure_product_embedding(
            prod_row,
            category_name=cat_row.name if cat_row else None,
            attributes={a.attribute_key: a.attribute_value for a in attr_rows},
            embedding_provider=embedding_provider,
        )

    await session.commit()

    # Collect verified row counts
    for label, model in [
        ("merchants", Merchant),
        ("product_categories", ProductCategory),
        ("products", Product),
        ("product_variants", ProductVariant),
        ("product_prices", ProductPrice),
        ("inventory", Inventory),
        ("product_reviews", ProductReview),
        ("users", User),
        ("user_addresses", UserAddress),
        ("user_preferences", UserPreference),
        ("coupons", Coupon),
        ("agent_definitions", AgentDefinition),
        ("orders", Order),
        ("payments", Payment),
    ]:
        counts[label] = int(
            (await session.execute(select(func.count()).select_from(model))).scalar_one()
        )

    return counts


async def _main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    db = DatabaseManager(settings)
    try:
        async with db.session_factory() as session:
            counts = await seed_database(session)
            logger.info("Seed completed cleanly. Current table counts: %s", counts)
            for k, v in counts.items():
                print(f"  {k}: {v}")
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
