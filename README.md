# Campus Store Helper AI

A scoped AI assistant for a university campus store, built with a Python MCP server and IBM Bob.
The assistant answers student inventory questions — product availability, stock levels, variants,
and pricing — using live data from a local inventory file.

---

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Project Structure](#project-structure)
- [MCP Tools](#mcp-tools)
- [Inventory Data](#inventory-data)
- [Getting Started](#getting-started)
- [IBM Bob Integration](#ibm-bob-integration)
- [Safety & Scope](#safety--scope)
- [Example Conversations](#example-conversations)

---

## Overview

Campus stores frequently field repetitive questions from students:

> *"Do you have hoodies in size L?"*
> *"Is the snapback cap still available?"*
> *"What notebooks do you sell and how much are they?"*

This project automates those answers with a focused AI assistant that:

1. Understands natural-language inventory questions
2. Calls purpose-built MCP tools to retrieve **live** inventory data
3. Responds in friendly, plain language — never inventing stock numbers

The assistant is intentionally narrow in scope: it only answers inventory questions and
politely declines anything else.

---

## Architecture

```
Student question
      │
      ▼
┌─────────────────────────┐
│   IBM Bob               │
│   Campus Store Helper   │  ← custom mode with scoped system prompt
│   (AI Agent)            │
└───────────┬─────────────┘
            │  MCP tool call (stdio)
            ▼
┌─────────────────────────┐
│   campus-store          │
│   MCP Server (Python)   │  ← search_products / get_product_stock / get_product_info
└───────────┬─────────────┘
            │  reads
            ▼
┌─────────────────────────┐
│   inventory.json        │  ← product catalogue + stock levels
└─────────────────────────┘
```

The MCP server is a **local stdio process** spawned by IBM Bob. It reads from a static JSON file,
performs no network calls, and exposes only read-only tools — making it safe to run in a
shared environment.

---

## Project Structure

```
campus-store-helper/
│
├── campus-store/
│   ├── server.py           # Python MCP server — exposes the three inventory tools
│   ├── inventory.json      # Product catalogue and current stock levels
│   └── requirements.txt    # Python dependency: mcp
│
├── .bob/
│   ├── mcp.json            # Registers the MCP server with IBM Bob (workspace scope)
│   └── custom_modes.yaml   # Defines the Campus Store Helper agent mode
│
└── README.md               # This file
```

---

## MCP Tools

The server exposes three read-only tools over the MCP stdio transport.

### `search_products`

Searches the inventory by keyword across product name, category, and description.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `query` | string | ✅ | Free-text search term, e.g. `"hoodie"`, `"cap"`, `"notebook"` |

**Returns:** Array of matching products — `id`, `name`, `category`, `variants[]`.

---

### `get_product_stock`

Returns current stock levels for a specific product, optionally filtered to one variant.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `product_id` | string | ✅ | Product ID (from `search_products`) |
| `variant` | string | ❌ | Variant name, e.g. `"L"`, `"ruled"`, `"one-size"` |

**Returns:** Stock level and `in_stock` boolean for the product or specific variant.

---

### `get_product_info`

Returns full product details: name, category, description, price, and all variants.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `product_id` | string | ✅ | Product ID (from `search_products`) |

**Returns:** Complete product record including price and variant list.

---

## Inventory Data

[`campus-store/inventory.json`](campus-store/inventory.json) is the single source of truth for all
product and stock data. Update it manually whenever stock changes.

### Current products

| ID | Name | Category | Variants |
|----|------|----------|----------|
| `hoodie-classic` | Campus Classic Hoodie | hoodies | S, M, L, XL, XXL |
| `hoodie-zip` | Campus Zip-Up Hoodie | hoodies | S, M, L, XL |
| `cap-snapback` | Campus Snapback Cap | caps | one-size |
| `cap-dad` | Campus Dad Cap | caps | one-size |
| `notebook-a5` | Campus Notebook A5 | notebooks | ruled, dotted |
| `notebook-a4` | Campus Notebook A4 | notebooks | ruled |

### JSON schema

```json
{
  "products": [
    {
      "id": "hoodie-classic",
      "name": "Campus Classic Hoodie",
      "category": "hoodies",
      "description": "...",
      "price": 49.99,
      "variants": [{ "name": "L", "attribute": "size" }],
      "stock": { "L": 25 }
    }
  ]
}
```

---

## Getting Started

### Prerequisites

- [Python 3.10+](https://www.python.org/downloads/)
- [IBM Bob](https://www.ibm.com/products/ibm-bob) installed and open with this workspace

### 1. Install the Python dependency

```bash
pip install mcp
```

### 2. Open the workspace in IBM Bob

Open the project root folder in IBM Bob. The workspace-scoped `.bob/mcp.json` will register
the MCP server automatically on startup.

### 3. Switch to the Campus Store Helper mode

Open the mode picker in IBM Bob and select **Campus Store Helper**.

The MCP server connects immediately. You can verify it is running in Bob's MCP panel.

### 4. Ask an inventory question

> *"Do you have hoodies in size M?"*
> *"What caps are available?"*
> *"How much does the A5 notebook cost?"*

---

## IBM Bob Integration

This project is built on two IBM Bob extension points:

### Custom Mode — `Campus Store Helper`

Defined in [`.bob/custom_modes.yaml`](.bob/custom_modes.yaml), this mode configures the AI agent
with a focused system prompt that:

- Restricts the agent to **inventory questions only**
- Enforces a tool-call sequence: search → stock check → product info
- Instructs the agent to **never invent data** — all answers must come from MCP tools
- Grants only `read` and `mcp` tool groups (no file editing, no shell access)

The mode appears immediately in the Bob mode picker after the workspace is opened — no restart needed.

### MCP Server — `campus-store`

Defined in [`.bob/mcp.json`](.bob/mcp.json), this entry tells Bob to spawn the Python server as a
local stdio child process. Bob discovers the server's tools automatically and makes them available
to the agent inside the Campus Store Helper mode.

---

## Safety & Scope

| Restriction | Detail |
|-------------|--------|
| Read-only tools | No write, delete, or order-placement operations |
| No network calls | The MCP server only reads a local JSON file |
| No customer data | No PII is stored, passed, or returned by any tool |
| Scoped agent | The agent refuses all non-inventory questions |
| No stock mutation | Inventory can only be updated by editing `inventory.json` directly |

---

## Example Conversations

**Student:** Do you have the classic hoodie in size M?
**Assistant:** The Campus Classic Hoodie in size M is currently out of stock. However, sizes S, L, XL, and XXL are available.

---

**Student:** How much is the snapback cap?
**Assistant:** The Campus Snapback Cap is priced at $24.99 and is one size fits most. We currently have 42 in stock.

---

**Student:** Can I return a hoodie I bought last week?
**Assistant:** I can only help with product availability and inventory questions. For returns and exchanges, please contact the store directly.
