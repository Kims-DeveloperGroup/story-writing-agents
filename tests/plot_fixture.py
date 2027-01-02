"""Deterministic Plot fixtures that consume only admitted reference ranges."""


def plot_fixture_source(turn, path):
    return "".join("".join(item.text.splitlines(keepends=True)[item.start_line - 1:item.last_line])
                   for item in turn.references if item.path == path)


def plot_fixture_json(turn, path):
    import json
    if path == "outline/history":
        paths = tuple(item.path for item in turn.references
                      if item.path == path or item.path.startswith(path + "/"))
        source = "".join(plot_fixture_source(turn, part) for part in paths)
    else:
        source = plot_fixture_source(turn, path)
    return json.loads(source.replace("\n", "")) if source else None


def plot_fixture_index(turn):
    """Decode the actual on-demand index retrieved by the synthetic provider."""
    import json
    rows = [json.loads(row) for row in plot_fixture_source(turn, "outline/index").splitlines()]
    return {
        "targets": {row["scope"]: row["target"] for row in rows if "target" in row},
        "editable_sources": [row["editable_source"] for row in rows if "editable_source" in row],
        "proposal_ranges": {row["proposal_id"]: row["location"] for row in rows
                            if "proposal_id" in row and "location" in row and row.get("availability", "ready") == "ready"},
        "proposal_rows": {row["proposal_id"]: row for row in rows if "proposal_id" in row},
    }


def plot_fixture_payload(turn):
    payload = dict(turn.payload)
    payload["draft"] = plot_fixture_source(turn, "outline/draft")
    payload.update(plot_fixture_index(turn))
    history = plot_fixture_json(turn, "outline/history")
    payload["answers"] = history["dialogue"] if history else []
    if payload.get("author_input") is not None:
        payload["answers"].append({"text": payload["author_input"]})
    review = plot_fixture_json(turn, "outline/review")
    if review:
        payload["previous_review"] = review
    return payload


def plot_fixture_quality(turn, assessments):
    from story_writing_agents.writing_outline import inspect_outline
    from story_writing_agents.writing_outline._document import substantive_evidence

    definitions = turn.output_schema["$defs"]

    def scope_keys(schema):
        if "$ref" in schema:
            return scope_keys(definitions[schema["$ref"].rsplit("/", 1)[-1]])
        if "anyOf" in schema:
            return tuple(key for variant in schema["anyOf"] for key in scope_keys(variant))
        return tuple(schema.get("enum", ()))

    draft = plot_fixture_source(turn, "outline/draft") if getattr(turn, "references", ()) else None
    structure = inspect_outline(draft) if draft is not None else None
    anchors = []
    for scope in scope_keys(definitions.get("qualityWrittenScope", {})):
        assessed_quote = assessments.get(scope, {}).get("evidence")
        if structure is None:
            quote = assessed_quote[:160] if assessed_quote else None
        else:
            source = structure.scope_text(scope) or ""
            candidates = [assessed_quote, *(line.strip().removeprefix("- ") for line in source.splitlines())]
            quote = next((candidate[:160] for candidate in candidates
                          if candidate and substantive_evidence(source, candidate[:160])), None)
        if quote:
            anchors.append({"section": scope, "quote": quote})
        if len(anchors) == 2:
            break
    anchors.extend({"section": scope, "quote": None}
                   for scope in scope_keys(definitions.get("qualityMissingScope", {}))[:2 - len(anchors)])
    return {
        "field_roles": {"status": "clear", "conclusion": "Fixture checked field roles.", "anchors": anchors[:1],
                        "conditional_gaps": [], "work_refs": [], "missing_scopes": []},
        "core_connections": {"status": "clear", "conclusion": "Fixture checked outline connections.", "anchors": anchors,
                             "work_refs": [], "missing_scopes": []},
    }


