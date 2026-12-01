"""Handoff criterion for 活字版房工艺编码."""


RULE = {"metric": 'collision_fraction', "operator": '<=', "threshold": 0.42,
        "success_action": 'install_typecase_mapping', "fallback_action": 'increase_hash_buckets'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
