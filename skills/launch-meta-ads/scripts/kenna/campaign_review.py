"""Review information shared by the agent and the owner's approval page."""
from __future__ import annotations


def money(plan, minor):
    digits = plan["currency_digits"]
    factor = 10 ** digits
    amount = f"{minor // factor:,}"
    if digits:
        amount += f".{minor % factor:0{digits}d}"
    return f"{plan['currency']} {amount}"


def campaign_summary(plan):
    campaign = plan["campaign"]
    budgets = []
    if campaign["budget_mode"] == "CBO":
        budget = campaign["budget"]
        budgets.append({"scope": campaign["name"], "level": "campaign", "type": budget["type"],
                        "amount": money(plan, budget["minor"])})
    else:
        for group in plan["ad_sets"]:
            budget = group["budget"]
            budgets.append({"scope": group["name"], "level": "ad_set", "type": budget["type"],
                            "amount": money(plan, budget["minor"])})
    groups = []
    for group in plan["ad_sets"]:
        groups.append({
            "name": group["name"], "index": group["index"],
            "destination_type": group["destination_type"],
            "optimization_goal": group["optimization_goal"],
            "promoted_object": group["promoted_object"],
            "targeting": group["targeting"], "attribution_spec": group["attribution_spec"],
            "start_time": group["start_time"], "end_time": group.get("end_time"),
            "bid_strategy": group.get("bid_strategy", campaign["bid_strategy"]),
            "bid_amount": group.get("bid_amount", campaign.get("bid_amount")),
            "roas_goal": group.get("roas_goal", campaign.get("roas_goal")),
            "dsa_beneficiary": group.get("dsa_beneficiary"), "dsa_payor": group.get("dsa_payor"),
            "ad_count": sum(ad["ad_set_index"] == group["index"] for ad in plan["ads"]),
        })
    totals = {period: money(plan, value) for period, value in plan["budget_totals"].items() if value}
    return {
        "project": plan["project"], "account": plan["account_id"],
        "account_name": plan.get("account_name"), "campaign": campaign["name"],
        "objective": campaign["objective"], "budget_mode": campaign["budget_mode"],
        "budgets": budgets, "budget_totals": totals,
        "budget_note": "Daily budgets apply each day. Daily and lifetime totals are shown separately.",
        "account_timezone": plan["timezone"], "creation_status": plan["creation_status"],
        "reference_campaign_id": plan.get("reference_campaign_id"),
        "campaign_count": 1, "ad_set_count": len(groups), "ad_count": len(plan["ads"]),
        "is_skadnetwork_attribution": campaign.get("is_skadnetwork_attribution"),
        "ad_sets": groups,
    }