def plot_fixture_reply(turn, reply):
    """Build a phase reply from the old shared synthetic assessment fixtures."""
    from copy import deepcopy
    result = deepcopy(reply)
    todo_id = result.pop("recommended_todo_id", None)
    reason = result.pop("recommendation_reason", "Prioritize the current work.")
    result.setdefault("recommendation", {"target_key": f"todo:{todo_id}", "reason": reason} if todo_id is not None else None)
    for todo in result["new_todos"]:
        if isinstance(todo.get("issue_key"), str) and not todo["issue_key"].startswith(("scope_excess.", "optional_omission.")):
            todo.setdefault("work_type", "writing")
            todo.setdefault("prerequisite_issue_keys", [])
    for disposition in result["todo_dispositions"].values():
        if disposition is not None and disposition.get("disposition") == "corrected":
            disposition.setdefault("work_type", "writing")
            disposition.setdefault("prerequisite_issue_keys", [])
    if turn.phase == "review":
        for key in ("question", "focus", "detail", "suggested_preset", "switch", "proposal", "context_updates", "evaluation_request", "work_transition", "continuity_basis",
                    "author_scope", "dependencies"):
            result.pop(key, None)
        evaluation = result["evaluation"]
        if evaluation["coverage"] == "insufficient":
            evaluation.setdefault("scope_assessments", None)
            return result
        scopes = turn.output_schema["$defs"]["reviewScopeAssessments"]["required"]
        assessments = {key: dict(row, related_evidence=[])
                       for key, row in result["assessment"].items() if key in scopes}
        if getattr(turn, "payload", {}).get("structured_format"):
            from story_writing_agents.writing_outline import inspect_outline
            from story_writing_agents.writing_outline._document import substantive_evidence
            structure = inspect_outline(plot_fixture_source(turn, "outline/draft"))
            for key in scopes:
                if key not in assessments:
                    source = structure.scope_text(key) or ""
                    quote = next((candidate for line in source.splitlines()
                                  for candidate in (line.strip(), line.strip().removeprefix("- "))
                                  if candidate and substantive_evidence(source, candidate)), None)
                    satisfied = structure.structural_status(key) == "present" and quote is not None
                    assessments[key] = {"satisfied": satisfied,
                                        "evidence": quote if satisfied else None,
                                        "reason": "Fixture reviewed the target.", "related_evidence": []}
        evaluation.setdefault("scope_assessments", assessments)
        if "quality_review" not in evaluation:
            evaluation["quality_review"] = plot_fixture_quality(turn, assessments)
    else:
        assessment = result.pop("assessment")
        result.pop("evaluation")
        action = getattr(turn, "payload", {}).get("action", {})
        if action.get("kind") == "review_items":
            result.setdefault("scope_assessments", {
                key: dict(assessment[scope], related_evidence=[]) if scope in assessment else None
                for offered in action["assessment_scopes"].values() for key, scope in offered.items()
            })
        else:
            scopes = turn.output_schema["$defs"].get("assessmentScope", {}).get("enum", ())
            result.setdefault("scope_assessments", [dict(row, section=key, related_evidence=[])
                                                    for key, row in assessment.items() if key in scopes])
        result.setdefault("affected_scopes", [])
        result.setdefault("review_recommendation", None)
        result.setdefault("evaluation_request", {"kind": "none", "author_evidence": ""})
        result.setdefault("work_transition", None)
        result.setdefault("author_scope", None)
        result.setdefault("dependencies", [])
        basis = result.get("continuity_basis", [])
        if isinstance(basis, list):
            offered = {"scopes": [], "ideas": [], "references": [], "unavailable": []}
            for item in basis:
                kind, _, key = item.partition(":")
                if kind in ("scope", "decisions"):
                    offered["scopes"].append({"kind": kind, "key": key})
                elif kind == "idea":
                    offered["ideas"].append(key)
                elif kind == "reference":
                    offered["references"].append(item)
                else:
                    raise ValueError(f"Unknown fixture continuity basis: {item}")
            result["continuity_basis"] = offered
        if isinstance(result.get("question"), str):
            result["question"] = {"kind": "decision", "text": result["question"]}
    return result


def plot_fixture_result(turn, reply):
    """Deliver the deterministic source ranges as the stub provider; no native claims."""
    from story_writing_agents.writing_outline._references import OutlineDeliveredRange, OutlineProviderResult
    delivered = tuple(OutlineDeliveredRange(item.path, item.sha256, item.start_line, item.last_line,
                                           "fixture-provider-read") for item in turn.references
                      if item.start_line <= item.last_line)
    return OutlineProviderResult(plot_fixture_reply(turn, reply), delivered)
