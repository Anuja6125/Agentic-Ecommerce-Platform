# Multimodal Visual Product Discovery

This document explains how uploaded shopping images are validated, sanitized, parsed into structured visual attributes, and matched against the existing Step 4 Hybrid Product Catalog — without duplicating catalog tables or fabricating exact visual matches.

## 1. Visual Search Pipeline

```mermaid
flowchart LR
    UP["Image Upload (JPEG / PNG / WEBP)"]
    VAL["Format, Size & Dimension Validation"]
    EXIF["EXIF & Metadata Stripping (APP1/COM, eXIf/tEXt/iTXt/zTXt)"]
    VIS["ImageUnderstandingProvider (LiteLLM Vision or LocalDemo Fallback)"]
    ATTR["Strict Pydantic VisualAttributes (extra='forbid', No Face/PII)"]
    HYB["Step 4 HybridSearchEngine (PostgreSQL FTS + pgvector)"]
    OUT["Ranked Matches + Live INR Price/Stock + Similarity Notice + Add-to-Cart"]

    UP --> VAL --> EXIF --> VIS --> ATTR --> HYB --> OUT
```

## 2. Supported Inputs & Security Validation (`media_security.py`)

- **Allowed Formats**: `image/jpeg`, `image/png`, `image/webp` (validated via both MIME type and binary magic bytes). Unsupported formats such as `image/gif` or `image/svg+xml` are rejected with HTTP `415`.
- **Size & Dimension Limits**: Enforced via `VISION_MAX_IMAGE_BYTES` (default 5 MiB) and `VISION_MAX_IMAGE_DIMENSION_PX` (default 4096 × 4096 px). Oversized files return HTTP `413`; malformed headers or extreme dimensions return HTTP `422`.
- **Pure-Python EXIF / Metadata Stripping**:
  - **JPEG**: Strips `APP1` (`Exif` / XMP), `APP2` (ICC), `APP13` (IPTC), and `COM` segments before vision processing.
  - **PNG**: Strips `eXIf`, `tEXt`, `iTXt`, and `zTXt` chunks before vision processing.
  - **WEBP**: Strips `EXIF` and `XMP ` RIFF chunks before vision processing.
- **No Face Recognition or PII Extraction**: `VisualAttributes` uses `ConfigDict(extra="forbid")` and explicitly excludes face identifiers, biometric attributes, or personal details.

## 3. Structured Attribute Schema (`VisualAttributes`)

| Field | Type | Description |
|---|---|---|
| `category` | `str \| None` | Normalized catalog category (e.g., `footwear`, `apparel`, `electronics`, `home_kitchen`, `accessories`) |
| `brand` | `str \| None` | Detected brand name if visibly identifiable |
| `color` | `str \| None` | Dominant color name |
| `pattern` | `str \| None` | Surface pattern (e.g., `solid`, `striped`, `printed`) |
| `material` | `str \| None` | Material cue (e.g., `mesh`, `cotton`, `leather`, `steel`) |
| `silhouette` | `str \| None` | Shape or form factor (e.g., `low-top sneaker`, `kurta`, `over-ear`) |
| `style` | `str \| None` | Usage/style tag (e.g., `athletic`, `casual`, `ethnic`, `formal`) |
| `visible_model_identifier` | `str \| None` | Visible SKU/model code if present |
| `specifications` | `dict[str, str]` | Additional normalized key-value specs |
| `search_keywords` | `list[str]` | Search terms fed to Step 4 `HybridSearchEngine` |
| `confidence` | `float` | Extraction confidence `[0.0, 1.0]` |

## 4. Integration with Step 4 Hybrid Catalog & MCP Tools

- Visual search queries the **existing** `HybridSearchEngine` directly using extracted `search_keywords`, `category`, and optional `max_price` filter. No separate visual catalog exists.
- Every matched product returns live PostgreSQL selling price (INR `Decimal`), MRP, stock availability, merchant details, explainable `match_explanation`, `match_confidence`, and a ready-to-use `add_to_cart_payload`.
- Every response includes an explicit `similarity_notice` confirming that results are catalog similarity matches rather than guaranteed exact visual matches.
- Two read-only MCP tools (`mutating=False`) are exposed in `MCP_TOOL_REGISTRY`:
  - `extract_visual_attributes`
  - `visual_product_search`
