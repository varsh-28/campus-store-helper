#!/usr/bin/env python3
"""Campus Store MCP Server — read-only inventory tools."""

import json
from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer as FastMCP  # mcp v2
except ImportError:
    from mcp.server.fastmcp import FastMCP  # mcp v1

# ---------------------------------------------------------------------------
# Load inventory
# ---------------------------------------------------------------------------

INVENTORY_PATH = Path(__file__).parent / "inventory.json"


def load_inventory() -> list[dict]:
    """Load and return the products list from inventory.json."""
    with INVENTORY_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    return data["products"]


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
                "variants": [v["name"] for v in product.get("variants", [])],
                "tags": product.get("tags", []),
            })
    return json.dumps(results, indent=2)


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
    for product in load_inventory():
        if product["id"].lower() == pid:
            stock: dict[str, int] = product.get("stock", {})
            if variant:
                v = variant.strip()
                matched_key = v if v in stock else next(
                    (k for k in stock if k.lower() == v.lower()), None
                )
                if matched_key is None:
                    return json.dumps({"error": f"Variant '{variant}' not found for product '{product_id}'."})
                return json.dumps({
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "variant": matched_key,
                    "stock_level": stock[matched_key],
                    "in_stock": stock[matched_key] > 0,
                })
            return json.dumps({
                "product_id": product["id"],
                "product_name": product["name"],
                "stock": stock,
                "in_stock": any(qty > 0 for qty in stock.values()),
            })
    return json.dumps({"error": f"Product '{product_id}' not found."})


@mcp.tool()
def get_product_info(product_id: str) -> str:
    """Return full details for a product: name, category, description, price, variants,
    pricing tiers, rating, tags, and related products.

    Use when a customer asks about sizing options, price, discounts, or product description.

    Args:
        product_id: Product ID as returned by search_products.
    """
    pid = product_id.strip().lower()
    for product in load_inventory():
        if product["id"].lower() == pid:
            return json.dumps({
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
            }, indent=2)
    return json.dumps({"error": f"Product '{product_id}' not found."})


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
                  'accessories', 'tech', 'caps'.
    """
    cat = category.lower().strip()
    results = []
    for product in load_inventory():
        if product["category"].lower() == cat:
            results.append({
                "id": product["id"],
                "name": product["name"],
                "price": product.get("price"),
                "sale_price": product.get("sale_price"),
                "rating": product.get("rating"),
                "variants": [v["name"] for v in product.get("variants", [])],
                "tags": product.get("tags", []),
            })
    if not results:
        return json.dumps({"error": f"No products found in category '{category}'."})
    return json.dumps(results, indent=2)


@mcp.tool()
def get_low_stock(threshold: int = 5) -> str:
    """Return all product variants whose stock level is at or below the threshold.

    Use to identify items that need restocking soon.

    Args:
        threshold: Stock level at or below which a variant is considered low stock. Default is 5.
    """
    low = []
    for product in load_inventory():
        for variant, qty in product.get("stock", {}).items():
            if qty <= threshold:
                low.append({
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "variant": variant,
                    "stock_level": qty,
                    "in_stock": qty > 0,
                })
    low.sort(key=lambda x: x["stock_level"])
    return json.dumps(low, indent=2)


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
            "sale_price": product.get("sale_price"),
            "rating": product.get("rating"),
            "tags": product.get("tags", []),
            "variants_count": len(product.get("variants", [])),
        })
    return json.dumps(results, indent=2)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
