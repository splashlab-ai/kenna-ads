# What the user needs to provide

A user can start with "Help me advertise my app." The agent uses the [launch brief](../skills/launch-meta-ads/references/launch-brief.md) to organize product information already available in the conversation or research. A new campaign can start without a spreadsheet, JSON file, list of asset IDs, or previous campaign.

## Ask only for missing details

Open one question at a time, use all the information in the answer, and skip questions the user has already answered. If the user cancels, pause. If neither the host nor the connected computer can display the question, ask it in chat and wait.

1. **Product and outcome.** Ask what the user wants to promote, for the website or app store link, and where the desired conversion happens. An app business might want website orders, app installs, or an in-app event. Confirm which countries to target.
2. **Spend and schedule.** Ask for the amount, currency, whether it is daily or total, and the intended dates. Establish whether the user wants a draft, paused creation, or live delivery after approval.
3. **Account and creative.** Help the user connect to Meta if needed. Offer the available accounts and relevant assets by name. Ask the user to provide media, select account assets, or delegate selection from a specified source.
4. **Review.** Suggest a structure, bid, audience, placements, and copy where appropriate. Explain how those choices support the user's goal. Include them in the plan for approval.

Explain early if the user requests another platform, an unsupported goal, or special ad categories. Keep the user's intended goal intact.

## User decisions and agent actions

| Input | User supplies or chooses | Agent handles |
| --- | --- | --- |
| Product | Name, site or store link, and any existing research or description | Reuse known product facts and ask for missing details. |
| Outcome | Installs, a supported in-app event, or website purchases | Map the outcome to a campaign objective and optimization settings. |
| Budget and markets | Amount, currency, daily or lifetime budget, target markets | Verify account currency and explain which campaign or ad set owns the budget. |
| Schedule and status | Start date, end date when applicable, paused or live delivery | Show exact dates in the account's time zone and execute the approved version. |
| Account and identity | Choose from accessible accounts, Pages, Pixels, and apps | Retrieve names, IDs, currency and time zone, and clarify ambiguous matches. |
| Media | Select files or existing assets, or delegate selection within a named source | Upload selected files when authorized, assign media to ad sets and show the selections. |
| Copy and destination | Supply or request copy and a headline, and select the actual landing page or store listing | Draft from known product facts and verify URLs and tracking parameters. |
| Advanced settings | Specify preferences or review suggestions | Show proposed audience, placements, bids, attribution and structure before creation. |

Example IDs and budgets are placeholders. Treat unresolved references as missing. A suggested setting becomes part of the executable plan when the user approves it.

## Find account assets

After authorization, show accessible accounts by name and verify the selected account's full ID, currency, and time zone. Use `assets` or `list_ad_assets` to retrieve candidates such as Pages, images, Pixels, and advertisable apps.

When an asset collection cannot be read, explain the lookup failure and keep any other collections that were read successfully. If a successful lookup does not return the required Pixel or app, check what the user needs to configure in Meta. A store URL, package name, or bundle ID cannot establish the Meta app ID.

For app events, verify the SDK or mobile measurement partner setup, or ask the user what is configured. Selecting the app alone does not establish that events are being recorded. The agent does not install a tracking SDK or configure event reporting for the user's product. When manual input is necessary, explain where to find it and why it matters.

If the user specifies a reference campaign, confirm which settings to inherit. Show choices when ad sets use different settings. Explicit user decisions override inherited settings. Reusing a budget, audience, or Page does not select the reference campaign's media.

## Select real media

The user can supply an attachment, select a readable local file, or choose existing media in an authorized Meta account. They can also say, for example, "Pick two product images from this account and leave the ads paused." Stay within that scope and show which files were chosen.

Upload a selected local file with `upload_ad_image_file` or `upload_ad_video_file`, or reuse its existing Meta asset identifier. For a video, use `get_ad_video_status` (CLI: `video-status ACCOUNT_ID VIDEO_ID`) to check whether Meta has finished processing it. Also resolve the thumbnail required by the creative. A completed upload does not guarantee approval for delivery. See the [README](../README.md) for supported uploads and limits.

A filename or draft ad copy is not an uploaded asset. Confirm the intended use of an attachment if it is ambiguous. With no selected media, continue drafting and leave the plan unready for creation. Once selection or delegated selection has been fulfilled, the agent sets `materials_confirmed: true` and assigns each asset to its ad set. Identify any asset shared across ad sets in the review. Follow the user's naming scheme when available.

## Match the conversion path

| Path | Details to resolve |
| --- | --- |
| App installs | Android or iOS, the matching store link, and the Meta app available to the account |
| In-app event | App install details plus the configured event, measurement setup, and optimization goal |
| iOS | App Store listing and applicable iOS or SKAdNetwork settings |
| Website purchase | Actual landing page, selected Pixel or dataset, and configured purchase event |

Native app creatives use the matching store URL. Deep links and measurement redirects are currently unsupported. Explain the limitation before substituting a different link or goal.

## Review, authorization, and testing

Show the account, goal, budget, targeting, schedule, copy, media and destination. Make clear which settings came from the user, an account lookup, a reference campaign, or an agent suggestion. Count a campaign budget once per campaign and an ad set budget once per ad set. Show daily and lifetime totals separately.

The host obtains approval before creating advertising objects. Kenna stages objects paused. Activate only an approved live plan for which the user has explicitly requested delivery. A previously approved, unchanged plan does not need the same approval twice.

For account setup, offer the host's protected credential input, a masked local password dialog, or a temporary form link. A user who explicitly chooses an ordinary chat message should know that the host can retain its contents in chat and tool history. See the [connection guide](local-auth.md).

Before testing against a real account, obtain or reuse confirmation of its name and full ID. Set `KENNA_TEST_ACCOUNT_ID` before preparing the plan. Keep the plan `PAUSED`, create the paused objects and read their status back. The plan's test marker continues to block activation even if the environment variable is later removed.

Kenna runs locally for one user performing one launch operation at a time. The host needs permission to read the installed files, run the code, and reach Meta. Report verification against a real host or real Meta account only if it has actually been completed.
