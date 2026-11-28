# Campaign arguments

Assemble arguments from the conversation and the user's selected materials. Use local CLI stdin or optional stdio MCP; neither requires a user-prepared input file. Read the schema for current enum values. Use [references/launch-brief.md](references/launch-brief.md) for generic guided intake. Brand-specific templates are optional cases, not defaults.

- [CLI and MCP entry points](#cli-and-mcp-entry-points)
- [V2 object structure](#v2-object-structure)
- [Website Purchase example](#website-purchase-example)
- [App-specific values](#app-specific-values)
- [Targeting and attribution](#targeting-and-attribution)
- [Legacy traffic arguments](#legacy-traffic-arguments)

## CLI and MCP entry points

On macOS or Linux, resolve `scripts/kenna.sh` against the installed directory containing `SKILL.md`. Invoke the commands below as `sh "<skill-directory>/scripts/kenna.sh" COMMAND`. Run `setup` to check and repair the runtime. With Python 3.10+ and IANA time zone data installed, the Python entry point is `scripts/kenna_agent.py` in the same skill directory.

| CLI | Optional MCP | Purpose |
|---|---|---|
| `ask-user --json -` | `ask_user(prompt, choices?)` | Ask one non-secret question. Supply `{"prompt":"..."}` for text, or add `"choices":["...","..."]`. Read `status` (`answered`, `cancelled`, or `host_question_required`) and `answer` if answered. |
| `connection` | `get_meta_connection()` | Check local credentials without returning the Token |
| `connect-meta --dialog` | N/A | Open a masked credential prompt on a connected Mac desktop. |
| `connect-meta --form` | `start_meta_connection()` | Create a temporary local token-entry link and send the returned `authorization_url` to the user. |
| `connect-meta --token-stdin` | `connect_meta_token` | Save an explicitly supplied token. Use a host stdin transport, or use the MCP tool for a user who explicitly chose ordinary chat. Keep credentials out of CLI arguments and campaign objects. |
| `accounts` | `list_ad_accounts()` | Resolve the selected full account ID, currency and timezone |
| `assets ACCOUNT_ID` | `list_ad_assets(account_id)` | List Pages, images, Pixels and advertisable apps by name/ID for selection; report collection discovery errors |
| `reference ACCOUNT_ID CAMPAIGN_ID` | `get_reference_campaign(...)` | Read requested settings; CLI accepts `--adset-id` and `--ad-id` |
| `upload-image ACCOUNT_ID FILE` | `upload_ad_image_file(account_id, file_path)` | Pass the selected JPEG or PNG file's absolute path (up to 30,000,000 bytes). Keep the returned image hash. Hosts can also pass an inline attachment to `upload_ad_image(account_id, filename, image_base64)`. |
| `upload-video ACCOUNT_ID FILE` | `upload_ad_video_file(account_id, file_path)` | Pass the selected MP4 or MOV file's absolute path. The file streams in chunks. Check the intended placements (Facebook Feed allows up to 4 GB). Keep the video ID and supply a thumbnail image hash for the ad. |
| `video-status ACCOUNT_ID VIDEO_ID` | `get_ad_video_status(account_id, video_id)` | Check processing status with the known account and video ID before using the video. |
| `validate-campaign --json -` | `validate_campaign(spec)` | Validate the draft without account writes |
| `prepare-campaign --json -` | `prepare_campaign(spec)` | Save the complete plan as a local JSON receipt |
| `stage PLAN_ID` | `stage_launch(plan_id)` | Create paused objects after user confirmation |
| `activate PLAN_ID --confirm 'ACTIVATE PLAN_ID'` | `activate_launch(plan_id, confirmation)` | Activate only an explicitly confirmed ACTIVE plan |
| `status PLAN_ID --refresh` | `get_launch_status(plan_id, refresh=true)` | Read live status and links |

For `validate-campaign` and `prepare-campaign`, stdin is the `spec` object itself. MCP takes `{ "spec": ... }`. The host obtains user confirmation for account changes; no separate Kenna approval password or page exists.

| Tool | Input | Result |
|---|---|---|
| `get_reference_campaign` | `account_id`, `campaign_id`, optional `adset_id`, `ad_id` | Read-only reference settings and object choices. Resolve differing ad-set or creative settings before inheriting. |
| `validate_campaign` | `spec` object, including an incomplete draft | `valid`, field-level `errors` and `missing_fields`. This checks local consistency without publishing. |
| `prepare_campaign` | Complete `spec` object | Persisted plan receipt with plan ID and review information. |
| `stage_launch` | `plan_id` | Created paused objects or a recoverable partial receipt. |
| `activate_launch` | `plan_id`, receipt `confirmation_text` as `confirmation` | Activation result after the user's confirmation in the host. PAUSED plans and test mode cannot activate. |
| `get_launch_status` | `plan_id`, `refresh=true` | Read-back status and Ads Manager links. |

## V2 object structure

One `spec` represents one Campaign with `ad_sets[]`, each containing its own `ads[]`. For several Campaigns, repeat validation and preparation and show an aggregate review. The spec does not contain Meta credentials.

| Object | Required decisions and conditional fields |
|---|---|
| `spec` | `project`, `account_id`, `currency`, account IANA `timezone`, `creation_status`, `materials_confirmed: true`, `campaign`, `ad_sets`. Optional `account_name` and `reference_campaign_id` record the selected account/reference. |
| `campaign` | Exact `name`, `objective`, `budget_mode`, shared `bid_strategy`, `special_ad_categories`. CBO requires `budget`; ABO requires each ad set's budget. Ordinary commercial ads use an explicitly verified empty `special_ad_categories`. |
| `budget` | `type` is `daily` or `lifetime`; `amount` is an exact decimal string in the account's major currency units, such as `"350.00"`. |
| `ad_sets[]` | `name`, `start_time`, `destination_type`, `optimization_goal`, `promoted_object`, `attribution_spec`, `targeting`, `ads`. Lifetime budgets require `end_time`. EU/worldwide targeting requires `dsa_beneficiary` and `dsa_payor` when EU countries remain included. |
| `targeting` | Countries or `worldwide=true`, explicit `excluded_countries`, ages, `genders`, `audience_type`, interest/custom-audience lists, `device`, `placements`, and `advantage_audience`. Empty lists represent an explicit "none" or all genders, as applicable. |
| `ads[]` | Page, approved text, headline, CTA, destination, and an existing image hash or video ID plus thumbnail hash. Supply `filename` or `name`; when filename exists, any supplied name must equal its complete basename with the final extension removed. |

Explicit user values override selected reference values. Track provenance in the agent's review; only send schema-defined fields in `spec`. A reference Campaign ID documents provenance and does not automatically clone settings. Read the reference first and materialize each inherited value into the spec.

`materials_confirmed` records that the user selected the exact creative assets for this launch. It is required even if all asset IDs are populated. Do not set it because an asset was merely listed, suggested or present in a reference campaign. Explicit prior user selection, or a choice made within the user's explicit delegated source/scope, counts without a repeated question. Show the actual chosen materials. If material is missing, keep the draft incomplete and ask for a file/attachment or an existing account asset. A filename alone is not usable media; each ad still requires an image hash or video ID with thumbnail hash. The tool cannot independently prove a human selected the assets, so the host must honor this interaction rule.

## Website Purchase example

All IDs, asset hashes, dates, budgets and URLs below are fictional examples. Resolve actual values through the authorized account and the user's instructions. They are not any user's production settings and must never be used as defaults.

```json
{
  "spec": {
    "project": "ExampleApp",
    "account_id": "act_100000000001",
    "currency": "USD",
    "timezone": "America/Los_Angeles",
    "creation_status": "PAUSED",
    "materials_confirmed": true,
    "campaign": {
      "name": "ExampleApp | US | Website purchases | June 2030",
      "objective": "OUTCOME_SALES",
      "budget_mode": "CBO",
      "budget": {"type": "lifetime", "amount": "350.00"},
      "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
      "special_ad_categories": []
    },
    "ad_sets": [
      {
        "name": "US_all_18-65_all_broad_1",
        "start_time": "2030-06-01T09:00:00-07:00",
        "end_time": "2030-06-08T09:00:00-07:00",
        "destination_type": "WEBSITE",
        "optimization_goal": "OFFSITE_CONVERSIONS",
        "promoted_object": {
          "pixel_id": "300000000001",
          "custom_event_type": "PURCHASE"
        },
        "attribution_spec": [
          {"event_type": "CLICK_THROUGH", "window_days": 7},
          {"event_type": "VIEW_THROUGH", "window_days": 1}
        ],
        "targeting": {
          "countries": ["US"],
          "excluded_countries": [],
          "age_min": 18,
          "age_max": 65,
          "genders": [],
          "audience_type": "broad",
          "interests": [],
          "custom_audiences": [],
          "excluded_custom_audiences": [],
          "device": "all",
          "placements": "facebook_instagram",
          "advantage_audience": 0
        },
        "ads": [
          {
            "filename": "Prompt vs Result.v2.png",
            "page_id": "200000000001",
            "instagram_user_id": "400000000001",
            "image_hash": "11111111111111111111111111111111",
            "primary_text": "Explore our video creation workflow.",
            "headline": "Create with ExampleApp",
            "call_to_action": "LEARN_MORE",
            "destination_url": "https://example.com/exampleapp",
            "url_tags": "utm_source=meta&utm_medium=paid_social"
          }
        ]
      }
    ]
  }
}
```

Add ad sets to `ad_sets` and ads to the relevant `ads` list. For ABO, remove `campaign.budget`, set `campaign.budget_mode` to `ABO` and supply a `budget` on every ad set. The current spec uses one bidding strategy and target per Campaign, including ABO campaigns; differing bid targets require separate Campaign specs.

## App-specific values

For native Android installs, set `campaign.objective=OUTCOME_APP_PROMOTION`, `destination_type=APP`, `optimization_goal=APP_INSTALLS` and `targeting.device=Android`. Use the resolved values in `promoted_object`.

```json
{
  "application_id": "500000000001",
  "object_store_url": "https://play.google.com/store/apps/details?id=com.example.exampleapp"
}
```

Each ad's `destination_url` must identify that same store listing, and CTA should reflect the user's chosen action. The example application ID and package are fictional. This native app path currently accepts matching store URLs as creative destinations; keep a requested deep link or MMP redirect in the brief and report the validation limitation rather than substituting it silently.

For App event optimization, provide the verified `custom_event_type` in `promoted_object` and an allowed event optimization goal. `APP_INSTALLS` omits `custom_event_type`. `VALUE` requires `PURCHASE`. `LOWEST_COST_WITH_MIN_ROAS` requires `VALUE` and `campaign.roas_goal` as a multiplier string, such as `"1.2"`. `COST_CAP` requires `campaign.bid_amount` in account major currency units.

For iOS, select `targeting.device=iOS` and the matching App Store URL. Supply the explicit boolean `campaign.is_skadnetwork_attribution` and a `campaign.promoted_object` matching the ad set's application ID/store URL. Use separate Campaigns for iOS and Android. Retain reference OS version restrictions in `targeting.user_os` when provided. Validate the actual iOS, bid, schedule and attribution combination before preparing it.

For a video ad, supply `video_id` and `thumbnail_hash` in place of `image_hash`, and keep the original video filename when available. Reuse a selected account video ID or upload a selected local file using `upload-video ACCOUNT_ID FILE`. Reuse an account image hash for the thumbnail or upload the chosen thumbnail as an image. If processing is pending, keep the ID and recheck with `video-status ACCOUNT_ID VIDEO_ID` before staging. Uploading media does not activate an ad.

## Targeting and attribution

Supported devices are `all`, `Android`, `iOS` and `desktop`. `placements` is `automatic`, `facebook_instagram` or `manual`. Manual placement selection additionally needs `publisher_platforms` and the explicit positions for each selected publisher. Ages are 18-65, with 65 representing the 65+ upper group. Gender IDs are 1 for men and 2 for women; an empty list selects all genders.

Interest and custom-audience selection requires resolved IDs. Preserve explicit exclusions. `advantage_audience` records the chosen 0/1 setting; the validator reports combinations the current implementation cannot preserve. Use `attribution_spec` from the selected reference or the user's explicit choice. Do not insert the example's attribution window as a default.

The schema accepts explicit 1-day or 7-day click windows, and 1-day view/engaged-video-view windows. A supported schema value still requires Meta account and campaign validation. `validate_campaign` performs local checks; staging and activation verify permissions, assets and persisted Meta settings.

---

# Legacy traffic arguments

Send the three campaign objects plus `materials_confirmed` directly to `prepare_launch`. CLI `prepare --json -` receives the same top-level object. The strings below are demo values; resolve real identities and user-selected assets from the connected account.

```json
{
  "materials_confirmed": true,
  "campaign": {
    "name": "Trail shoes launch",
    "account_id": "act_100000000001",
    "page_id": "200000000001",
    "objective": "OUTCOME_TRAFFIC"
  },
  "ad_set": {
    "name": "US website traffic",
    "country": "US",
    "currency": "USD",
    "timezone": "America/Los_Angeles",
    "lifetime_budget": "350.00",
    "start_time": "2030-06-01T09:00:00-07:00",
    "end_time": "2030-06-08T09:00:00-07:00"
  },
  "ads": [
    {
      "name": "Grip",
      "headline": "Grip on loose trails",
      "primary_text": "A textured sole for your next trail walk.",
      "image_hash": "11111111111111111111111111111111",
      "destination_url": "https://example.com/trail-shoes"
    },
    {
      "name": "Comfort",
      "headline": "Comfort on long walks",
      "primary_text": "A cushioned fit for everyday trail walks.",
      "image_hash": "22222222222222222222222222222222",
      "destination_url": "https://example.com/trail-shoes"
    }
  ]
}
```

| Argument | Source and interpretation |
|---|---|
| `materials_confirmed` | Must be `true` only after the user has explicitly supplied or selected the exact materials used below. |
| `campaign` | Use the actual ad account ID and selected Page ID as strings. Take or propose a campaign name. The supported objective is website traffic (`OUTCOME_TRAFFIC`). |
| `ad_set` | One country (two-letter ISO code), USD currency and one total lifetime budget written as a decimal string in dollars. Use the ad account's IANA timezone and explicit ISO dates with the applicable UTC offset. Relative dates must be resolved and shown as absolute local dates. |
| `ads` | One single-image ad per variant. Carry forward the approved headline, primary text and landing-page URL. Resolve the image from the authorized account's library, or use the image hash returned by `upload_ad_image` for the selected attachment. Each ad shares the budget shown once on the ad set. |

The current delivery configuration uses Facebook Feed, ages 18-65+, link-click optimization, impression billing, lowest-cost bidding, and a Learn More button for standard commercial ads. Show these settings when reviewing the plan. Describe a missing input in the user's terms (for example, "which of the two Pages owns this launch?") so they can resolve it in the conversation.
