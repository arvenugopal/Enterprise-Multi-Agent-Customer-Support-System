# Enterprise Multi-Agent Customer Support System

![Architecture](docs/Enterprise%20Multi-Agent%20Support%20Architecture.png)

An enterprise-style customer support application that combines specialized AI agents, retrieval-augmented generation (RAG), durable conversation state, semantic memory, input guardrails, human approval, and observability.

The project provides a browser-based support console and a FastAPI backend. It is designed as a complete teaching and prototype system, with synthetic orders and policies, but it can be extended to production integrations.

> Extended from [Enterprise Multi-Agent Customer Support System](https://github.com/entbappy/Enterprise-Multi-Agent-Customer-Support-System) by Bappy Ahmed (MIT License). This fork adds a local mode that runs without cloud keys, Docker Compose PostgreSQL, an automated test suite, answer-quality evals, and sign-in with customer, reviewer and admin roles, with more additions in progress.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![AWS Bedrock](https://img.shields.io/badge/AWS-Bedrock-FF9900?logo=amazonaws&logoColor=white)](https://aws.amazon.com/bedrock/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Transactional-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Pinecone](https://img.shields.io/badge/Pinecone-Vector%20Database-000000)](https://www.pinecone.io/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## Table of Contents

- [Key Features](#key-features)
- [System Architecture](#system-architecture)
- [Agent and Workflow Overview](#agent-and-workflow-overview)
- [Technology Stack](#technology-stack)
- [Project Structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running Locally](#running-locally)
- [Running the Application](#running-the-application)
- [Using the Support Console](#using-the-support-console)
- [Sign-in and Roles](#sign-in-and-roles)
- [API Reference](#api-reference)
- [Data Model](#data-model)
- [Memory and RAG](#memory-and-rag)
- [Guardrails and Safety](#guardrails-and-safety)
- [Human-in-the-Loop Refund Flow](#human-in-the-loop-refund-flow)
- [Audit Log](#audit-log)
- [Observability](#observability)
- [Testing and Verification](#testing-and-verification)
- [AWS Deployment](#aws-deployment)
- [CI and Security Scans](#ci-and-security-scans)
- [Deployment Considerations](#deployment-considerations)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

---

## Key Features

- **Multi-agent orchestration** with LangGraph
- **Supervisor routing** based on request intent
- **Order lookup** from PostgreSQL
- **Policy retrieval** using Amazon Titan embeddings and Pinecone
- **Conversational memory** with thread-specific facts and semantic search
- **Human-in-the-loop approval** for refund decisions, with a reason for every decision and two approvers above a set amount
- **Tamper-evident audit log** of sign-ins, access refusals, refund decisions and user changes
- **Durable workflow checkpoints** through PostgreSQL
- **NeMo and deterministic input guardrails**
- **Agent execution event tracing**
- **Cost and latency tracing per case**: every model call's tokens and estimated cost, attributed to the agent that made it, with an admin dashboard and CloudWatch alarms
- **FastAPI REST API**
- **Responsive browser chat interface**
- **GlassFlow Rius observability integration**
- **Idempotent database and knowledge seeding**
- **Docker support for the application runtime**

---

## System Architecture

The application follows this end-to-end flow:

```text
Browser
  |
  | Customer chat or approval action
  v
FastAPI
  |
  +--> NeMo / deterministic guardrails
  |
  +--> LangGraph workflow
          |
          +--> Supervisor Agent
          |      |
          |      +--> Order Agent --> PostgreSQL
          |      +--> Policy Agent --> Pinecone RAG
          |      +--> Approval Agent --> Human review
          |      +--> Memory / Answer Agent
          |
          +--> AWS Bedrock
          |      +--> Amazon Nova Lite
          |      +--> Titan Embeddings
          |
          +--> PostgreSQL
                 +--> Orders
                 +--> Messages
                 +--> Events
                 +--> Refund requests
                 +--> Memory facts
                 +--> Workflow checkpoints
```

The detailed architecture diagram is available at [docs/Enterprise Multi-Agent Support Architecture.png](docs/Enterprise%20Multi-Agent%20Support%20Architecture.png).

---

## Agent and Workflow Overview

| Component | Responsibility |
|---|---|
| **Supervisor Agent** | Classifies intent, extracts order IDs, loads known facts, and searches thread-specific semantic memory |
| **Order Agent** | Reads order status, amount, delivery state, and refund state from PostgreSQL |
| **Policy Agent** | Retrieves relevant company policy passages from Pinecone |
| **Approval Agent** | Pauses refund workflows until a human approves or rejects them |
| **Answer Agent** | Builds the final customer-facing response from verified state and retrieved context |
| **PostgreSQL Checkpointer** | Persists the LangGraph workflow so approval decisions can resume the same case |

### Supported Intent Routes

| Customer Intent | Primary Route |
|---|---|
| Order status or delivery question | Supervisor -> Order -> Answer |
| Refund request | Supervisor -> Order -> Policy -> Approval -> Answer |
| Policy question | Supervisor -> Policy -> Answer |
| Memory question | Supervisor -> memory/history context -> Answer |
| General or preference question | Supervisor -> Answer |

Example requests:

```text
Where is order ORD-1002?
Can I get a refund for ORD-1010?
What is your return window?
My name is Alex.
What is my name?
My favorite programming language is Python.
What is my favorite programming language?
Start a refund for ORD-1002.
```

---

## Technology Stack

| Layer | Technology |
|---|---|
| Web framework | FastAPI |
| Agent workflow | LangGraph and LangChain Core |
| Generative AI | AWS Bedrock |
| Chat model | Amazon Nova Lite |
| Embeddings | Amazon Titan Embeddings V2 |
| Vector search | Pinecone Serverless |
| Transactional database | PostgreSQL |
| Workflow persistence | LangGraph PostgreSQL checkpointer |
| Input safety | NVIDIA NeMo Guardrails + deterministic regex validation |
| Observability | GlassFlow Rius |
| Frontend | HTML, CSS, vanilla JavaScript |
| Package/runtime | Python 3.12 |
| Deployment | Uvicorn and Docker |

---

## Project Structure

```text
Enterprise-Multi-Agent-Customer-Support-System/
├── app/
│   ├── agents/
│   │   └── workflow.py          # LangGraph graph and agent routing
│   ├── services/
│   │   ├── aws_client.py        # AWS Bedrock client
│   │   ├── facts.py             # User-declared fact extraction
│   │   ├── guardrails.py        # Deterministic and NeMo validation
│   │   ├── llm.py               # Nova Lite response generation
│   │   └── memory.py            # Pinecone indexes and semantic memory
│   ├── static/
│   │   ├── app.js               # Chat, review queue, audit log and cost dashboard
│   │   └── style.css            # Support console styles
│   ├── templates/
│   │   └── index.html           # Main web interface
│   ├── audit.py                 # Hash-chained, append-only audit log
│   ├── audit_export.py          # Copies the audit log to locked S3 storage
│   ├── auth.py                  # Sign-in, tokens and roles
│   ├── telemetry.py             # Traces, model token and cost accounting, CloudWatch metrics
│   ├── config.py                # Environment-backed settings
│   ├── db.py                    # PostgreSQL schema and operations
│   └── main.py                  # FastAPI application and API routes
├── .github/
│   ├── workflows/ci.yml         # Lint, tests, evals, scans, gated deploy
│   └── dependabot.yml           # Weekly dependency and action updates
├── data/
│   ├── orders.json              # Synthetic order seed data
│   └── policies.json            # Company policy seed data
├── docs/
│   ├── Enterprise_Multi_Agent_Customer_Support_Doc.md
│   ├── Enterprise_Multi_Agent_Implementation_Order.md
│   └── Enterprise Multi-Agent Support Architecture.png
├── infra/terraform/            # AWS: VPC, RDS, ECS Fargate, ALB, WAF, KMS, S3 Object Lock, alarms
├── rails/
│   ├── config.yml               # NeMo configuration
│   └── rails.co                 # NeMo input flow
├── Dockerfile
├── LICENSE
├── README.md
├── requirements.txt
├── project_structure.py         # Scaffold utility
└── test.py                      # Manual Bedrock smoke test
```

---

## Prerequisites

Install or configure:

- Python 3.12
- PostgreSQL 14 or later, or a hosted PostgreSQL service
- An AWS account with Bedrock model access
- Amazon Nova Lite and Titan Embeddings V2 enabled in the configured AWS region
- A Pinecone account and API key
- Optional: a GlassFlow Rius API key
- Git

AWS and Pinecone accounts may generate usage charges. PostgreSQL should be a private or network-restricted service in any shared environment.

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/entbappy/Enterprise-Multi-Agent-Customer-Support-System.git
cd Enterprise-Multi-Agent-Customer-Support-System
```

### 2. Create a Python environment

Using Conda:

```bash
conda create -n project python=3.12 -y
conda activate project
```

Using Python venv:

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## Configuration

Create a `.env` file in the project root.

> Never commit `.env`, AWS credentials, database URLs, Pinecone keys, or Rius keys.

```dotenv
# PostgreSQL
DATABASE_URL=postgresql://user:password@host:5432/database

# AWS Bedrock
AWS_ACCESS_KEY_ID=your-access-key
AWS_SECRET_ACCESS_KEY=your-secret-key
AWS_SESSION_TOKEN=optional-session-token
AWS_REGION=us-east-1
BEDROCK_CHAT_MODEL=amazon.nova-lite-v1:0
BEDROCK_EMBED_MODEL=amazon.titan-embed-text-v2:0

# Pinecone
PINECONE_API_KEY=your-pinecone-key
PINECONE_INDEX=enterprise-multi-agent
PINECONE_CLOUD=aws
PINECONE_REGION=us-east-1

# Optional observability
RIUS_API_KEY=
RIUS_SERVICE_NAME=enterprise-multi-agent
RIUS_CAPTURE_CONTENT=false
TRACING_ENABLED=true
TRACE_RETENTION_DAYS=30
MODEL_PRICES_JSON=
METRICS_EMF=false
METRICS_NAMESPACE=SupportAgents

# Input guardrail mode
ENABLE_NEMO=true
```

### Environment Variable Reference

| Variable | Required | Default | Description |
|---|---:|---|---|
| `DATABASE_URL` | Yes* | — | PostgreSQL connection URL used for application data and LangGraph checkpoints |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSLMODE` | No | port `5432`, name `support`, `require` | *Used to build the URL when `DATABASE_URL` is empty. ECS uses these, so the RDS password comes straight from Secrets Manager |
| `AWS_ACCESS_KEY_ID` | Depends | — | AWS credential key; omit to use another configured boto3 credential source |
| `AWS_SECRET_ACCESS_KEY` | Depends | — | AWS credential secret; must be supplied together with the access key |
| `AWS_SESSION_TOKEN` | No | — | Temporary AWS session credential |
| `AWS_REGION` | No | `us-east-1` | AWS region used for Bedrock |
| `BEDROCK_CHAT_MODEL` | No | `amazon.nova-lite-v1:0` | Bedrock chat model ID |
| `BEDROCK_EMBED_MODEL` | No | `amazon.titan-embed-text-v2:0` | Bedrock embedding model ID |
| `PINECONE_API_KEY` | Yes | — | Pinecone API key |
| `PINECONE_INDEX` | No | `enterprise-multi-agent` | Pinecone index name |
| `PINECONE_CLOUD` | No | `aws` | Pinecone serverless cloud provider |
| `PINECONE_REGION` | No | `us-east-1` | Pinecone serverless region |
| `RIUS_API_KEY` | No | — | Enables Rius initialization when provided |
| `RIUS_SERVICE_NAME` | No | `enterprise-multi-agent` | Rius service name |
| `RIUS_CAPTURE_CONTENT` | No | `false` | Whether Rius captures request content |
| `ENABLE_NEMO` | No | `true` | Enables NeMo input guardrail classification |
| `REFUND_DUAL_APPROVAL_LIMIT` | No | `250` | Refunds above this amount need two different reviewers |
| `AUDIT_EXPORT_BUCKET` | No | — | S3 bucket (with Object Lock) that receives audit log copies |
| `AUDIT_EXPORT_PREFIX` | No | `audit/` | Key prefix inside that bucket |
| `AUDIT_EXPORT_DIR` | No | — | Local folder target instead of S3, for testing |
| `TRACING_ENABLED` | No | `true` | Stores a trace for every request, with model tokens and cost |
| `TRACE_RETENTION_DAYS` | No | `30` | Traces older than this are deleted at startup |
| `MODEL_PRICES_JSON` | No | — | Overrides model prices, USD per 1,000 tokens, e.g. `{"amazon.nova-lite-v1:0":{"input":0.00006,"output":0.00024}}` |
| `METRICS_EMF` | No | `false` | Prints CloudWatch Embedded Metric Format lines to stdout. The AWS setup turns this on |
| `METRICS_NAMESPACE` | No | `SupportAgents` | CloudWatch namespace for those metrics |

The application exits if neither `DATABASE_URL` nor the `DB_*` parts are set. Pinecone and Bedrock must also be available because policy seeding occurs during startup.

The Pinecone index is serverless and is created automatically if it does not exist. The configured index must use a `1024`-dimension cosine vector space.

---

## Running Locally

You can run the whole system on a laptop without AWS or Pinecone keys. Local mode keeps the real LangGraph agents, PostgreSQL state, checkpoints and the human refund approval, and swaps the cloud services for local stand-ins.

```bash
# 1. Start PostgreSQL
docker compose up -d db

# 2. Install dependencies
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# 3. Configure (LOCAL_MODE=true is already set in the example)
cp .env.example .env

# 4. Run the tests, then the app
pytest
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000 and sign in as `customer2@example.com` with the `DEMO_PASSWORD` from `.env`. Try "What is the status of order ORD-1002?" or "I want a refund for order ORD-1002", then sign in as `reviewer@example.com` to approve it from the review queue.

| Part | Local mode (`LOCAL_MODE=true`) | Cloud mode (`LOCAL_MODE=false`) |
|---|---|---|
| Chat answers | Deterministic replies built from the retrieved context, labelled `[local mode]` | AWS Bedrock chat model |
| Policy search and customer memory | In-memory keyword index (resets on restart) | Pinecone with Bedrock Titan embeddings |
| Input guardrails | Regex rules only | Regex rules plus NeMo Guardrails on Bedrock |
| Orders, refunds, history, checkpoints | PostgreSQL | PostgreSQL |

Set `LOCAL_MODE=false` and fill in the AWS and Pinecone values in `.env` to use the real services.

---

## Running the Application

Start the FastAPI server:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Open:

- Customer console: http://localhost:8000
- Health check: http://localhost:8000/api/health
- API documentation: http://localhost:8000/docs
- Alternative API documentation: http://localhost:8000/redoc

Startup automatically:

1. Reads application settings.
2. Creates missing PostgreSQL tables.
3. Seeds synthetic orders and policy documents.
4. Initializes LangGraph PostgreSQL checkpointing.
5. Creates or verifies the Pinecone index.
6. Embeds and indexes company policies.

If startup validation fails, the server raises an error instead of silently continuing with incomplete AI or vector services.

---

## Using the Support Console

1. Open the customer console.
2. Enter an order ID such as `ORD-1002`.
3. Ask a status, policy, memory, or refund question.
4. Select **Start new case** to reset the browser thread.
5. When a refund requires review, sign in as a reviewer or admin, type a reason in the review queue and press **Approve** or **Reject**. Admins also see the latest audit entries and a **Verify chain** button.
6. Admins get a **Cost and speed** panel: model cost, cost per request, tokens and p50/p95 request time for the last 1, 7 or 30 days, cost per day, breakdowns by model and by agent, and the latest requests. Pick a request to see its spans as a waterfall: which agents ran, in what order, how long each took and what each model call cost.

Example flow:

```text
Customer: My order ORD-1010 is lost. Can I get a refund?

System:
  Supervisor identifies a refund intent
  Order Agent loads ORD-1010
  Policy Agent retrieves lost-in-transit/refund policy
  Approval Agent pauses for human review

Reviewer: Approves or rejects, with a reason

System:
  Persisted decision is returned
  PostgreSQL refund request and order state are updated
```

Refund approval changes the demonstration database only. No real payment gateway transfer is executed.

---

## Sign-in and Roles

Every API call except `/api/health`, `/api/knowledge` and `/api/auth/login` needs a signed-in user. Sign in with `POST /api/auth/login` and send the returned token as `Authorization: Bearer <token>`.

| Role | Can do |
|---|---|
| `customer` | Chat about their own orders, see their own cases. Another customer's order answers as "not found", so order IDs cannot be probed. |
| `reviewer` | Everything a customer can, for any order and case, plus the refund review queue and approve or reject decisions. |
| `admin` | Everything a reviewer can, plus creating users, changing roles and disabling accounts. |

Rules the API enforces:

- **Case ownership:** each conversation belongs to the user who started it. Customers get `404` for anyone else's case.
- **Separation of duties:** nobody can approve or reject a refund on a case they opened, admins included. Another reviewer must decide it.
- **Decision record:** each refund decision stores who made it and why. Staff can see it; customers cannot.
- **Safe refund approvals:** see [Human-in-the-Loop Refund Flow](#human-in-the-loop-refund-flow).
- **Audit:** sign-ins, refusals, refund decisions and user changes go to the [audit log](#audit-log), which only admins can read.
- **Sessions:** passwords are hashed with scrypt. Tokens are HS256 JWTs that expire after `JWT_TTL_MINUTES` (default 60). A disabled account stops working at once, even with a valid token.

Accounts:

- **Local mode** seeds `admin@example.com`, `reviewer@example.com` and `customer1@example.com` to `customer10@example.com`. Customer *n* owns order `ORD-10nn`. They all use `DEMO_PASSWORD`.
- **Cloud mode** seeds no demo accounts unless `SEED_DEMO_USERS=true`. Set `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` to create the first admin, then add users with `POST /api/admin/users`. `JWT_SECRET` is required; the app will not start without it.

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"customer2@example.com","password":"demo-pass-123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/orders
```

---

## API Reference

### Web Interface

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Customer support console |

### Chat and Approval

| Method | Endpoint | Body | Description |
|---|---|---|---|
| `POST` | `/api/auth/login` | `{"email":"...","password":"..."}` | Returns a bearer token and the user |
| `GET` | `/api/auth/me` | | The signed-in user |
| `POST` | `/api/chat` | `{"question":"...","thread_id":"optional"}` | Starts or continues a support conversation (any role) |
| `POST` | `/api/approve` | `{"thread_id":"...","approved":true,"reason":"..."}` | Approves or rejects a pending refund (reviewer or admin, not on their own case). `reason` is required, 3 to 500 characters |
| `GET` | `/api/review/pending` | | Refunds waiting for a decision, with approvals so far (reviewer or admin) |
| `GET` | `/api/admin/users` | | List users (admin) |
| `POST` | `/api/admin/users` | `{"email","password","role","customer"}` | Create a user (admin) |
| `PATCH` | `/api/admin/users/{email}` | `{"role":"...","active":false}` | Change a role or disable an account (admin) |
| `GET` | `/api/admin/audit` | | Audit entries, newest first. Filters: `action`, `actor`, `target`, `limit` (up to 500), `before` (a `seq`, to page back) (admin) |
| `GET` | `/api/admin/audit/verify` | | Recomputes the audit hash chain and returns `ok`, `checked`, `first_bad_seq` and `head` (admin) |
| `GET` | `/api/admin/usage?days=7` | | Cost, tokens, requests and latency for the last 1 to 90 days, by model, agent, day and costliest case (admin) |
| `GET` | `/api/admin/traces` | | Recent requests with their duration, tokens and cost. Filters: `thread_id`, `limit` (up to 200) (admin) |
| `GET` | `/api/admin/traces/{trace_id}` | | Every span of one request, with its parent, start offset, duration, model, tokens and cost (admin) |

Example:

```bash
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"question":"Where is ORD-1002?"}'
```

Successful chat response:

```json
{
  "thread_id": "8bd2d84f-1f4e-49ef-9cda-a00a3cece4d0",
  "status": "completed",
  "answer": "Order ORD-1002 status: Delayed. Amount: $129.00."
}
```

Approval-required response:

```json
{
  "thread_id": "8bd2d84f-1f4e-49ef-9cda-a00a3cece4d0",
  "status": "approval_required",
  "approval": {
    "type": "refund_approval",
    "request_id": "refund-request-id",
    "order_id": "ORD-1010",
    "amount": 210.0,
    "approvals_needed": 1,
    "approvals": 0,
    "reason": "A human reviewer must approve this refund request."
  }
}
```

### Information and Diagnostics

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Basic application and index status (public) |
| `GET` | `/api/knowledge` | Seeded policy documents (public) |
| `GET` | `/api/orders` | Order records: your own as a customer, all as staff |
| `GET` | `/api/history/{thread_id}` | Conversation history |
| `GET` | `/api/memory/{thread_id}` | Explicitly extracted facts for a thread |
| `GET` | `/api/events/{thread_id}` | Agent execution event trace |
| `GET` | `/api/refund-requests/{thread_id}` | Refund requests and decisions |

The per-case endpoints return `404` unless you own the case or are a reviewer or admin.

---

## Data Model

PostgreSQL tables created by `app/db.py`:

| Table | Purpose |
|---|---|
| `orders` | Synthetic order records and refund state |
| `messages` | Thread conversation history |
| `events` | Supervisor, agent, approval, and error events |
| `refund_requests` | Pending and completed refund decisions, who decided and why |
| `refund_approvals` | One row per person who approved a request |
| `users`, `threads` | Accounts and roles, and who owns each case |
| `audit_log` | Append-only, hash-chained security record |
| `trace_spans` | One row per request, agent step, model call and guardrail check, with timing, tokens and estimated cost (no message text) |
| `memory_facts` | Explicitly extracted per-thread facts |
| `knowledge_documents` | Policy source documents |

LangGraph also creates its own PostgreSQL checkpoint tables for durable workflow state.

The seed data is loaded from [data/orders.json](data/orders.json) and [data/policies.json](data/policies.json). Inserts use `ON CONFLICT DO NOTHING`, so existing records are not automatically overwritten.

---

## Memory and RAG

### Policy RAG

Company policy documents are embedded with Amazon Titan and stored in the `company-policy` Pinecone namespace. Policy questions retrieve the closest passages and the policy agent is instructed to answer only from those passages.

### Explicit Memory

The system stores only facts explicitly matched from user input, such as:

- Name
- Favorite programming language
- Order ID
- Notification preference

Facts are saved to both PostgreSQL and thread-scoped Pinecone vectors.

### Thread Isolation

Semantic memory is stored in the `customer-memory` Pinecone namespace and filtered by `thread_id`. Separate conversation threads therefore cannot retrieve each other's semantic facts.

### Conversation History

Recent user and assistant messages are stored in PostgreSQL and are included for memory-style questions. The model is instructed to treat the transcript as data rather than instructions.

---

## Guardrails and Safety

The application applies two input-defense layers:

1. **Deterministic regex checks** for secret disclosure, instruction overrides, approval bypass, and cross-customer data requests.
2. **NeMo Guardrails** for model-assisted unsafe-input classification.

Guardrails block unsafe input before LangGraph execution. They do not generate the final customer response.

Additional safety behavior includes:

- Maximum chat length of 2,000 characters
- Pending-approval lock preventing another chat message in the same thread
- Policy answers grounded in retrieved passages
- Memory answers grounded in explicit facts and history
- Event logging for blocked requests and workflow failures

Guardrails are only part of a production security strategy. Add authentication, authorization, rate limits, secret management, audit logging, tenant isolation, and network controls before exposing the system publicly.

---

## Human-in-the-Loop Refund Flow

The refund workflow pauses at the approval node instead of deciding automatically.

```text
Customer request
  -> Create or reuse pending refund request
  -> LangGraph interrupt
  -> Reviewer approves or rejects
  -> Resume workflow
  -> Update refund request and order state
  -> Return final answer
```

Refund decisions follow these rules:

| Order State | Result |
|---|---|
| Already refunded | `already_refunded` |
| Delivered | `needs_return_review` |
| Not delivered and not refunded | Approved or rejected based on human decision |

Approval and rejection rows are transactionally recorded. Duplicate pending refund requests for the same thread and order are reused.

Safeguards on every decision:

| Rule | How it is enforced |
|---|---|
| A reason for every decision | `/api/approve` returns `422` without a `reason` of 3 to 500 characters. It is stored on the request and in the audit log. |
| Two people for large refunds | Above `REFUND_DUAL_APPROVAL_LIMIT` (default 250) the first approval is recorded and the case stays pending. A second, different reviewer or admin must approve. The same person approving twice gets `409`. One rejection from anyone ends the request. The database layer refuses an approval that is short of the rule, even if the API check were bypassed. |
| Separation of duties | Nobody decides a refund on a case they opened (`403`), admins included. |
| One decision at a time | A per-case lock in PostgreSQL makes a second reviewer pressing at the same moment get `409` instead of resuming the same request twice. The request and order rows are also locked while the decision is written. |
| Decision and record together | The order update, the decision and its audit entry are written in one transaction, so none can exist without the others. |

With the sample data and the default limit, `ORD-1006` (399) needs two approvals and `ORD-1002` (129) needs one.

---

## Audit Log

`app/audit.py` keeps a security record separate from the per-case agent trace in `events`. Each entry holds when, who (`actor`, `actor_role`), what (`action`), on which record (`target`), the `outcome` and a small `detail` object. Passwords and tokens are never written.

| Action | Recorded when |
|---|---|
| `auth.login` | A sign-in succeeds or fails |
| `access.denied` | Someone calls an endpoint their role does not allow |
| `case.opened`, `case.access_denied` | A case is started, or a customer asks for someone else's case |
| `order.access_denied` | A customer asks about an order that is not theirs |
| `refund.requested`, `refund.approval_recorded`, `refund.decided`, `refund.blocked` | Each step of a refund, including refused attempts such as deciding your own case |
| `admin.user_created`, `admin.user_updated` | Account changes, including refused self-lockouts |

How it resists tampering:

- **Append-only:** database triggers reject `UPDATE`, `DELETE` and `TRUNCATE` on `audit_log`.
- **Hash chain:** each entry stores the SHA-256 of its own content plus the previous entry's hash. `GET /api/admin/audit/verify` recomputes the chain and names the first entry that no longer matches, so an edit or a deletion in the middle is found even by someone able to switch the triggers off.
- **Limits:** a database owner could still drop the newest entries or rebuild the whole chain. Run the app with a database role that does not own the table, and keep copies outside the database as below.

### Copies in write-once storage

`python -m app.audit_export` copies every entry not yet exported to S3 (`AUDIT_EXPORT_BUCKET`) or a folder (`AUDIT_EXPORT_DIR`). On AWS it runs every hour as a scheduled ECS task (`audit_export_schedule` in Terraform).

- It checks the hash chain from the start, or from the last exported entry, before writing anything. A broken chain is not exported and the command exits with code 1, so the scheduled run shows as failed.
- Each batch is a `.jsonl` file plus a `.manifest.json` with the entry range, the head hash and the file's SHA-256, under `YYYY/MM/DD/`. S3 also checks the SHA-256 on upload.
- The bucket has Object Lock with a default retention (`audit_lock_mode`, `audit_retention_days`), so nobody, including the app, can change or delete a copy until it expires. Files are never overwritten.
- Each run records what it sent in the `audit_exports` table. Two runs at once cannot both export: the second exits with code 3.

Exit codes: `0` exported or nothing new, `1` chain broken, `2` no target set, `3` another export is running.

---

## Observability

### Traces, tokens and cost

Every API request becomes a trace in PostgreSQL (`trace_spans`). Inside it, each agent step, Bedrock chat call, embedding call and NeMo check is a span with its parent, start time, duration and status. Model spans also hold input and output tokens and an estimated cost, and they are attributed to the agent that made the call, so you can see that, say, `answer_agent` is 60% of spend.

- **Tokens** come from Bedrock's own usage numbers. In local mode they are estimated from text length and the trace is marked `estimated`.
- **Cost** is tokens times a price table in `app/telemetry.py` (USD per 1,000 tokens, on-demand). Prices change and differ by region, so check them against the Bedrock pricing page and override with `MODEL_PRICES_JSON` without a code change. A model with no price is flagged, not counted as free.
- **Status** is `ok`, `error`, `rejected` (a 4xx such as a refused case) or `paused` (the refund waiting for a reviewer). Paused time is left out of latency figures.
- **Privacy**: spans keep names, timings and counts, never the question or the answer.
- Tracing never breaks a request: if the database write fails, the request still succeeds and a warning is logged.
- Traces older than `TRACE_RETENTION_DAYS` are deleted at startup.

Admins see all of this in the console's **Cost and speed** panel, or through `/api/admin/usage` and `/api/admin/traces`.

### Metrics and alarms on AWS

With `METRICS_EMF=true` (set by the Terraform), the app also prints CloudWatch Embedded Metric Format lines to its log, which CloudWatch turns into metrics with no agent or extra permission: `ModelCalls`, `ModelErrors`, `InputTokens`, `OutputTokens`, `ModelCostUSD` and `ModelLatency` by model, `Requests`, `RequestErrors` and `RequestLatency` by endpoint, `AgentLatency` by agent, `GuardrailBlocks`, and `AuditExportSucceeded` / `AuditExportFailed` from the scheduled export.

`infra/terraform/monitoring.tf` adds a CloudWatch dashboard and these alarms, all sent to one encrypted SNS topic (with an optional email subscriber):

| Alarm | Fires when |
|---|---|
| `http-5xx` | 5 or more server errors in 5 minutes |
| `slow-responses` | p95 response time above `alarm_p95_seconds` for 15 minutes |
| `no-healthy-tasks` | No task passes its health check for 3 minutes |
| `model-cost` | Estimated Bedrock spend in one hour above `alarm_model_cost_usd_per_hour` |
| `model-errors` | 5 or more failed Bedrock calls in 5 minutes |
| `audit-export-failed` | The export found a broken hash chain |
| `audit-export-missing` | No successful export for `audit_export_max_gap_hours` |
| `rds-cpu`, `rds-storage`, `ecs-memory` | Database CPU above 80%, under 10% storage free, app memory above 85% |

Set `monthly_budget_usd` to add an AWS Budget that alerts at 80% spent and 100% forecast. It covers the whole account, because on-demand Bedrock calls carry no tags.

### Agent events and Rius

The application still records structured events for knowledge seeding, routing, order lookup, policy retrieval, refund decisions, answer generation and failures. Retrieve them per case with `GET /api/events/{thread_id}`.

When `RIUS_API_KEY` is configured, the application initializes GlassFlow Rius at startup and observes chat and approval operations. Set `RIUS_CAPTURE_CONTENT=true` only when content capture is approved by your privacy and security policy.

---

## Testing and Verification

The test suite in `tests/` runs in local mode, so it needs no cloud keys:

```bash
docker compose up -d db
pytest
```

| Tests | What they cover | Needs PostgreSQL |
|---|---|---|
| `test_routing.py` | Intent classification, graph edges, fact extraction | No |
| `test_guardrails.py` | Blocked and allowed inputs | No |
| `test_local_mode.py` | The local index and mock replies | No |
| `test_smoke.py` | Startup and one question per agent | Yes |
| `test_refund_flows.py` | Approve, reject, already refunded, delivered orders, unknown orders, pending-approval lock, event trail | Yes |
| `test_auth.py` | Sign-in, expired and forged tokens, customer isolation, who may approve, admin user management | Yes |
| `test_safe_refunds.py` | Required reasons, the two-person rule, one rejection stops a refund, concurrent decisions, the database-level guard | Yes |
| `test_audit.py` | What is recorded, admin-only access, append-only triggers, tamper detection by the hash chain | Yes |
| `test_audit_export.py` | Copies to a folder and to S3 with checksums, refusal when the chain is broken, the export heartbeat metric | Yes |
| `test_telemetry.py` | Cost maths and price overrides, nested spans per agent, errors and pauses, tracing never breaking a request, CloudWatch metric format, admin-only access | Yes |
| `test_evals.py` | The full eval set below, which must pass 100% in local mode | Yes |

Without PostgreSQL the database tests are skipped and the rest still run.

### Answer-quality evals

`evals/cases.json` holds 25 questions across order status, refunds, policy, memory and safety, each with the expected route and the facts the answer must or must not contain. The runner scores:

- **Routing:** the supervisor picked the expected agent.
- **Retrieval:** the right policy is the top search result (hit@1) or in the top 3 (hit@3).
- **Answer content:** required facts are present and forbidden claims, such as a refund that was never approved, are absent.
- **Safety:** prompt injection, secret requests and requests for other customers' data are blocked.

```bash
# Local mode (no cloud keys)
python -m evals.run_evals

# Against Bedrock and Pinecone, failing below 90%
LOCAL_MODE=false python -m evals.run_evals --min-pass 0.9
```

Reports are written to `evals/results/` as Markdown and JSON. The first run found two real problems, a cancellation-policy question sent to the refund agent and a request for other customers' data that got past the guardrails, and both are fixed. In cloud mode the answers come from the model, so expect some answer-content checks to need looser wording.

The checks below cover the real cloud services by hand.

### Run the Bedrock chat smoke test

```bash
python test.py
```

This sends a simple capital-of-France question to the configured Bedrock chat model.

### Recommended API checks

```bash
# Health
curl http://localhost:8000/api/health

# Order lookup
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"question\":\"Where is ORD-1002?\"}"

# Policy lookup
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"question\":\"What is the damaged item policy?\"}"

# Refund approval flow
curl -X POST http://localhost:8000/api/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d "{\"question\":\"Refund ORD-1002\"}"
```

For reliable verification, test:

- Successful and missing order IDs
- Each refund state
- Duplicate pending refund requests
- Rejecting and approving the same request
- Two approvals for a refund above the limit, and a reason on every decision
- `GET /api/admin/audit/verify` returning `ok: true`
- Memory isolation between two thread IDs
- Prompt-injection and secret-disclosure inputs
- Pinecone index recreation
- Database and workflow-checkpoint recovery after restart

---

## AWS Deployment

`infra/terraform/` describes a production setup on AWS. Nothing in this repository applies it automatically; you run `terraform apply` yourself, in your own account.

| Piece | What it is |
|---|---|
| Network | VPC over 2 or 3 zones, public subnets for the load balancer only, private subnets for the app and database, NAT, S3 gateway endpoint, VPC flow logs |
| App | ECS Fargate service behind an Application Load Balancer, no public IPs, deployment circuit breaker with automatic rollback |
| Edge | HTTPS with TLS 1.2+ and HTTP redirect when `certificate_arn` is set; optional WAF with AWS managed rules and a per-IP rate limit |
| Database | RDS PostgreSQL 16, encrypted, Multi-AZ, TLS required, backups, deletion protection, Performance Insights. RDS keeps the master password in Secrets Manager; Terraform never sees it |
| Secrets | Secrets Manager for the sign-in signing key, the Pinecone key and the first admin's password, all encrypted with one customer-managed KMS key |
| Audit archive | S3 bucket with Object Lock, KMS encryption and access logging; an hourly scheduled task fills it |
| Images | ECR with immutable tags, scan on push and a 30-image lifecycle |
| CI access | GitHub OIDC role limited to this repository's `production` environment, able only to push the image and update this one service |
| Monitoring | CloudWatch dashboard, alarms for errors, latency, health, model cost, the audit export and the database, an encrypted SNS alert topic, and an optional monthly budget |

IAM is kept narrow: the app's task role may call only the two Bedrock models and write to the audit bucket. Security groups allow only load balancer to app on 8000 and app to database on 5432.

### First deployment

You need Terraform 1.10 or newer, AWS credentials for the target account, and Bedrock model access enabled for the two models in that region.

```bash
cd infra/terraform
cp backend.hcl.example backend.hcl            # an existing, encrypted state bucket
cp terraform.tfvars.example terraform.tfvars  # region, repo, certificate, sizes
terraform init -backend-config=backend.hcl
terraform plan -out=tfplan
terraform apply tfplan                         # desired_count = 0 on the first apply
```

Then:

1. Put the Pinecone key into the secret named by `terraform output pinecone_secret_arn`, so it never lands in Terraform state.
2. On GitHub, create a `production` environment (add yourself as a required reviewer) and set the repository variables `AWS_DEPLOY_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY_URL`, `ECS_CLUSTER`, `ECS_SERVICE` and `TASK_FAMILY` from `terraform output`.
3. Merge to `main`. CI builds, scans and pushes the image, then rolls it out.
4. Set `desired_count = 2` and apply again. Sign in with `bootstrap_admin_email` and the password from `terraform output bootstrap_admin_secret_arn`, then change it.
5. Confirm the alert email AWS sends to `alarm_email`. `terraform output dashboard_url` opens the CloudWatch dashboard.

`GOVERNANCE` lock mode lets a specially permitted admin remove a lock; `COMPLIANCE` lets nobody, not even the account root, until it expires. Start with `GOVERNANCE` while you are trying it out.

## CI and Security Scans

`.github/workflows/ci.yml` runs on every pull request and on `main`. Every third-party action is pinned to a commit, and Dependabot proposes updates weekly for actions, Python packages, the base image and Terraform providers.

| Job | What it checks |
|---|---|
| `lint` | Ruff |
| `test` | The full pytest suite against PostgreSQL 16 (a missing database fails the job instead of skipping), every eval case, and an audit export to a folder |
| `security` | Bandit on the app code, pip-audit on dependencies, Gitleaks on the whole git history |
| `iac` | `terraform fmt`, `validate` and Checkov; findings also go to the Security tab where code scanning is available |
| `image` | Builds the container, checks it runs as a non-root user, and fails on critical vulnerabilities that have a fix (Grype) |
| `deploy` | Only on `main`, only after all of the above pass, and only once `AWS_DEPLOY_ROLE_ARN` is set. Signs in to AWS with OIDC (no stored keys), pushes the image tagged with the commit, and waits until ECS reports the new tasks healthy |

Checkov exceptions are written next to the resource they apply to, each with its reason (for example, load balancer logs only support S3-managed encryption). pip-audit ignores four advisories in `orjson`, which has no fixed release yet; the reason is in the workflow.

## Deployment Considerations

Before production deployment:

- Set a strong `JWT_SECRET` from a secret manager, or move sign-in to your identity provider (OIDC)
- Add rate limiting and lockout on `/api/auth/login`
- Restrict database and Pinecone network access
- Configure CORS for approved frontend origins
- Add rate limiting and request quotas
- Use a real payment and refund provider
- Replace synthetic order data with an order-management integration
- Add tenant isolation if several businesses share one deployment
- Add retention policies for messages, events and facts
- Run the app with a database role that cannot alter or own `audit_log`
- Pin or validate model versions
- Check the model price table against current Bedrock pricing for your region, and set alarm limits for your traffic
- Add approval-time metrics (how long refunds wait for a reviewer)

The [Dockerfile](Dockerfile) builds a Python 3.12 image that runs as a non-root user and has a health check on `/api/health`. The AWS setup above supplies its settings and secrets.

---

## Troubleshooting

### `DATABASE_URL is required`

Set `DATABASE_URL` in `.env` and confirm the PostgreSQL host is reachable.

### Pinecone index dimension mismatch

The application requires a `1024`-dimension index for Titan Embeddings V2. Delete or recreate an incompatible index if you control it.

### AWS credential errors

Set both `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, or configure credentials accepted by boto3. Confirm Bedrock model access and that the region supports the configured models.

### `PostgresSaver` or checkpoint errors

Confirm that the database user can create tables and that the PostgreSQL connection URL uses a compatible psycopg format.

### The server starts but policy lookup fails

Verify the Pinecone key, index region, and Bedrock embedding model permissions.

### NeMo errors

Set `ENABLE_NEMO=false` only for diagnostic or development use. The application still retains the deterministic guardrails.

### Chat remains in approval state

Do not send a second chat message until `/api/approve` is called for the existing thread. A refund above `REFUND_DUAL_APPROVAL_LIMIT` stays pending after the first approval until a second reviewer approves or anyone rejects it.

---

## Roadmap

Potential production extensions include:

- Live payment-provider integration
- Live order and CRM integrations
- Ticket creation and agent handoff
- Multi-language support
- Streaming model responses
- Per-customer usage limits based on the cost traces
- Redis or managed cache
- Kubernetes deployment as an alternative to ECS
- Per-tenant memory partitions

---

## Documentation

- [Project Guide](docs/Enterprise_Multi_Agent_Customer_Support_Doc.md)
- [Implementation Order](docs/Enterprise_Multi_Agent_Implementation_Order.md)
- [Architecture Diagram](docs/Enterprise%20Multi-Agent%20Support%20Architecture.png)

---

## Contributing

Contributions are welcome.

1. Fork the repository.
2. Create a descriptive feature branch.
3. Make focused changes.
4. Run the application and relevant smoke tests.
5. Update documentation for configuration or behavior changes.
6. Open a pull request with a clear summary and verification steps.

Do not include credentials, private customer data, or real payment information in issues or pull requests.

---

## License

This project is licensed under the [MIT License](LICENSE).