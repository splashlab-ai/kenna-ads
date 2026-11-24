# Generic conversational launch brief

Use this checklist internally. Start from a sentence such as "I want to run ads" or "Help me promote my app". Reuse the user's product research and previous answers. Open one short interactive question for the next missing decision; wait for the answer before deciding which question comes next.

## Opening a new conversation

When neither product nor goal is known, start with a free-text dialog in the user's language:

> Which product would you like to promote? You can send its website or app store link.

After the reply, offer "App installs", "In-app actions", and "Website purchases" only if the goal is still unknown. Confirm Meta before execution if the platform is unspecified. Explain the supported scope if the user requests a different platform.

**Continuing a partial brief.** Suppose the user already chose "Send people to our website, optimize for purchases, set a daily budget, and create the ads paused". Keep those decisions. If the URL is missing, open one free-text dialog: "Which page should the ad open? Please send the final landing page URL." If they supply a link, US, and USD 50/day in one reply, record all three and ask next about the missing start date. If they supply only the URL, a suitable next dialog is "What daily budget should I use? Include the amount and currency." Daily budgets can run without an end date when the user chooses that schedule. For a lifetime budget, resolve the end date. A missing token does not block these questions. When account access is needed, handle the credential through the separate connection flow in the skill. After the budget and assets are resolved, show a single review. These examples are separate turns, not a questionnaire to paste into chat.

## Progressive questions

| Stage | User-facing questions | Agent work and exit condition |
|---|---|---|
| Product and outcome | What product? Website/store link? Install, app event, or website purchase? | Reuse product context, confirm platform and supported conversion lane. A product URL is not a Meta asset ID. |
| Money and market | Which countries? Amount and currency? Daily or total? When should it run? | Keep user spending constraints. Read actual account currency/timezone when connected; resolve any mismatch. Total budget needs an end date. |
| Account | Connect Meta from the conversation if needed, then show an account picker. | Read authorized names/IDs from Meta. Keep a previous account choice. Use the skill's credential flow for tokens; keep them out of the ordinary business questionnaire. |
| Conversion setup | Which matching app or website dataset? Has the desired event been configured? | Read `applications` and `pixels`; distinguish failed discovery from empty results. App installs need an app ID/store; events need the actual event and measurement setup. Do not claim event readiness from an app name alone. |
| Materials | Upload a file, pick existing media, or explicitly delegate selection from a source. | Resolve real image hashes or video IDs/thumbnail hashes. No media blocks executable preparation, but not drafting. |
| Review | Is this plan correct? Create paused or enable the reviewed plan? | Present copy, selected materials, budget scope, dates, destination and targeting. Preserve an existing exact approval. |

Offer understandable choices when the user lacks advertising expertise. For example, explain daily versus full-period budget, or whether the budget is shared by the campaign. Propose simpler campaign structures and supported bidding/placement/attribution settings in the final review. Do not ask for every API field one by one. Do not silently insert an example budget, country, conversion goal or brand. User-delegated technical decisions can be proposed and confirmed together.

## Internal brief to fill from the conversation

```text
Product/app: <actual name>
Product facts and links: <known context>
Platform: Meta, confirmed
Outcome and conversion location: <installs / app event / website purchase>
Account: <selected actual name and ID>
Account currency and timezone: <read from Meta>
Page / optional Instagram: <verified selection>
App / Pixel and event: <verified IDs for chosen lane; unknown stays unknown>
Reference campaign and fields to inherit: <optional, or none>
Budget: <user amount, currency, daily/total and scope>
Schedule: <account-timezone start; end when needed>
Countries / exclusions: <user decision>
Audience, device, placements, attribution and bidding: <explicit or proposed for review>
Special ad category / beneficiary / payer: <verify applicability>
Structure and naming: <user rule or neutral proposal for this product>
Selected materials and assignment: <actual file/ID, chosen or delegated by user>
Copy / headline / CTA: <user supplied or agent draft for review>
Destination and tracking: <actual approved website or matching store URL>
Requested final state: <draft only / paused / active>
Unresolved items: <only what still blocks this lane>
Sources: <user / conversation / Meta read / selected reference / agent proposal>
```

Do not send this free-form brief directly to the API. Compile only schema-defined fields from [input.md](../input.md). `materials_confirmed` is an internal field the Agent sets after resolving the user's actual selection or authorized delegated choice; it is not another question or checkbox for the user.

## Conditional requirements

- **App installs:** Android or iOS, verified Meta App ID, corresponding store URL, and applicable iOS settings. An app must be associated with the advertising account. Prepare separate iOS/Android campaign plans where required by the current schema.
- **App event/value:** all app requirements plus the actual optimization event and tracking readiness. A store link does not prove events are configured. Current deep-link/MMP redirect creative destinations are unsupported; explain rather than rewriting them silently.
- **Website purchases:** actual landing page and selected account Pixel/dataset with Purchase configured. Ask about tracking setup if it cannot be verified.
- **All launches:** selected usable material, account/Page authorization, explicit spending constraint, schedule, targeting, and reviewed final state.
- **Unsupported:** explain current limits for unimplemented objectives or special ad categories. This tool does not create a Meta business, payment method, Pixel, registered app or measurement integration.

## Examples are never account defaults

The [sample campaign](sample-campaign.md) uses a fictional product. Never use its budget, audience, conversion goal or naming as defaults. A reference Campaign is optional; users with no existing campaigns can start a fresh plan once their Meta account and necessary assets are configured.
