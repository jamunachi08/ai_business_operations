# User guide — AlphaX AI Operations

## Who can use it
Users with a role listed in **AI Operations Settings → Guardrails → Roles Allowed to Use AI**
(default: System Manager, AI Operations Specialist). The Pipeline Board only needs normal Opportunity access.

## First-time setup (administrator)
1. Open **AI Operations Settings**.
2. **Provider** tab: pick the provider and fill Base URL, API Key and the two model names.
   * OpenAI — `https://api.openai.com/v1`, e.g. `gpt-4o-mini` / `gpt-4o`
   * Google Gemini — `https://generativelanguage.googleapis.com/v1beta/openai`, e.g. `gemini-2.5-flash`
   * Ollama / on-premise — `http://<host>:11434/v1`, key may be empty
   * Anthropic — provider *Anthropic*, leave Base URL empty
   * Azure OpenAI — provider *Azure OpenAI*, Base URL `https://<resource>.openai.azure.com`, model = deployment name
3. Click **Test Connection**.
4. **Guardrails** tab: set rate limit, daily token budget, and whether record-level data may leave the server.
   Turn *Send Record-Level Data* off if your data-residency policy forbids sending customer data to a hosted model.
5. Assign **AI Operations Specialist** to the people who will use the features, and **AI Risk Approver** to those who may override blocking limits.

## The AI sidebar
Click ✦ (bottom corner) or press **Ctrl/Cmd + Shift + I**. **Esc** closes it. Arrow keys move between tabs.

* **Overview** — four live KPIs, this week's risk events, **Generate briefing**.
* **Risk** — on a document: its risk score and each applicable limit with a utilisation bar. Elsewhere: recent risk events.
* **Insights** — on a deal document: **Deal summary** and **Inspect patterns**, plus the history of AI output for that record.
* **Ask** — *Query my data* answers questions from records you are allowed to see ("Top 5 customers by overdue amount");
  *Chat about this page* streams an answer that can use the open document as context.
* **Link tabs** — when ticked, list filters you set in one browser tab follow into your other tabs.

The sidebar remembers whether it was open and which tab you used, in every tab of the browser.

## Buttons on documents
Sales Order, Quotation, Opportunity, Sales Invoice and Purchase Order get an **AI** menu:
* **Deal Summary** (Opportunity, Quotation, Sales Order) — optional notes, then bull case, bear case, biggest risk, sentiment.
* **Inspect Patterns** — is the amount unusual, where did approval wait longest, how often was it edited, is the discount out of line.
* **Risk Check** — every AI Risk Limit with its current value; nothing is blocked by this check.
A coloured **AI Risk** indicator appears at the top of the form when a score exists.

## AI Dashboard (`/app/ai-dashboard`)
* KPI cards: net revenue, gross margin, overdue receivables, DSO, open pipeline, risk events, late work orders.
  Each card lists what makes up the number (attribution) — click a name to open it.
* Drag cards to reorder (keyboard: focus a card, **Alt + Arrow**). Your order is saved.
* **Executive briefing** and **Cross-module co-movement** (optionally describe an event, e.g. "price increase on 1 Oct").
* Menu: **Export CSV**, **Print / Save as PDF**, **Reset card order**. Auto-refreshes every few minutes while visible.

## AI Rule Builder (`/app/ai-rule-builder`)
1. Choose the DocType.
2. Describe the rule: *"Block sales orders above 250,000 when the discount exceeds 15%"*.
3. **Generate rule** — conditions appear as editable rows. Fields marked ✦ are computed metrics (margin, credit utilisation…).
4. Adjust, drag ⋮⋮ to reorder, pick the rule type:
   * **Warn on Save** — orange message, save continues.
   * **Block on Save** / **Block on Submit** — the user cannot proceed.
   * **Workflow Gate** — blocks a workflow transition into the target state.
5. **Test against a record** to see which conditions would fire, then **Save Rule**.

Conditions describe the *problem* situation. "Warn if margin < 20%" → condition `Gross Margin % < 20`.
For auto-approval requests the builder gives you an expression to paste into the **Approve** transition's
*Condition* field in your Workflow; the app itself never approves documents.

## Risk limits (`AI Risk Limit`)
| Limit type | Measures |
|---|---|
| Max Document Amount | grand total in company currency |
| Max Customer Outstanding | customer's open receivable incl. unbilled orders |
| Max Credit Utilization % | (outstanding + this document) / credit limit |
| Max Customer Concentration % | customer share of trailing-365-day sales incl. this document |
| Min Gross Margin % | gross profit / net amount across items |
| Max Discount % | largest line or document discount |
| Max Daily Total per User | today's total of this DocType created by the user, incl. this one |

Choose **Enforce On** (Save, Submit, Save and Submit, Workflow Transition + target state), **Action** (Block/Warn),
optionally **Only for Users with Role** (quota for a role) and an **Override Role**.
Every block, warning and override is written to **AI Risk Event**. Settings → *Risk Enforcement* can switch the whole
system to *Warn Only* or *Disabled* during roll-out.

## Quotation approval workflow (optional)
Settings → Risk & Rules → **Install Quotation Approval Workflow (inactive)** creates
Draft → Under Review → Approved / Rejected. Add a limit with *Enforce On = Workflow Transition* and target state
*Approved*, review the workflow, then tick **Is Active**.

## Arabic
Switch your language to Arabic: the sidebar flips to right-to-left and labels are translated.
Settings → *Response Language* controls the language of AI-written text (User Language / English / Arabic).
