#!/usr/bin/env python3
"""Campus Store MCP Server — inventory tools with API key auth."""

import json
import os
from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer as FastMCP  # mcp v2
except ImportError:
    from mcp.server.fastmcp import FastMCP  # mcp v1

# ---------------------------------------------------------------------------
# API key authentication
# ---------------------------------------------------------------------------

# Set the CAMPUS_STORE_API_KEY environment variable to enable auth.
# If the variable is not set, the server runs in open mode (no key required).
_API_KEY = os.environ.get("CAMPUS_STORE_API_KEY", "")


def _check_api_key(api_key: str) -> str | None:
    """Return an error string if the key is wrong, or None if auth passes."""
    if not _API_KEY:
        return None  # Auth not configured — open mode
    if not api_key:
        return "API key required. Pass your key in the api_key argument."
    if api_key != _API_KEY:
        return "Invalid API key."
    return None


# ---------------------------------------------------------------------------
# Load / save inventory
# ---------------------------------------------------------------------------

INVENTORY_PATH = Path(__file__).parent / "inventory.json"


def load_inventory() -> list[dict]:
    """Load and return the products list from inventory.json."""
    with INVENTORY_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    return data["products"]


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
    q = query.lower().strip()
    if not q:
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
        return json.dumps({
            "results": [],
            "message": f"No products found matching '{query}'. Try a broader term or use list_categories to browse.",
        })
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
    pid = product_id.strip().lower()
    if not pid:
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
    pid = product_id.strip().lower()
    if not pid:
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
            return json.dumps(result, indent=2)
    return json.dumps({
        "error": f"Product '{product_id}' not found.",
        "suggestion": "Use search_products or get_all_products to find valid product IDs.",
    })


@mcp.tool()
def list_categories() -> str:
    """Return all distinct product categories available in the campus store.

    Use this to discover what types of products are sold before searching.
    """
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
    if not category.strip():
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
    if threshold < 0:
        return json.dumps({"error": "threshold must be 0 or greater."})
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
    if min_price < 0:
        return json.dumps({"error": "min_price cannot be negative."})
    if max_price < 0:
        return json.dumps({"error": "max_price cannot be negative."})
    if min_price > max_price:
        return json.dumps({"error": f"min_price ({min_price}) cannot be greater than max_price ({max_price})."})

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
    pid = product_id.strip().lower()
    if not pid:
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
    auth_error = _check_api_key(api_key)
    if auth_error:
        return json.dumps({"error": auth_error})

    if quantity < 0:
        return json.dumps({"error": "quantity must be 0 or greater."})

    pid = product_id.strip().lower()
    if not pid or not variant.strip():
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
            return json.dumps({
                "success": True,
                "product_id": product["id"],
                "product_name": product["name"],
                "variant": matched_key,
                "old_stock": old_qty,
                "new_stock": quantity,
            })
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
    auth_error = _check_api_key(api_key)
    if auth_error:
        return json.dumps({"error": auth_error})

    # Validate required fields
    pid = product_id.strip().lower()
    if not pid or not name.strip() or not category.strip():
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

    return json.dumps({
        "success": True,
        "message": f"Product '{pid}' added successfully.",
        "product": new_product,
    }, indent=2)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
