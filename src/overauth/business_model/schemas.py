from __future__ import annotations

"""JSON Schema builders shared by the business-model stages."""



def _obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": required if required is not None else list(properties),
            "additionalProperties": False}


def _arr(item, maximum=None):
    result = {"type": "array", "items": item}
    if maximum is not None:
        result["maxItems"] = maximum
    return result


def _citation_schema(files):
    return _obj({"file": {"type": "string", "enum": files},
        "line": {"type": "integer", "minimum": 1},
        "quote": {"type": "string", "maxLength": 220}})


def _schemas(files, limits=None):
    limits = limits or {"concepts": 35, "rules": 40, "unknowns": 18}
    citation = _citation_schema(files)
    concept = _obj({
        "name": {"type": "string", "maxLength": 80},
        "kind": {"type": "string", "enum": ["actor", "role", "resource", "action",
            "relationship", "state", "field", "tenant", "workflow", "other"]},
        "description": {"type": "string", "maxLength": 220},
        "aliases": _arr({"type": "string", "maxLength": 80}, 8),
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "evidence": _arr(citation, 3),
    })
    rule = _obj({
        "subject": {"type": "string", "maxLength": 80},
        "relationship": {"type": "string", "enum": ["owns", "created_by", "member_of",
            "assigned_to", "tenant_of", "role_grants", "can_access", "transitions_to",
            "depends_on", "other"]},
        "object": {"type": "string", "maxLength": 80},
        "action": {"type": "string", "maxLength": 80},
        "rule_type": {"type": "string", "enum": ["authorization", "workflow",
            "calculation", "validation", "notification", "configuration", "other"]},
        "condition": {"type": "string", "maxLength": 220},
        "result": {"type": "string", "maxLength": 300},
        "exceptions": {"type": "string", "maxLength": 220},
        "fields_involved": _arr({"type": "string", "maxLength": 80}, 12),
        "effect": {"type": "string", "enum": ["allow", "deny", "conditional", "unknown"]},
        "claim_kind": {"type": "string", "enum": ["source_behavior", "documented_intent",
            "model_inference", "unknown"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "dynamic_question": {"type": "string", "maxLength": 220},
        "evidence": _arr(citation, 3),
    })
    unknown = _obj({
        "question": {"type": "string", "maxLength": 220},
        "related_concepts": _arr({"type": "string", "maxLength": 80}, 8),
        "why_it_matters": {"type": "string", "maxLength": 180},
        "evidence": _arr(citation, 2),
    })
    worker = _obj({"summary": {"type": "string", "maxLength": 400},
        "concepts": _arr(concept, limits["concepts"]),
        "rules": _arr(rule, limits["rules"]),
        "unknowns": _arr(unknown, limits["unknowns"])})
    return worker


def _review_schema(files, limits=None):
    """Schema for Root's independent, source-grounded review of worker output."""
    limits = limits or {"concepts": 35, "rules": 40, "unknowns": 18}
    citation = _citation_schema(files)
    worker_schema = _schemas(files, limits)
    concept = worker_schema["properties"]["concepts"]["items"]
    rule = worker_schema["properties"]["rules"]["items"]
    unknown = worker_schema["properties"]["unknowns"]["items"]
    review = _obj({
        "claim_id": {"type": "string", "maxLength": 100},
        "status": {"type": "string", "enum": ["supported", "needs_review"]},
        "reason": {"type": "string", "maxLength": 180},
        "evidence": _arr(citation, 2),
    })
    gap = _obj({"dimension": {"type": "string", "maxLength": 100},
        "description": {"type": "string", "maxLength": 180},
        "evidence": _arr(citation, 2)})
    return _obj({
        "summary": {"type": "string", "maxLength": 300},
        "concept_reviews": _arr(review, limits["concepts"]),
        "rule_reviews": _arr(review, limits["rules"]),
        "unknown_reviews": _arr(review, limits["unknowns"]),
        "additional_concepts": _arr(concept, min(12, limits["concepts"])),
        "additional_rules": _arr(rule, min(12, limits["rules"])),
        "additional_unknowns": _arr(unknown, min(8, limits["unknowns"])),
        "coverage_gaps": _arr(gap, 8),
    })


def _document_rule_schema(files, rule_limit=32):
    """Small schema for high-recall reading of user-facing project documents."""
    citation = _obj({"file": {"type": "string", "enum": files},
        "line": {"type": "integer", "minimum": 1}})
    rule = _obj({
        "statement": {"type": "string", "maxLength": 430},
        "kind": {"type": "string", "enum": ["authorization", "workflow", "calculation",
            "validation", "notification", "configuration", "other"]},
        "evidence": _arr(citation, 5),
    }, required=["statement", "evidence"])
    return _obj({"rules": _arr(rule, rule_limit)})


def _document_review_schema(files, rule_limit=32, addition_limit=18, require_all=False,
                           rule_ids=None):
    """Compact Root patch schema that makes each source claim's disposition explicit."""
    citation = _obj({"file": {"type": "string", "enum": files},
        "line": {"type": "integer", "minimum": 1}})
    rule = _document_rule_schema(files, addition_limit)["properties"]["rules"]["items"]
    rule_id = ({"type": "string", "enum": list(rule_ids)} if rule_ids is not None
               else {"type": "string", "maxLength": 32})
    decision = _obj({
        "rule_id": rule_id,
        "status": {"type": "string", "enum": ["supported", "remove"]},
        "reason": {"type": "string", "maxLength": 140},
        "evidence": {"type": "array", "items": citation,
            "minItems": 1, "maxItems": 2},
    })
    decisions = _arr(decision, rule_limit)
    if require_all:
        decisions["minItems"] = rule_limit
        decisions["uniqueItems"] = True
    return _obj({"decisions": decisions,
        "additions": _arr(rule, addition_limit)})
