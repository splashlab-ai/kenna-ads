# Kenna Ads

[![Install Kenna Ads in Codex or Claude Code. A sample campaign for Tandemboard, a team project management app, targets US website purchases at $30 per day and appears paused in Meta Ads Manager.](docs/assets/kenna-ads-overview.webp)](#install)

**Plan and publish Facebook and Instagram campaigns with your personal agent.**

Tell your agent what you want to promote. It uses the product details you have already shared to select a conversion event, plan the budget and audience, and pair your chosen creative with ad copy. Once you approve, it creates the ads in your Meta account, verifies their status, and returns a link to Ads Manager.

## Install

**Paste this into Codex or Claude Code.**

> Install the `launch-meta-ads` skill from the GitHub repository `splashlab-ai/kenna-ads` for my user account. Use the skills CLI, help me set up any missing tools, and run the offline demo. Then help me plan my first Meta campaign.

Or run this once in a terminal to install the skill for both agents across all your projects.

```sh
npx --yes skills add splashlab-ai/kenna-ads --skill launch-meta-ads -a codex claude-code -g -y
```

Installation uses Git and Node.js 22.20 or later with `npx`. The skill includes the ad tools. On macOS and Linux, its launcher checks Python and installs missing runtime components on first use. If your agent was already open and the skill does not appear, start a new session.

**Using ChatGPT dot?** Enable **Computers → Your computer → Allow access** in your dot's desktop profile and keep the app open. Ask your dot to install the skill there with the `codex` target and use `~/.agents/skills/launch-meta-ads/SKILL.md` for the offline demo. [Host instructions](docs/hosts.md)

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

![For a SaaS team subscription campaign, the personal agent selects the website Purchase event, plans a US audience and a $30 daily budget, and pairs a product demo with ad copy. After user approval, the created campaign appears in Meta Ads Manager with a Paused status.](docs/assets/kenna-ads-campaign-launch.webp)

## Creative files

| Asset | How to use it |
| --- | --- |
| Image | Upload a JPEG or PNG up to **30 MB (30,000,000 bytes)**, or select an existing account image by hash. |
| Video | Upload a selected MP4 or MOV directly from disk, or reuse an existing video ID. For Facebook Feed, plan for up to **4 GB per video**. Kenna streams uploads in chunks and applies no extra file size or duration cap. |
| Video thumbnail | Select an account image or upload one. Kenna uses its image hash with the video ID and checks that Meta has finished processing before creating the ad. |

The agent can pass a local path to the CLI or the file-based MCP tools without putting the file contents in chat. Meta determines eligibility for each placement based on the format, duration, aspect ratio, and file size. [Meta Ads Guide](https://www.facebook.com/business/ads-guide) | [Ad Images API](https://developers.facebook.com/docs/marketing-api/reference/ad-account/adimages/) | [Ad Videos API](https://developers.facebook.com/docs/marketing-api/reference/ad-account/advideos/)

Kenna runs on your computer. You can try its offline demo with simulated data before connecting Meta. Creating actual ads requires access to your Meta account and a choice of creative. Paused plans stay paused, and test plans block activation.

For Muse, local plugins, or the optional MCP tools, see the [host guide](docs/hosts.md). The complete source is also distributed as `kenna-ads-1.0.0.zip`.

## License

You may self-host and modify Kenna Ads, run ad campaigns for clients, and charge for campaign work and deliverables. Client permissions and ad platform terms still apply. You may share forks free of charge under the same license.

Reselling the tool, bundling it in a paid product, or offering its functionality to third parties as a hosted or managed service requires prior written authorization from Splash Lab Hong Kong Limited. This includes free and single-customer hosting. See the [Kenna Community License 1.0](LICENSE).
