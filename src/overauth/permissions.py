"""Compare evidence with an operator-supplied permission snapshot, without I/O."""

from collections import Counter


def _key(row):
    if not isinstance(row, dict):
        raise ValueError("permission entries must be objects")
    key = tuple(row.get(field) for field in ("actor", "resource", "action"))
    if not all(isinstance(value, str) and value.strip() == value for value in key):
        raise ValueError("actor, resource, and action must be strings without surrounding whitespace")
    actor, _, action = key
    method, _, path = action.partition(" ")
    if not actor or method not in {"GET", "POST", "PUT", "PATCH", "DELETE"} or not path.startswith("/"):
        raise ValueError("provide an actor and a route action such as GET /documents/{id}")
    return key


def index_rows(rows, field):
    if not isinstance(rows, list):
        raise ValueError(f"{field} entries must be a list")
    allowed = {"allow", "deny"} if field == "expected" else {"allowed", "denied", "unknown", "not_run"}
    indexed = {}
    for row in rows:
        key = _key(row)
        if not isinstance(row.get(field), str) or row[field] not in allowed:
            raise ValueError(f"invalid {field} value")
        if field == "expected" and not (isinstance(row.get("basis"), str) and row["basis"].strip()):
            raise ValueError("permission expectations require a basis from the fixture or specification")
        if key in indexed:
            raise ValueError(f"duplicate {field} entry for {key}")
        indexed[key] = row
    return indexed


def assess(rule, observed):
    expected = rule["expected"] if rule else "unknown"
    verdict = {
        ("allow", "allowed"): "as_expected",
        ("deny", "denied"): "as_expected",
        ("allow", "denied"): "unexpected_denial",
        ("deny", "allowed"): "unexpected_access",
    }.get((expected, observed), "inconclusive")
    return {"expected": expected, "observed": observed, "verdict": verdict,
            "basis": rule["basis"] if rule else None}


def score_snapshot(policy, evidence):
    if not isinstance(policy, dict) or not isinstance(evidence, dict):
        raise ValueError("the policy and evidence files must contain JSON objects")
    snapshot = policy.get("snapshot")
    if not isinstance(snapshot, str) or not snapshot.strip() or evidence.get("snapshot") != snapshot:
        raise ValueError("policy and evidence must identify the same fixture snapshot")
    rules = index_rows(policy.get("permission_expectations"), "expected")
    if "observations" in evidence:
        entries = evidence["observations"]
    else:
        graph = evidence.get("exploration_graph")
        receipts = graph.get("executed_cases") if isinstance(graph, dict) else None
        if not isinstance(receipts, list):
            raise ValueError("provide observations or an audit report containing execution receipts")
        entries = [r.get("permission") if isinstance(r, dict) else None for r in receipts]
    observations = index_rows(entries, "observed")
    rows = []
    for key in sorted(rules.keys() | observations.keys()):
        actor, resource, action = key
        observation = observations.get(key)
        rows.append({"actor": actor, "resource": resource, "action": action,
                     **assess(rules.get(key), observation["observed"] if observation else "not_run")})
    return {"snapshot": snapshot, "results": rows,
            "counts": dict(Counter(row["verdict"] for row in rows))}
