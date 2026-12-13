from __future__ import annotations

"""Compact, locally validated business context for dynamic test planning."""

import re

from .claims import _norm_key, _terms, _valid_citation


def _source_excerpt(sources, citation, radius=1):
    """Fetch a small verified window from the original source around a citation."""
    if not isinstance(sources, dict) or not _valid_citation(citation, sources):
        return None
    lines = sources[citation["file"]].splitlines()
    start = max(1, citation["line"] - radius)
    end = min(len(lines), citation["line"] + radius)
    return {"file": citation["file"], "start_line": start, "end_line": end,
        "lines": [f"{number}: {lines[number - 1][:500]}"
                  for number in range(start, end + 1)]}


def _endpoint_entities(endpoint):
    """Normalized entity names an endpoint operates on: object type and path nouns."""
    entities = set()
    name = _norm_key(endpoint.get("object_type"))
    if name:
        entities.add(name)
        if name.endswith("s") and len(name) > 3:
            entities.add(name[:-1])
    for segment in re.split(r"[/{}._-]+", str(endpoint.get("path", ""))):
        name = _norm_key(segment)
        if not name or len(name) < 3 or name.isdigit() \
                or name in {"api", "the"} or re.fullmatch(r"v\d+", name):
            continue
        entities.add(name)
        if name.endswith("s") and len(name) > 3:
            entities.add(name[:-1])
    return entities


def planning_context(graph, endpoint=None, limit=36, sources=None):
    """Return compact, locally validated context suitable for another model call."""
    terms = set()
    related_files = set()
    entities = set()
    if endpoint:
        text = " ".join(str(endpoint.get(key, "")) for key in
            ("path", "handler", "action", "object_type", "authorization_rule", "reason"))
        terms = _terms(text)
        related_files = {proof.get("file") for proof in endpoint.get("evidence", [])}
        entities = _endpoint_entities(endpoint)

    def score(item):
        haystack = " ".join(str(item.get(key, "")) for key in
            ("name", "description", "subject", "relationship", "object", "action", "rule_type",
             "condition", "result", "exceptions", "fields_involved", "question",
             "related_concepts", "why_it_matters", "dynamic_question", "dimension"))
        words = _terms(haystack)
        file_match = bool(related_files & {proof.get("file") for proof in item.get("evidence", [])})
        overlap = len(terms & words)
        entity_match = 0
        if entities:
            subject_object = f"{_norm_key(item.get('subject'))} {_norm_key(item.get('object'))} {_norm_key(item.get('name'))}"
            entity_match = int(any(entity in subject_object for entity in entities))
        return (entity_match, int(file_match), overlap, item.get("confidence") == "high")

    grounded_concepts = [item for item in graph.get("concepts", [])
                         if item.get("evidence_status") == "grounded"]
    grounded_rules = [item for item in graph.get("rules", [])
        if item.get("evidence_status") == "grounded"
        and item.get("claim_kind") in {"source_behavior", "documented_intent", "unknown"}
        and item.get("root_review_status", "supported") in {"supported", "root_added"}]
    hypotheses = [item for item in graph.get("rules", [])
        if item.get("evidence_status") == "grounded"
        and (item.get("claim_kind") == "model_inference"
             or item.get("root_review_status") in {"needs_review", "not_reviewed"})
        and item.get("dynamic_question")]
    unresolved = [item for item in graph.get("unknowns", []) if item.get("evidence")]
    review_findings = [item for item in graph.get("root_review_findings", [])
                       if item.get("evidence")]
    if endpoint:
        grounded_concepts = [item for item in grounded_concepts if max(score(item)[:3]) > 0]
        grounded_rules = [item for item in grounded_rules if max(score(item)[:3]) > 0]
        hypotheses = [item for item in hypotheses if max(score(item)[:3]) > 0]
        unresolved = [item for item in unresolved if max(score(item)[:3]) > 0]
        review_findings = [item for item in review_findings if max(score(item)[:3]) > 0]
        grounded_concepts.sort(key=score, reverse=True)
        grounded_rules.sort(key=score, reverse=True)
        hypotheses.sort(key=score, reverse=True)
        unresolved.sort(key=score, reverse=True)
        review_findings.sort(key=score, reverse=True)
    else:
        grounded_concepts.sort(key=lambda item: (item.get("kind", ""), item.get("name", "")))
        claim_rank = {"documented_intent": 0, "source_behavior": 1,
                      "model_inference": 2, "unknown": 3}
        grounded_rules.sort(key=lambda item: (claim_rank.get(item.get("claim_kind"), 4),
            item.get("confidence") != "high", item.get("subject", ""), item.get("object", "")))
        hypotheses.sort(key=lambda item: (item.get("subject", ""), item.get("object", "")))
        unresolved.sort(key=lambda item: item.get("question", ""))
        review_findings.sort(key=lambda item: (item.get("dimension", ""),
                                                item.get("description", "")))

    def compact(item, keys):
        value = {key: item.get(key) for key in keys} | {
            "evidence_status": item.get("evidence_status", "grounded"),
            "evidence": item.get("evidence", [])[:2]}
        if item.get("scope_type"):
            value["scope_type"] = item["scope_type"]
            value["source_scope"] = item.get("source_scope", [])
        if "root_review_status" in item:
            value["root_review_status"] = item["root_review_status"]
            value["root_review_reason"] = item.get("root_review_reason", "")
        excerpts = [_source_excerpt(sources, proof) for proof in item.get("evidence", [])[:1]]
        value["original_source_context"] = [excerpt for excerpt in excerpts if excerpt]
        return value

    return {"concepts": [compact(item, ("id", "name", "kind", "description"))
            for item in grounded_concepts[:limit]],
        "rules": [compact(item, ("id", "subject", "relationship", "object", "action",
            "rule_type", "condition", "result", "exceptions", "fields_involved", "effect",
            "claim_kind", "confidence", "dynamic_question"))
            for item in grounded_rules[:limit]],
        "hypotheses_to_verify": [compact(item, ("id", "subject", "relationship", "object",
            "action", "rule_type", "condition", "result", "exceptions", "fields_involved",
            "dynamic_question")) for item in hypotheses[:min(limit, 18)]],
        "unknowns": [compact(item, ("id", "question", "related_concepts", "why_it_matters"))
            for item in unresolved[:min(limit, 18)]],
        "root_review_findings": [compact(item, ("id", "dimension", "description"))
            for item in review_findings[:min(limit, 12)]],
        "conflicts": graph.get("conflicts", [])[:12],
        "reconciliation_pending": [item for item in
            graph.get("reconciliation", {}).get("pending_groups", [])][:8],
        "note": "Source behavior describes implementation. Documented intent describes project documentation. "
            "Neither alone proves a dynamic vulnerability; use configured expectations and HTTP evidence for verdicts. "
            "Root review findings are source-backed questions to guide dynamic verification, not verdicts. "
            "Each finding applies only to its listed assigned source ranges; a gap within that scope does not "
            "establish that the full project lacks the behavior. "
            "Reconciliation pending groups are cross-worker rule relations the Root could not resolve; "
            "treat them as open questions, not as findings."}
