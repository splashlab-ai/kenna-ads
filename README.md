# Kenna Ads

**Give your personal agent the tools to launch Meta ads with one install.**

Tell your agent what you want to promote on Facebook or Instagram. It uses the product details you have already shared, asks for what is missing, and puts the budget, audience, copy, and creative in front of you for review. Once you approve, it creates the ads in your own Meta account.

[Install](#install) | [Try a prompt](#try-a-prompt) | [Explore the features](#what-your-agent-can-do)

## Install

Download `kenna-ads-1.0.0.zip` and unzip it, or use a local checkout. Open the extracted folder in your agent and say “Set up Kenna Ads for me.” On macOS and Linux the agent runs the installer below for its host, which checks Python and time zone data and installs missing runtime components for your user account. The host CLI must already be available. Open a new session after installation.

| Agent | Install command |
| --- | --- |
| Codex | `sh scripts/kenna.sh install codex` |
| Claude Code | `sh scripts/kenna.sh install claude` |

**Using ChatGPT dot?** Unzip the project into your Downloads folder. In the ChatGPT desktop app, open your dot's profile and select **Computers → Your computer → Allow access**. Confirm and keep the app open and your computer online. Start your first message with “Use the kenna-ads folder in my Downloads, run setup for me, and help me launch an ad.” [Local access for dot](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)

## Try a prompt

> Help me advertise my app on Meta. Use what you already know about the product and ask me for anything else you need. Show me the budget, copy, and creative first. Once I approve, create the ads and leave them paused.

Your agent asks one question at a time in a question card or local Mac dialog. If neither is available, it asks the same question in chat. For example, if you already chose website purchases and a daily budget, the next card can ask for the landing page, followed by the amount and currency. Cancel a question to pause the intake.

Connect Meta from the conversation using an existing access token with access to your ad account. Your agent can open a protected credential field, a masked Mac dialog, or a short-lived form on the same computer. If you specifically choose to paste the token in an ordinary chat message, your chat or tool history may retain it. After saving it, the agent checks access and lets you choose your ad account by name. [Local connection guide](docs/local-auth.md)

## What your agent can do

| Task | What your agent does |
| --- | --- |
| Set the conversion goal | Match app installs or supported in-app events to the right Meta app and store listing. For website purchases, use your landing page and Meta Pixel. |
| Plan the spend | Check the account currency and time zone. Set a daily or lifetime budget at the campaign or ad set level, then show you the audience, placements, and schedule. |
| Prepare the ads | Upload selected images or videos from your computer, or reuse media already in your ad account. Pair each creative with copy, a headline, and a destination. Ask the agent to reuse settings from a specific campaign if you have one. |
| Create and verify | Create the approved campaign, ad sets, and ads. Keep them paused if requested. Enable delivery only with your explicit approval, then check the status in Meta and return the Ads Manager links. |

**Try it without spending.** Say “Run the Kenna Ads offline demo.” Your agent runs `sh scripts/kenna.sh demo` with simulated data. The demo makes no requests to Meta.

## Creative files

| Asset | How to use it |
| --- | --- |
| Image | Upload a JPEG or PNG up to **30 MB (30,000,000 bytes)**, or select an existing account image by hash. |
| Video | Upload a selected MP4 or MOV directly from disk, or reuse an existing video ID. For Facebook Feed, plan for up to **4 GB per video**. Kenna streams uploads in chunks and applies no extra file size or duration cap. |
| Video thumbnail | Select an account image or upload one. Kenna uses its image hash with the video ID and checks that Meta has finished processing before creating the ad. |

The agent can pass a local path to the CLI or the file-based MCP tools without putting the file contents in chat. Meta determines eligibility for each placement based on the format, duration, aspect ratio, and file size. [Meta Ads Guide](https://www.facebook.com/business/ads-guide) | [Ad Images API](https://developers.facebook.com/docs/marketing-api/reference/ad-account/adimages/) | [Ad Videos API](https://developers.facebook.com/docs/marketing-api/reference/ad-account/advideos/)

## Execution notes

The agent reads the [launch skill](skills/launch-meta-ads/SKILL.md), runs `sh scripts/kenna.sh setup` from the project folder, and fills in the campaign template from your answers. It calls the local CLI through the same launcher. Live creation requires an authorized Meta account and selected media. Your agent can draft a plan while you gather creative.

Your agent and its host collect your approval for live spend. Kenna enforces the pause setting on paused plans and blocks activation on test plans.

Codex and Claude Code have local installers. The Muse installer still needs testing in Muse. The full path from dot to ad creation in a real Meta account also awaits verification. [Agent installation details](docs/hosts.md)
