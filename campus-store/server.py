#!/usr/bin/env python3
"""Campus Store MCP Server — inventory tools with security hardening."""

import collections
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer as FastMCP  # mcp v2
except ImportError:
    from mcp.server.fastmcp import FastMCP  # mcp v1

# ---------------------------------------------------------------------------
# Audit logger
# ---------------------------------------------------------------------------

LOG_PATH = Path(__file__).parent / "audit.log"
# Rotate at 5 MB, keep 5 backups → max ~25 MB total on disk
_audit_logger = logging.getLogger("campus-store.audit")
_audit_logger.setLevel(logging.INFO)
_audit_handler = logging.handlers.RotatingFileHandler(
    LOG_PATH, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
_audit_handler.setFormatter(logging.Formatter("%(message)s"))
_audit_logger.addHandler(_audit_handler)
_audit_logger.propagate = False  # don't double-log to stderr


def _audit(tool: str, args: dict, outcome: str, detail: str = "") -> None:
    """Write a structured audit log entry."""
    # Redact api_key from logged args
    safe_args = {k: ("***" if k == "api_key" else v) for k, v in args.items()}
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "args": safe_args,
        "outcome": outcome,  # "ok" | "error" | "denied" | "rate_limited"
        "detail": detail,
    }
    _audit_logger.info(json.dumps(entry))


# ---------------------------------------------------------------------------
# Rate limiting  (sliding-window, in-process, thread-safe)
# ---------------------------------------------------------------------------

def _env_int(name: str, default: int) -> int:
    """Read an integer from an env var, falling back to default."""
    try:
        return int(os.environ.get(name, default))
    except (ValueError, TypeError):
        return default


# Limits: (max_calls, window_seconds) — override via environment variables:
#   CAMPUS_STORE_RATE_READ=60   CAMPUS_STORE_RATE_WRITE=20   CAMPUS_STORE_RATE_ADD=10
_RATE_LIMITS: dict[str, tuple[int, int]] = {
    "default":          (_env_int("CAMPUS_STORE_RATE_READ",  60), 60),
    "update_stock":     (_env_int("CAMPUS_STORE_RATE_WRITE", 20), 60),
    "add_product":      (_env_int("CAMPUS_STORE_RATE_ADD",   10), 60),
    "delete_product":   (_env_int("CAMPUS_STORE_RATE_WRITE", 20), 60),
    "update_product_info": (_env_int("CAMPUS_STORE_RATE_WRITE", 20), 60),
}

# caller key → deque of timestamps
_rate_buckets: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_rate_lock = threading.Lock()


def _check_rate_limit(tool: str, caller: str = "default") -> str | None:
    """Return an error string if rate limit exceeded, else None."""
    max_calls, window = _RATE_LIMITS.get(tool, _RATE_LIMITS["default"])
    bucket_key = f"{caller}:{tool}"
    now = time.monotonic()
    cutoff = now - window
    with _rate_lock:
        dq = _rate_buckets[bucket_key]
        # Evict timestamps outside the window
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= max_calls:
            return (
                f"Rate limit exceeded for '{tool}': "
                f"max {max_calls} calls per {window}s. Please wait and retry."
            )
        dq.append(now)
    return None


# ---------------------------------------------------------------------------
# API key authentication  (constant-time comparison + lockout)
# ---------------------------------------------------------------------------

# Set CAMPUS_STORE_API_KEY in the environment to enable auth.
# Without it the server runs in open mode (dev/local only).
_API_KEY = os.environ.get("CAMPUS_STORE_API_KEY", "")

# Failed auth tracking: ip/caller → (fail_count, first_fail_ts)
_auth_failures: dict[str, list] = collections.defaultdict(lambda: [0, 0.0])
_auth_lock = threading.Lock()
_MAX_AUTH_FAILURES = 10        # lock out after this many consecutive failures
_AUTH_LOCKOUT_SECONDS = 300    # 5-minute lockout window


def _check_api_key(api_key: str, caller: str = "default") -> str | None:
    """Return an error string if the key is wrong, else None.

    Uses constant-time comparison to prevent timing attacks.
    Locks out callers after repeated failures.
    """
    if not _API_KEY:
        return None  # Auth not configured — open/dev mode

    with _auth_lock:
        record = _auth_failures[caller]
        fail_count, first_fail_ts = record
        # Check lockout
        if fail_count >= _MAX_AUTH_FAILURES:
            elapsed = time.monotonic() - first_fail_ts
            if elapsed < _AUTH_LOCKOUT_SECONDS:
                remaining = int(_AUTH_LOCKOUT_SECONDS - elapsed)
                return f"Too many failed attempts. Try again in {remaining}s."
            else:
                # Reset after lockout period
                record[0] = 0
                record[1] = 0.0

    if not api_key:
        return "API key required. Pass your key in the api_key argument."

    # Constant-time comparison — prevents timing side-channel
    expected = _API_KEY.encode()
    provided = api_key.encode()
    if not hmac.compare_digest(
        hashlib.sha256(expected).digest(),
        hashlib.sha256(provided).digest(),
    ):
        with _auth_lock:
            record = _auth_failures[caller]
            if record[0] == 0:
                record[1] = time.monotonic()
            record[0] += 1
        return "Invalid API key."

    # Success — reset failure counter
    with _auth_lock:
        _auth_failures[caller] = [0, 0.0]
    return None


