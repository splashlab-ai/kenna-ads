# Recover an interrupted launch

Each launch has a local JSON receipt containing the plan, the steps attempted, the Meta object IDs already returned, and the most recently observed states. Kenna records a write before sending it and records its ID when Meta replies.

Use the original execution mode, account, and `KENNA_STATE_DIR`. Run the commands from the directory containing the installed `SKILL.md`. Replace `PLAN_ID` with the full plan ID from the original receipt.

```sh
sh scripts/kenna.sh status PLAN_ID --refresh
```

| Receipt state | What to do |
| --- | --- |
| Explicit rejection (`rejected`) | Fix the account or permission issue, then retry the original step. If the budget, media, or targeting changes, prepare the revised plan and obtain approval. |
| Uncertain creation result (`needs_reconciliation`) | Stop creating objects. Check the account in Meta for a matching creation time, name, and parent. |
| Uncertain activation result | Refresh the remote status. Keep paused and test plans paused. |
| Submitted (`submitted`) | Use the returned `effective_status` to distinguish review, rejection, and delivery. |

If you verify that Meta created the object, associate its ID with the original step. For example, to recover the ad at slot `ad:2`, use its verified ID as `REMOTE_ID`.

```sh
sh scripts/kenna.sh reconcile PLAN_ID ad:2 REMOTE_ID
sh scripts/kenna.sh stage PLAN_ID
```

Kenna checks the account, object type, name, parent, and relevant settings before saving the ID. If several objects match, continue investigating in Meta. Retain the original plan and receipt so completed steps can reuse their IDs.

Receipts support a single user running one launch operation at a time. Meta can process a request even if the response is lost. A timeout therefore leaves the result uncertain. Deleting the receipt or starting another plan can create duplicates.

If the state directory contains the legacy SQLite database `launches.sqlite3`, the current version stops. Keep the database and finish outstanding launches with v0.3. Use a fresh `KENNA_STATE_DIR` for new work only.
