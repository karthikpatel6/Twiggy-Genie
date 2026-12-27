# Twiggy Genie architecture

## Request path

```mermaid
flowchart LR
    Browser[Next.js Genie UI]
    API[FastAPI API and shared service layer]
    MCP[FastMCP Streamable HTTP at /mcp]
    DB[(SQLite locally / Postgres when deployed)]
    Agent[LangGraph Genie agent]
    Model[Groq tool-calling model]
    Client[External MCP clients]

    Browser -->|Bearer token: profile, cart, preview| API
    Browser <-->|SSE chat stream| API
    API -->|SQLAlchemy| DB
    API ---|mounted in same process| MCP
    Agent -->|authenticated MCP client| MCP
    Agent <-->|tool calls and replies| Model
    Client -->|Bearer token| MCP
```

The HTTP API and MCP tools share the same SQLAlchemy models and commerce/guardrail services. The agent uses the remote MCP client adapter against `/mcp`; it does not call a separate copy of the business logic. The browser authenticates with an opaque bearer token. The database stores only its SHA-256 digest, and each token resolves to exactly one user. MCP's DNS rebinding protection allows localhost by default; deployments add their public host through `MCP_ALLOWED_HOSTS`.

## Data model

- `User` owns bearer-token records, carts, and orders. Each `AuthToken` stores a SHA-256 digest rather than the bearer token itself.
- `Restaurant` has many `Dish` records. The seeded restaurant and dish IDs remain the dataset IDs.
- `Cart` belongs to one user and has `CartItem` rows that reference dishes. `Order` belongs to one user and snapshots its selected dishes in `OrderItem` rows.
- `Confirmation` is scoped to a user and stores the preview's cart hash, expiration, and used state. Order creation consumes it in the same transaction.

```mermaid
erDiagram
    USERS ||--o{ AUTH_TOKENS : owns
    USERS ||--o{ CARTS : owns
    USERS ||--o{ ORDERS : places
    USERS ||--o{ CONFIRMATIONS : owns
    RESTAURANTS ||--o{ DISHES : offers
    CARTS ||--o{ CART_ITEMS : contains
    DISHES ||--o{ CART_ITEMS : selected
    ORDERS ||--o{ ORDER_ITEMS : snapshots
    DISHES ||--o{ ORDER_ITEMS : references
```

## Data and safety boundaries

- Dataset restaurant and dish IDs are primary keys and seed with idempotent upserts.
- Structured dish fields drive diet, allergen, price, spice, ETA, and menu decisions. Restaurant descriptions are omitted from MCP results because they are untrusted text.
- `validate_dish` enforces diet, allergen, city, open status, and budget in cart and order paths. Order preview and placement both revalidate the cart.
- ETA is prep time plus ceiling-rounded travel minutes from haversine distance at 20 km/h. A profile location overrides the documented city-center coordinates.
- Allergens are normalized to lower case in profiles and at dataset seed time. If an allergic user's dish has absent or unclear allergen data, validation rejects it.

## Why the confirmation ID lives in code

The model can propose actions, but it cannot establish that a person reviewed a particular cart. `preview_order` stores a random confirmation ID tied to the user, a canonical cart hash, an expiry, and a used flag. `place_order` checks all four conditions and consumes the ID in the order transaction. Genie also requires a clear affirmative reply in its conversation flow, and the web UI offers a separate review dialog. This means the model's text alone cannot place an order.

## Asking versus acting

Genie should use profile defaults and structured filters when the request is specific, choose the highest-ranked safe match when several options fit, and ask one concise question when a required preference is missing or multiple materially different interpretations remain. Follow-up edits resolve against the current cart; if the referent is missing, Genie asks before mutating it. The service layer remains authoritative if the model gets a choice wrong.

## Order lifecycle and operations

Orders progress through `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` via an in-process asyncio simulator. Cancellation is allowed only from `PLACED`. The local development database defaults to SQLite; deployment should provide a Postgres `DATABASE_URL`. The seed command creates tables and upserts data, but no migration system or production deployment has been configured yet.

## Trade-offs

- Menu filtering uses structured SQL fields instead of RAG because the required constraints (diet, allergens, price, spice, rating, and ETA) are structured and must be enforced predictably.
- SQLite keeps local setup simple; Postgres is the deployment target for persistent hosted data.
- The in-process simulator avoids a separate queue or worker for this prototype. It is simpler to run, but should be replaced or shared before horizontal scaling.

## Current limitations

- The in-process simulator and chat session memory are single-process development choices; horizontally scaled deployment needs shared state or a dedicated worker.
- The local frontend production build and backend tests pass, but public deployment and incognito verification are not done.
- Production auth needs password reset, token revocation/expiry, and deployment-specific secret management.