# ---------------------------------------------------------------------------
# Input sanitization
# ---------------------------------------------------------------------------

_MAX_STRING_LEN = 500          # max length for any string argument
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # keep \t \n \r


def _sanitize(value: str, field: str = "input") -> tuple[str, str | None]:
    """Strip dangerous characters and enforce length limits.

    Returns (cleaned_value, error_or_None).
    """
    if not isinstance(value, str):
        return str(value), None
    if len(value) > _MAX_STRING_LEN:
        return "", f"'{field}' exceeds maximum length of {_MAX_STRING_LEN} characters."
    cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
    return cleaned, None


def _sanitize_int(value: int, field: str, min_val: int = 0, max_val: int = 10_000) -> str | None:
    """Validate integer is within allowed range."""
    if not isinstance(value, int) or isinstance(value, bool):
        return f"'{field}' must be an integer."
    if value < min_val or value > max_val:
        return f"'{field}' must be between {min_val} and {max_val}."
    return None


def _sanitize_float(value: float, field: str, min_val: float = 0.0, max_val: float = 99_999.0) -> str | None:
    """Validate float is within allowed range."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return f"'{field}' must be a number."
    if value < min_val or value > max_val:
        return f"'{field}' must be between {min_val} and {max_val}."
    return None


# ---------------------------------------------------------------------------
# Inventory schema validation
# ---------------------------------------------------------------------------

_REQUIRED_PRODUCT_FIELDS = {"id", "name", "category", "price"}


def _validate_inventory(products: list) -> str | None:
    """Return an error string if any product is malformed, else None."""
    if not isinstance(products, list):
        return "inventory.json 'products' must be an array."
    seen_ids: set[str] = set()
    for i, p in enumerate(products):
        if not isinstance(p, dict):
            return f"Product at index {i} is not an object."
        missing = _REQUIRED_PRODUCT_FIELDS - p.keys()
        if missing:
            return f"Product at index {i} missing required fields: {missing}."
        pid = p.get("id", "")
        if pid in seen_ids:
            return f"Duplicate product ID '{pid}' at index {i}."
        seen_ids.add(pid)
        if not isinstance(p.get("price"), (int, float)):
            return f"Product '{pid}' has invalid price."
    return None


# ---------------------------------------------------------------------------
# Load / save inventory
# ---------------------------------------------------------------------------

INVENTORY_PATH = Path(__file__).parent / "inventory.json"


def load_inventory() -> list[dict]:
    """Load and return the products list from inventory.json."""
    with INVENTORY_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    products = data["products"]
    err = _validate_inventory(products)
    if err:
        raise ValueError(f"inventory.json validation failed: {err}")
    return products


def save_inventory(products: list[dict]) -> None:
    """Write the products list back to inventory.json atomically."""
    tmp = INVENTORY_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump({"products": products}, f, indent=2, ensure_ascii=False)
    tmp.replace(INVENTORY_PATH)


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = FastMCP("campus-store")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def search_products(query: str) -> str:
    """Search the campus store inventory by keyword.

    Returns matching products with their ID, name, category, and available
    variants. Use this first to resolve an ambiguous product reference before
    checking stock.

    Args:
        query: Free-text search term, e.g. 'hoodie', 'cap', 'notebook'.
    """
    rl_err = _check_rate_limit("search_products")
    if rl_err:
        _audit("search_products", {"query": query}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    query, san_err = _sanitize(query, "query")
    if san_err:
        _audit("search_products", {"query": query}, "error", san_err)
        return json.dumps({"error": san_err})

    q = query.lower().strip()
    if not q:
        _audit("search_products", {"query": query}, "error", "empty query")
        return json.dumps({"error": "Search query cannot be empty."})
    results = []
    for product in load_inventory():
        searchable = " ".join([
            product["name"],
            product["category"],
            product.get("description", ""),
            " ".join(product.get("tags", [])),
        ]).lower()
        if q in searchable:
            results.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "price": product.get("price"),
                "sale_price": product.get("sale_price"),
                "rating": product.get("rating"),
                "variants": [v["name"] for v in product.get("variants", [])],
                "tags": product.get("tags", []),
            })
    if not results:
        _audit("search_products", {"query": query}, "ok", "no results")
        return json.dumps({
            "results": [],
            "message": f"No products found matching '{query}'. Try a broader term or use list_categories to browse.",
        })
    _audit("search_products", {"query": query}, "ok", f"{len(results)} results")
    return json.dumps({"results": results, "count": len(results)}, indent=2)


@mcp.tool()
def get_product_stock(product_id: str, variant: str = "") -> str:
    """Return the current stock level for a specific product.

    Supply the product ID from search_products. Optionally supply a variant
    (e.g. 'L', 'ruled') to check a single size or style.

    Args:
        product_id: Product ID as returned by search_products.
        variant: Optional variant name (size, colour, style).
    """
    rl_err = _check_rate_limit("get_product_stock")
    if rl_err:
        _audit("get_product_stock", {"product_id": product_id, "variant": variant}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    product_id, e1 = _sanitize(product_id, "product_id")
    variant, e2 = _sanitize(variant, "variant")
    if e1 or e2:
        err = e1 or e2
        _audit("get_product_stock", {"product_id": product_id, "variant": variant}, "error", err)
        return json.dumps({"error": err})

    pid = product_id.strip().lower()
    if not pid:
        _audit("get_product_stock", {"product_id": product_id, "variant": variant}, "error", "empty product_id")
        return json.dumps({"error": "product_id cannot be empty."})
    for product in load_inventory():
        if product["id"].lower() == pid:
            stock: dict[str, int] = product.get("stock", {})
            if not stock:
                return json.dumps({
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "message": "No stock information available for this product.",
                })
            if variant:
                v = variant.strip()
                # Exact match first, then case-insensitive fallback
                matched_key = v if v in stock else next(
                    (k for k in stock if k.lower() == v.lower()), None
                )
                if matched_key is None:
                    available = list(stock.keys())
                    return json.dumps({
                        "error": f"Variant '{variant}' not found for product '{product_id}'.",
                        "available_variants": available,
                    })
                return json.dumps({
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "variant": matched_key,
                    "stock_level": stock[matched_key],
                    "in_stock": stock[matched_key] > 0,
                })
            # All variants
            return json.dumps({
                "product_id": product["id"],
                "product_name": product["name"],
                "stock": stock,
                "in_stock": any(qty > 0 for qty in stock.values()),
                "total_units": sum(stock.values()),
                "out_of_stock_variants": [k for k, v in stock.items() if v == 0],
            })
    _audit("get_product_stock", {"product_id": product_id, "variant": variant}, "error", "not found")
    return json.dumps({
        "error": f"Product '{product_id}' not found.",
        "suggestion": "Use search_products or get_all_products to find valid product IDs.",
    })


@mcp.tool()
def get_product_info(product_id: str) -> str:
    """Return full details for a product: name, category, description, price, variants,
    pricing tiers, rating, tags, and related products.

    Use when a customer asks about sizing options, price, discounts, or product description.

    Args:
        product_id: Product ID as returned by search_products.
    """
    rl_err = _check_rate_limit("get_product_info")
    if rl_err:
        _audit("get_product_info", {"product_id": product_id}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    product_id, san_err = _sanitize(product_id, "product_id")
    if san_err:
        _audit("get_product_info", {"product_id": product_id}, "error", san_err)
        return json.dumps({"error": san_err})

    pid = product_id.strip().lower()
    if not pid:
        _audit("get_product_info", {"product_id": product_id}, "error", "empty product_id")
        return json.dumps({"error": "product_id cannot be empty."})
    for product in load_inventory():
        if product["id"].lower() == pid:
            result = {
                "id": product["id"],
                "sku": product.get("sku"),
                "name": product["name"],
                "category": product["category"],
                "description": product.get("description", ""),
                "price": product.get("price"),
                "member_price": product.get("member_price"),
                "bulk_price": product.get("bulk_price"),
                "sale_price": product.get("sale_price"),
                "sale_ends": product.get("sale_ends"),
                "rating": product.get("rating"),
                "tags": product.get("tags", []),
                "variants": product.get("variants", []),
                "related_products": product.get("related_products", []),
                "image_url": product.get("image_url"),
            }
            # Annotate whether it is currently on sale
            result["on_sale"] = result["sale_price"] is not None
            _audit("get_product_info", {"product_id": product_id}, "ok")
            return json.dumps(result, indent=2)
    _audit("get_product_info", {"product_id": product_id}, "error", "not found")
    return json.dumps({
        "error": f"Product '{product_id}' not found.",
        "suggestion": "Use search_products or get_all_products to find valid product IDs.",
    })


@mcp.tool()
def list_categories() -> str:
    """Return all distinct product categories available in the campus store.

    Use this to discover what types of products are sold before searching.
    """
    rl_err = _check_rate_limit("list_categories")
    if rl_err:
        _audit("list_categories", {}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})
    _audit("list_categories", {}, "ok")
    categories: dict[str, int] = {}
    for product in load_inventory():
        cat = product["category"]
        categories[cat] = categories.get(cat, 0) + 1
    return json.dumps(
        [{"category": cat, "product_count": count} for cat, count in sorted(categories.items())],
        indent=2,
    )


@mcp.tool()
def get_products_by_category(category: str) -> str:
    """Return all products in a given category.

    Args:
        category: Category name, e.g. 'hoodies', 'apparel', 'stationery', 'drinkware',
                  'accessories', 'tech', 'caps'. Partial matches are supported.
    """
    rl_err = _check_rate_limit("get_products_by_category")
    if rl_err:
        _audit("get_products_by_category", {"category": category}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    category, san_err = _sanitize(category, "category")
    if san_err:
        _audit("get_products_by_category", {"category": category}, "error", san_err)
        return json.dumps({"error": san_err})

    if not category.strip():
        _audit("get_products_by_category", {"category": category}, "error", "empty category")
        return json.dumps({"error": "category cannot be empty. Use list_categories to see available categories."})
    cat = category.lower().strip()
    results = []
    for product in load_inventory():
        # Support exact match and partial match (e.g. 'hood' matches 'hoodies')
        if product["category"].lower() == cat or cat in product["category"].lower():
            results.append({
                "id": product["id"],
                "name": product["name"],
                "price": product.get("price"),
                "sale_price": product.get("sale_price"),
                "member_price": product.get("member_price"),
                "rating": product.get("rating"),
                "variants": [v["name"] for v in product.get("variants", [])],
                "tags": product.get("tags", []),
                "on_sale": product.get("sale_price") is not None,
            })
    if not results:
        all_cats = sorted({p["category"] for p in load_inventory()})
        return json.dumps({
            "error": f"No products found in category '{category}'.",
            "available_categories": all_cats,
        })
    return json.dumps({"category": category, "results": results, "count": len(results)}, indent=2)


@mcp.tool()
def get_low_stock(threshold: int = 5) -> str:
    """Return all product variants whose stock level is at or below the threshold.

    Use to identify items that need restocking soon.

    Args:
        threshold: Stock level at or below which a variant is considered low stock. Default is 5.
    """
    rl_err = _check_rate_limit("get_low_stock")
    if rl_err:
        _audit("get_low_stock", {"threshold": threshold}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    int_err = _sanitize_int(threshold, "threshold", min_val=0, max_val=10_000)
    if int_err:
        _audit("get_low_stock", {"threshold": threshold}, "error", int_err)
        return json.dumps({"error": int_err})
    low = []
    for product in load_inventory():
        for variant, qty in product.get("stock", {}).items():
            if qty <= threshold:
                low.append({
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "category": product["category"],
                    "variant": variant,
                    "stock_level": qty,
                    "in_stock": qty > 0,
                })
    low.sort(key=lambda x: x["stock_level"])
    if not low:
        return json.dumps({"message": f"All variants have stock above {threshold}.", "results": []})
    return json.dumps({"threshold": threshold, "results": low, "count": len(low)}, indent=2)


@mcp.tool()
def get_all_products() -> str:
    """Return a summary of every product in the campus store.

    Includes ID, name, category, price, rating, and tags for each product.
    Use when you need a full catalogue overview.
    """
    rl_err = _check_rate_limit("get_all_products")
    if rl_err:
        _audit("get_all_products", {}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})
    _audit("get_all_products", {}, "ok")
    results = []
    for product in load_inventory():
        results.append({
            "id": product["id"],
            "sku": product.get("sku"),
            "name": product["name"],
            "category": product["category"],
            "price": product.get("price"),
            "member_price": product.get("member_price"),
            "sale_price": product.get("sale_price"),
            "on_sale": product.get("sale_price") is not None,
            "rating": product.get("rating"),
            "tags": product.get("tags", []),
            "variants_count": len(product.get("variants", [])),
        })
    return json.dumps({"results": results, "total": len(results)}, indent=2)


@mcp.tool()
def get_sale_items() -> str:
    """Return all products that are currently on sale (have a sale_price set).

    Use when a student asks 'what's on sale?', 'any discounts?', or 'show me deals'.
    """
    rl_err = _check_rate_limit("get_sale_items")
    if rl_err:
        _audit("get_sale_items", {}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})
    _audit("get_sale_items", {}, "ok")
    sales = []
    for product in load_inventory():
        if product.get("sale_price") is not None:
            saving = round(product["price"] - product["sale_price"], 2)
            saving_pct = round((saving / product["price"]) * 100)
            sales.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "original_price": product["price"],
                "sale_price": product["sale_price"],
                "saving": saving,
                "saving_percent": saving_pct,
                "sale_ends": product.get("sale_ends"),
                "rating": product.get("rating"),
                "variants": [v["name"] for v in product.get("variants", [])],
            })
    if not sales:
        return json.dumps({"message": "No items are currently on sale.", "results": []})
    sales.sort(key=lambda x: x["saving_percent"], reverse=True)
    return json.dumps({"results": sales, "count": len(sales)}, indent=2)


@mcp.tool()
def get_price_range(min_price: float = 0.0, max_price: float = 9999.0) -> str:
    """Return all products whose price falls within the given range.

    Use when a student asks 'what can I buy for under $20?' or 'show me items between $10 and $30'.
    Checks both the regular price and sale_price (uses the lower of the two).

    Args:
        min_price: Minimum price (inclusive). Defaults to 0.
        max_price: Maximum price (inclusive). Defaults to no upper limit.
    """
    rl_err = _check_rate_limit("get_price_range")
    if rl_err:
        _audit("get_price_range", {"min_price": min_price, "max_price": max_price}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    for val, field in ((min_price, "min_price"), (max_price, "max_price")):
        ferr = _sanitize_float(val, field, min_val=0.0, max_val=99_999.0)
        if ferr:
            _audit("get_price_range", {"min_price": min_price, "max_price": max_price}, "error", ferr)
            return json.dumps({"error": ferr})

    if min_price > max_price:
        err = f"min_price ({min_price}) cannot be greater than max_price ({max_price})."
        _audit("get_price_range", {"min_price": min_price, "max_price": max_price}, "error", err)
        return json.dumps({"error": err})

    results = []
    for product in load_inventory():
        regular = product.get("price")
        if regular is None:
            continue
        # Use sale price if it's lower
        effective = product["sale_price"] if product.get("sale_price") is not None else regular
        if min_price <= effective <= max_price:
            results.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "price": regular,
                "effective_price": effective,
                "on_sale": product.get("sale_price") is not None,
                "rating": product.get("rating"),
                "tags": product.get("tags", []),
            })
    results.sort(key=lambda x: x["effective_price"])
    if not results:
        return json.dumps({
            "message": f"No products found between ${min_price:.2f} and ${max_price:.2f}.",
            "results": [],
        })
    return json.dumps({
        "min_price": min_price,
        "max_price": max_price,
        "results": results,
        "count": len(results),
    }, indent=2)


@mcp.tool()
def get_recommended(product_id: str) -> str:
    """Return products related to a given product.

    Use when a student asks 'what goes with this?', 'show me similar items',
    or 'what else should I get?'.

    Args:
        product_id: Product ID as returned by search_products.
    """
    rl_err = _check_rate_limit("get_recommended")
    if rl_err:
        _audit("get_recommended", {"product_id": product_id}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    product_id, san_err = _sanitize(product_id, "product_id")
    if san_err:
        _audit("get_recommended", {"product_id": product_id}, "error", san_err)
        return json.dumps({"error": san_err})

    pid = product_id.strip().lower()
    if not pid:
        _audit("get_recommended", {"product_id": product_id}, "error", "empty product_id")
        return json.dumps({"error": "product_id cannot be empty."})

    # Find the source product
    source = None
    all_products = load_inventory()
    product_map = {p["id"].lower(): p for p in all_products}

    if pid not in product_map:
        return json.dumps({
            "error": f"Product '{product_id}' not found.",
            "suggestion": "Use search_products or get_all_products to find valid product IDs.",
        })

    source = product_map[pid]
    related_ids = source.get("related_products", [])

    if not related_ids:
        return json.dumps({
            "product_id": source["id"],
            "product_name": source["name"],
            "message": "No related products found for this item.",
            "results": [],
        })

    recommendations = []
    for rid in related_ids:
        rel = product_map.get(rid.lower())
        if rel:
            recommendations.append({
                "id": rel["id"],
                "name": rel["name"],
                "category": rel["category"],
                "price": rel.get("price"),
                "sale_price": rel.get("sale_price"),
                "on_sale": rel.get("sale_price") is not None,
                "rating": rel.get("rating"),
                "tags": rel.get("tags", []),
            })

    return json.dumps({
        "product_id": source["id"],
        "product_name": source["name"],
        "results": recommendations,
        "count": len(recommendations),
    }, indent=2)


@mcp.tool()
def get_new_arrivals() -> str:
    """Return all products tagged as new arrivals.

    Use when a student asks 'what's new?', 'any new products?', or 'show me new items'.
    """
    rl_err = _check_rate_limit("get_new_arrivals")
    if rl_err:
        _audit("get_new_arrivals", {}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})
    _audit("get_new_arrivals", {}, "ok")
    new_items = []
    for product in load_inventory():
        if "new" in [t.lower() for t in product.get("tags", [])]:
            new_items.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "price": product.get("price"),
                "sale_price": product.get("sale_price"),
                "rating": product.get("rating"),
                "variants": [v["name"] for v in product.get("variants", [])],
                "tags": product.get("tags", []),
            })
    if not new_items:
        return json.dumps({"message": "No new arrivals at the moment.", "results": []})
    return json.dumps({"results": new_items, "count": len(new_items)}, indent=2)


@mcp.tool()
def get_bestsellers() -> str:
    """Return all products tagged as bestsellers, sorted by rating.

    Use when a student asks 'what's popular?', 'best sellers?', or 'what do people love?'.
    """
    rl_err = _check_rate_limit("get_bestsellers")
    if rl_err:
        _audit("get_bestsellers", {}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})
    _audit("get_bestsellers", {}, "ok")
    hits = []
    for product in load_inventory():
        if "bestseller" in [t.lower() for t in product.get("tags", [])]:
            hits.append({
                "id": product["id"],
                "name": product["name"],
                "category": product["category"],
                "price": product.get("price"),
                "sale_price": product.get("sale_price"),
                "rating": product.get("rating"),
                "tags": product.get("tags", []),
            })
    if not hits:
        return json.dumps({"message": "No bestsellers found.", "results": []})
    hits.sort(key=lambda x: (x["rating"] or 0), reverse=True)
    return json.dumps({"results": hits, "count": len(hits)}, indent=2)


# ---------------------------------------------------------------------------
# Write tools (require API key)
# ---------------------------------------------------------------------------

@mcp.tool()
def update_stock(product_id: str, variant: str, quantity: int, api_key: str = "") -> str:
    """Update the stock level for a specific product variant.

    Requires a valid API key set via the CAMPUS_STORE_API_KEY environment variable.

    Args:
        product_id: Product ID as returned by search_products.
        variant: Exact variant name to update (e.g. 'L-Black', 'ruled').
        quantity: New stock quantity. Must be 0 or greater.
        api_key: API key for authorisation.
    """
    rl_err = _check_rate_limit("update_stock")
    if rl_err:
        _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    auth_error = _check_api_key(api_key)
    if auth_error:
        _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "denied", auth_error)
        return json.dumps({"error": auth_error})

    product_id, e1 = _sanitize(product_id, "product_id")
    variant, e2 = _sanitize(variant, "variant")
    if e1 or e2:
        err = e1 or e2
        _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "error", err)
        return json.dumps({"error": err})

    int_err = _sanitize_int(quantity, "quantity", min_val=0, max_val=100_000)
    if int_err:
        _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "error", int_err)
        return json.dumps({"error": int_err})

    pid = product_id.strip().lower()
    if not pid or not variant.strip():
        _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "error", "missing fields")
        return json.dumps({"error": "product_id and variant are required."})

    products = load_inventory()
    for product in products:
        if product["id"].lower() == pid:
            stock: dict[str, int] = product.get("stock", {})
            # Case-insensitive variant match
            matched_key = variant if variant in stock else next(
                (k for k in stock if k.lower() == variant.strip().lower()), None
            )
            if matched_key is None:
                return json.dumps({
                    "error": f"Variant '{variant}' not found for product '{product_id}'.",
                    "available_variants": list(stock.keys()),
                })
            old_qty = stock[matched_key]
            product["stock"][matched_key] = quantity
            save_inventory(products)
            _audit("update_stock", {"product_id": product_id, "variant": matched_key, "quantity": quantity, "api_key": api_key}, "ok", f"{old_qty} -> {quantity}")
            return json.dumps({
                "success": True,
                "product_id": product["id"],
                "product_name": product["name"],
                "variant": matched_key,
                "old_stock": old_qty,
                "new_stock": quantity,
            })
    _audit("update_stock", {"product_id": product_id, "variant": variant, "quantity": quantity, "api_key": api_key}, "error", "product not found")
    return json.dumps({
        "error": f"Product '{product_id}' not found.",
        "suggestion": "Use search_products or get_all_products to find valid product IDs.",
    })


@mcp.tool()
def add_product(
    product_id: str,
    name: str,
    category: str,
    description: str,
    price: float,
    sku: str,
    variants_json: str,
    stock_json: str,
    api_key: str = "",
    member_price: float = 0.0,
    image_url: str = "",
    tags_json: str = "[]",
) -> str:
    """Add a new product to the campus store inventory.

    Requires a valid API key set via the CAMPUS_STORE_API_KEY environment variable.

    Args:
        product_id: Unique product ID, lowercase with hyphens (e.g. 'tshirt-new').
        name: Display name of the product.
        category: Category (e.g. 'apparel', 'tech', 'stationery').
        description: Short product description.
        price: Regular price (e.g. 29.99).
        sku: Stock keeping unit code (e.g. 'TSN-001').
        variants_json: JSON array of variant objects, e.g. '[{"name":"S","attribute":"size"}]'.
        stock_json: JSON object mapping variant names to quantities, e.g. '{"S": 10}'.
        api_key: API key for authorisation.
        member_price: Optional discounted member price.
        image_url: Optional URL to product image.
        tags_json: Optional JSON array of tags, e.g. '["new","cotton"]'.
    """
    rl_err = _check_rate_limit("add_product")
    if rl_err:
        _audit("add_product", {"product_id": product_id, "api_key": api_key}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    auth_error = _check_api_key(api_key)
    if auth_error:
        _audit("add_product", {"product_id": product_id, "api_key": api_key}, "denied", auth_error)
        return json.dumps({"error": auth_error})

    # Sanitize all string inputs
    for val, field in (
        (product_id, "product_id"), (name, "name"), (category, "category"),
        (description, "description"), (sku, "sku"), (image_url, "image_url"),
    ):
        _, san_err = _sanitize(val, field)
        if san_err:
            _audit("add_product", {"product_id": product_id, "api_key": api_key}, "error", san_err)
            return json.dumps({"error": san_err})

    ferr = _sanitize_float(price, "price", min_val=0.01, max_val=99_999.0)
    if ferr:
        _audit("add_product", {"product_id": product_id, "api_key": api_key}, "error", ferr)
        return json.dumps({"error": ferr})

    # Validate required fields
    pid = product_id.strip().lower()
    if not pid or not name.strip() or not category.strip():
        _audit("add_product", {"product_id": product_id, "api_key": api_key}, "error", "missing required fields")
        return json.dumps({"error": "product_id, name, and category are required."})
    if price <= 0:
        return json.dumps({"error": "price must be greater than 0."})

    # Parse JSON arguments
    try:
        variants = json.loads(variants_json)
        if not isinstance(variants, list):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        return json.dumps({"error": "variants_json must be a valid JSON array, e.g. '[{\"name\":\"S\",\"attribute\":\"size\"}]'."})

    try:
        stock = json.loads(stock_json)
        if not isinstance(stock, dict):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        return json.dumps({"error": "stock_json must be a valid JSON object, e.g. '{\"S\": 10}'."})

    try:
        tags = json.loads(tags_json)
        if not isinstance(tags, list):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        return json.dumps({"error": "tags_json must be a valid JSON array, e.g. '[\"new\",\"cotton\"]'."})

    products = load_inventory()

    # Check for duplicate ID
    if any(p["id"].lower() == pid for p in products):
        return json.dumps({"error": f"Product ID '{pid}' already exists. Use a different ID."})

    new_product = {
        "id": pid,
        "name": name.strip(),
        "category": category.strip().lower(),
        "description": description.strip(),
        "price": round(price, 2),
        "bulk_price": None,
        "member_price": round(member_price, 2) if member_price > 0 else None,
        "sale_price": None,
        "sale_ends": None,
        "sku": sku.strip(),
        "image_url": image_url.strip(),
        "rating": None,
        "tags": tags,
        "related_products": [],
        "variants": variants,
        "stock": stock,
    }

    products.append(new_product)
    save_inventory(products)
    _audit("add_product", {"product_id": pid, "api_key": api_key}, "ok", f"added '{pid}'")
    return json.dumps({
        "success": True,
        "message": f"Product '{pid}' added successfully.",
        "product": new_product,
    }, indent=2)


@mcp.tool()
def delete_product(product_id: str, api_key: str = "") -> str:
    """Remove a product from the campus store inventory permanently.

    Requires a valid API key. Use with caution — this cannot be undone.

    Args:
        product_id: Product ID of the product to delete.
        api_key: API key for authorisation.
    """
    rl_err = _check_rate_limit("delete_product")
    if rl_err:
        _audit("delete_product", {"product_id": product_id, "api_key": api_key}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    auth_error = _check_api_key(api_key)
    if auth_error:
        _audit("delete_product", {"product_id": product_id, "api_key": api_key}, "denied", auth_error)
        return json.dumps({"error": auth_error})

    product_id, san_err = _sanitize(product_id, "product_id")
    if san_err:
        _audit("delete_product", {"product_id": product_id, "api_key": api_key}, "error", san_err)
        return json.dumps({"error": san_err})

    pid = product_id.strip().lower()
    if not pid:
        _audit("delete_product", {"product_id": product_id, "api_key": api_key}, "error", "empty product_id")
        return json.dumps({"error": "product_id cannot be empty."})

    products = load_inventory()
    original_count = len(products)
    remaining = [p for p in products if p["id"].lower() != pid]

    if len(remaining) == original_count:
        _audit("delete_product", {"product_id": product_id, "api_key": api_key}, "error", "not found")
        return json.dumps({
            "error": f"Product '{product_id}' not found.",
            "suggestion": "Use search_products or get_all_products to find valid product IDs.",
        })

    deleted = next(p for p in products if p["id"].lower() == pid)
    save_inventory(remaining)
    _audit("delete_product", {"product_id": pid, "api_key": api_key}, "ok", f"deleted '{pid}'")
    return json.dumps({
        "success": True,
        "message": f"Product '{pid}' has been deleted.",
        "deleted_product": {
            "id": deleted["id"],
            "name": deleted["name"],
            "category": deleted["category"],
        },
    })


@mcp.tool()
def update_product_info(
    product_id: str,
    api_key: str = "",
    name: str = "",
    description: str = "",
    price: float = 0.0,
    member_price: float = 0.0,
    sale_price: float = 0.0,
    sale_ends: str = "",
    category: str = "",
    tags_json: str = "",
    image_url: str = "",
) -> str:
    """Update metadata for an existing product (name, price, description, sale, tags, etc.).

    Only fields you supply will be updated — omit a field to leave it unchanged.
    Supply sale_price=0 to clear an active sale. Supply sale_ends='' to clear the sale end date.

    Requires a valid API key set via the CAMPUS_STORE_API_KEY environment variable.

    Args:
        product_id: Product ID of the product to update.
        api_key: API key for authorisation.
        name: New display name (optional).
        description: New description (optional).
        price: New regular price — must be > 0 if supplied (optional).
        member_price: New member price — set to 0 to clear (optional).
        sale_price: New sale price — set to 0 to clear the sale (optional).
        sale_ends: Sale end date as YYYY-MM-DD string — set to '' to clear (optional).
        category: New category (optional).
        tags_json: JSON array of new tags, e.g. '["sale","new"]' (optional).
        image_url: New image URL (optional).
    """
    rl_err = _check_rate_limit("update_product_info")
    if rl_err:
        _audit("update_product_info", {"product_id": product_id, "api_key": api_key}, "rate_limited", rl_err)
        return json.dumps({"error": rl_err})

    auth_error = _check_api_key(api_key)
    if auth_error:
        _audit("update_product_info", {"product_id": product_id, "api_key": api_key}, "denied", auth_error)
        return json.dumps({"error": auth_error})

    product_id, san_err = _sanitize(product_id, "product_id")
    if san_err:
        _audit("update_product_info", {"product_id": product_id, "api_key": api_key}, "error", san_err)
        return json.dumps({"error": san_err})

    pid = product_id.strip().lower()
    if not pid:
        _audit("update_product_info", {"product_id": product_id, "api_key": api_key}, "error", "empty product_id")
        return json.dumps({"error": "product_id cannot be empty."})

    # Sanitize optional string fields (only if supplied)
    for val, field in ((name, "name"), (description, "description"), (category, "category"),
                       (image_url, "image_url"), (sale_ends, "sale_ends")):
        if val:
            _, ferr = _sanitize(val, field)
            if ferr:
                _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", ferr)
                return json.dumps({"error": ferr})

    # Validate date format if supplied
    if sale_ends:
        import re as _re
        if not _re.match(r"^\d{4}-\d{2}-\d{2}$", sale_ends):
            err = "sale_ends must be in YYYY-MM-DD format, e.g. '2026-12-31'."
            _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", err)
            return json.dumps({"error": err})

    # Parse tags if supplied
    tags = None
    if tags_json:
        try:
            tags = json.loads(tags_json)
            if not isinstance(tags, list):
                raise ValueError
        except (json.JSONDecodeError, ValueError):
            err = "tags_json must be a valid JSON array, e.g. '[\"sale\",\"new\"]'."
            _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", err)
            return json.dumps({"error": err})

    products = load_inventory()
    for product in products:
        if product["id"].lower() == pid:
            changes: dict[str, object] = {}

            if name.strip():
                product["name"] = name.strip()
                changes["name"] = product["name"]
            if description.strip():
                product["description"] = description.strip()
                changes["description"] = product["description"]
            if category.strip():
                product["category"] = category.strip().lower()
                changes["category"] = product["category"]
            if image_url.strip():
                product["image_url"] = image_url.strip()
                changes["image_url"] = product["image_url"]
            if price > 0:
                ferr = _sanitize_float(price, "price", 0.01, 99_999.0)
                if ferr:
                    _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", ferr)
                    return json.dumps({"error": ferr})
                product["price"] = round(price, 2)
                changes["price"] = product["price"]
            if member_price > 0:
                product["member_price"] = round(member_price, 2)
                changes["member_price"] = product["member_price"]
            elif member_price == 0 and "member_price" in product:
                # explicit 0 clears member price
                product["member_price"] = None
                changes["member_price"] = None
            if sale_price > 0:
                ferr = _sanitize_float(sale_price, "sale_price", 0.01, 99_999.0)
                if ferr:
                    _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", ferr)
                    return json.dumps({"error": ferr})
                product["sale_price"] = round(sale_price, 2)
                changes["sale_price"] = product["sale_price"]
            else:
                # explicit 0 clears the sale
                product["sale_price"] = None
                product["sale_ends"] = None
                changes["sale_price"] = None
                changes["sale_ends"] = None
            if sale_ends:
                product["sale_ends"] = sale_ends
                changes["sale_ends"] = sale_ends
            if tags is not None:
                product["tags"] = tags
                changes["tags"] = tags

            if not changes:
                return json.dumps({
                    "message": "No fields were updated. Supply at least one field to change.",
                    "product_id": pid,
                })

            save_inventory(products)
            _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "ok", f"updated: {list(changes.keys())}")
            return json.dumps({
                "success": True,
                "product_id": pid,
                "updated_fields": changes,
            }, indent=2)

    _audit("update_product_info", {"product_id": pid, "api_key": api_key}, "error", "not found")
    return json.dumps({
        "error": f"Product '{product_id}' not found.",
        "suggestion": "Use search_products or get_all_products to find valid product IDs.",
    })


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
