"""Root-led review of textual business rules and cases, grouped by question."""
from __future__ import annotations

from .model import TEXT, array, choice, obj, read_batch


MAP = (
    "你是业务材料建模的主 Agent。根据本次提供的原文，按需建立精简的业务关系图。"
    "terms 提取材料实际使用的概念、别名和定义。facts 记录当前案例或记录中的具体事实。"
    "rules 记录原文明示的规则、适用对象、条件、例外、生效范围、版本日期和替代关系。"
    "relations 记录材料明确表达的对象关系、前置条件、后果和依赖。"
    "不套用固定行业词典，不把不同版本合并，不猜测缺失规则或隐含优先级。"
    "每项都必须带原文行号和连续逐字短引。材料没有支持的项就省略。")
DISCOVER = (
    MAP + "同时从材料提炼 1 到 12 个影响实际判断、能由原文核对的问题。"
    "合并重复问题，避免加入材料无法回答的问题。")
ASSIGN = (
    "按问题关系决定临时读者的数量和关注点。focus 写具体任务，questions 填问题编号，"
    "sources 填所需材料行号，带齐定义、修订与上下文。可让多个读者独立复核同一问题。"
    "reply_to 留空字符串代表独立阅读，追问时填写要补证的旧任务编号及对应问题。")
PLAN = (
    "你是主 Agent。根据问题、原文和本次材料关系图，分派 2 至 4 项临时阅读任务。"
    "每个问题都要有读者，复杂问题优先分派不同角度的独立复核。"
    "把跨文件的定义、规则、例外、修订和案例事实放在同一问题脉络中核对。"
    "不要预设业务领域或固定岗位。") + ASSIGN
READ = (
    "按分工阅读业务材料和主 Agent 提供的材料关系图。逐个回答给定问题，"
    "回到分配的原文复核图中的定义与关系，区分已生效规则、事实、例外与推测。"
    "status 用 answered、unknown 或 conflict。answer 写简明结论，conditions 和 exceptions "
    "列与判断有关的条件及例外，缺失信息或分歧写进 gaps。没有相应内容时数组为空。"
    "evidence 逐条填 ref 和同一行中连续、逐字的短引 quote，保留关键限定。"
    "证据不足时标 unknown。追问时重新检查原文，不把旧回执当作依据。")
DECIDE = (
    "你是主 Agent。对照原文和各读者的意见，按原问题逐项裁决。used 填实际采用的任务编号，"
    "结论和理由须由所选回执中的原文支持。可组合多个读者的证据，不按票数决定。"
    "answer 同时交代结论、适用范围及关键例外。reason 解释采信或保留分歧的依据。"
    "不同措辞不等于矛盾，注意版本、生效条件和具体事实。材料没有明确优先级时不要自定。"
    "status 填 answered、unknown 或 conflict，gaps 列出仍缺的事实或未决冲突。")
STATUS = choice(["answered", "unknown", "conflict"])


def _map_schema(records, include_questions=False):
    evidence = array(obj(ref=choice(records), quote=TEXT), 1, len(records))
    fields = {
        "terms": array(obj(term=TEXT, meaning=TEXT, aliases=array(TEXT), evidence=evidence), 0, 60),
        "facts": array(obj(subject=TEXT, predicate=TEXT, value=TEXT, context=array(TEXT),
                           evidence=evidence), 0, 80),
        "rules": array(obj(statement=TEXT, applies_to=array(TEXT), conditions=array(TEXT),
                           exceptions=array(TEXT), effective_scope=array(TEXT),
                           version_or_date=array(TEXT), supersedes=array(TEXT),
                           evidence=evidence), 0, 80),
        "relations": array(obj(subject=TEXT, relation=TEXT, target=TEXT, conditions=array(TEXT),
                               evidence=evidence), 0, 80),
    }
    if include_questions:
        fields["questions"] = array(TEXT, 1, 12)
    return obj(**fields)


def _verified_map(candidate, records):
    result, rejected = {}, 0
    for category in ("terms", "facts", "rules", "relations"):
        result[category] = []
        for item in candidate[category]:
            if all(proof["ref"] in records
                   and proof["quote"] in records[proof["ref"]]["text"]
                   for proof in item["evidence"]):
                result[category].append(item)
            else:
                rejected += 1
    return result, rejected


def _scoped_map(business_map, visible):
    return {
        category: [item for item in items
                   if all(proof["ref"] in visible for proof in item["evidence"])]
        for category, items in business_map.items()
    }


def _task_list(questions, records, history):
    task = obj(focus=TEXT, questions=array(choice(questions), 1, len(questions)),
               sources=array(choice(records), 1, len(records)), reply_to=choice(["", *history]))
    return array(task, 0 if history else 2, 4)


def _read(task, questions, records, business_map, history, ask):
    assigned = {q: questions[q] for q in task["questions"]}
    visible = set(task["sources"])
    request = {"focus": task["focus"], "questions": assigned}
    receipt = {"task": task, "rows": {}, "errors": {}, "call": None}
    if task["reply_to"]:
        previous = history[task["reply_to"]]
        if not assigned.keys() <= set(previous["task"]["questions"]):
            receipt["errors"] = {q: "追问超出原任务的问题范围" for q in assigned}
            return receipt
        # Include the quoted passages with a previous opinion so it can be checked.
        earlier = {q: previous["rows"][q] for q in assigned if q in previous["rows"]}
        visible.update(e["ref"] for row in earlier.values() for e in row["evidence"])
        request["previous_receipt"] = earlier
        request["previous_errors"] = {q: msg for q, msg in previous["errors"].items() if q in assigned}
    sources = {r: row for r, row in records.items() if r in visible}
    receipt["visible"] = list(sources)
    request["sources"] = sources
    request["business_map"] = _scoped_map(business_map, set(sources))
    opinion = obj(status=STATUS, answer=TEXT, conditions=array(TEXT), exceptions=array(TEXT),
                  gaps=array(TEXT), evidence=array(obj(ref=TEXT, quote=TEXT)))
    output, receipt["call"] = ask(READ, request, obj(**{q: opinion for q in assigned}))
    if output is None:
        receipt["errors"] = {q: receipt["call"]["error"] for q in assigned}
        return receipt
    for q, row in output.items():
        proofs = row["evidence"]
        if any(e["ref"] not in sources or e["quote"] not in sources[e["ref"]]["text"]
               for e in proofs):
            receipt["errors"][q] = "引文与分配的原文不一致"
        elif not proofs and row["status"] != "unknown":
            receipt["errors"][q] = "判断没有原文出处"
        elif row["status"] != "answered" and not row["gaps"]:
            receipt["errors"][q] = "未说明缺失信息或冲突原因"
        else:
            receipt["rows"][q] = row
    return receipt


def _decision_schema(candidates, records, history, more):
    decisions = {}
    for q, options in candidates.items():
        # Even an uncovered question needs an explicit unresolved outcome.
        used = array(choice(options), 0, len(options)) if options else array(TEXT, 0, 0)
        decisions[q] = obj(status=STATUS, answer=TEXT, reason=TEXT, used=used,
                           conditions=array(TEXT), exceptions=array(TEXT), gaps=array(TEXT))
    fields = {"decisions": obj(**decisions)}
    if more:
        fields["tasks"] = _task_list(candidates, records, history)
    return obj(**fields)


def _ground(row, options, waiting):
    used = list(dict.fromkeys(row["used"]))
    evidence = [dict(proof, worker=w) for w in used for proof in options[w]["evidence"]]
    conditions = list(dict.fromkeys(
        value for worker in used for value in options[worker]["conditions"]))
    exceptions = list(dict.fromkeys(
        value for worker in used for value in options[worker]["exceptions"]))
    gaps = list(row["gaps"])
    if waiting:
        gaps.append("已补派复核，等待回执")
    if row["status"] == "answered" and not evidence:
        gaps.append("未采信带原文出处的回执")
    if row["status"] != "answered" and not gaps:
        gaps.append(row["reason"])
    result = {**row, "used": used, "evidence": evidence, "conditions": conditions,
              "exceptions": exceptions, "gaps": gaps}
    if gaps and row["status"] == "answered":
        result.update(status="unknown", answer="待核")
    return result


def _valid_plan(tasks, questions):
    """Require every issue to receive an initial reader before dispatch."""
    covered = {q for task in tasks for q in task["questions"]}
    return covered == set(questions)


def review(records, questions, ask, max_rounds, save):
    """Coordinate temporary readers over arbitrary supplied business text."""
    questions = list(dict.fromkeys(q.strip() for q in questions if q.strip()))
    auto_questions = not questions
    state = {
        "mode": "general",
        "status": "incomplete",
        "records": records,
        "question_source": "inferred" if auto_questions else "user",
        "questions": {},
        "decisions": {},
        "pending": [],
        "rounds": [],
        "history": {},
    }

    extract_role = (DISCOVER if not questions else
                    MAP + "优先梳理与用户给定问题直接相关的术语、规则和跨材料关系。")
    extracted, log = ask(
        extract_role,
        {"sources": records, **({} if not questions else {"questions": questions})},
        _map_schema(records, include_questions=not questions))
    state["model_build"] = {"result": extracted, "call": log}
    if not extracted:
        if auto_questions:
            state["error"] = log["error"]
            return state
        business_map, rejected = {"terms": [], "facts": [], "rules": [], "relations": []}, 0
        state["model_build_fallback"] = "关系图生成失败，按原文继续组织复核"
    else:
        business_map, rejected = _verified_map(extracted, records)
    state["business_map"] = business_map
    state["business_map_rejected_items"] = rejected

    if auto_questions:
        questions = extracted["questions"]
    questions = list(dict.fromkeys(q.strip() for q in questions if q.strip()))

    if not questions:
        state["error"] = "没有可复核的问题。"
        return state
    issues = {f"Q{i}": question for i, question in enumerate(questions, start=1)}
    state["questions"] = issues
    state["pending"] = list(issues)

    plan, log = ask(PLAN, {"sources": records, "business_map": business_map,
                           "questions": issues},
                    obj(tasks=_task_list(issues, records, {})))
    state["planning"] = {"plan": plan, "call": log}
    if not plan:
        state["error"] = log["error"]
        return state
    tasks = plan["tasks"]
    if not _valid_plan(tasks, issues):
        state["error"] = "初始分工没有覆盖全部问题。"
        return state

    history = state["history"]
    save(state)
    for number in range(1, max_rounds + 1):
        batch = read_batch(tasks, history,
                           lambda task: _read(task, issues, records, business_map, history, ask))
        history.update(batch)
        candidates = {
            q: {worker: receipt["rows"][q] for worker, receipt in history.items()
                if q in receipt["rows"] and receipt["rows"][q]["status"] != "unknown"}
            for q in issues
        }
        step = {
            "round": number,
            "jobs": list(batch),
            "without_candidate": [q for q, rows in candidates.items() if not rows],
            "candidate_ids": {q: list(rows) for q, rows in candidates.items()},
        }
        state["rounds"].append(step)
        save(state)

        more = number < max_rounds
        role = DECIDE
        if more:
            role += ("对尚无可用回执、回执失败、证据不足或意见有分歧的问题，可补派复核。"
                     "追问需说明要补的原文依据，也可另派独立阅读。资料足够时 tasks 为空数组。" + ASSIGN)
        request = {
            "sources": records,
            "business_map": business_map,
            "questions": issues,
            "receipts": {worker: {k: v for k, v in receipt.items() if k != "call"}
                         for worker, receipt in history.items()},
            "review": step,
            "previous_decisions": state["decisions"],
        }
        decision, log = ask(role, request,
                            _decision_schema(candidates, records, history, more))
        step["call"] = log
        if not decision:
            state["error"] = log["error"]
            return state

        tasks = decision.get("tasks", [])
        step["follow_up"] = tasks
        waiting = {q for task in tasks for q in task["questions"]}
        final = {
            q: _ground(row, candidates[q], q in waiting)
            for q, row in decision["decisions"].items()
        }
        step["decisions"] = state["decisions"] = final
        state["pending"] = [q for q, row in final.items() if row["status"] != "answered"]
        if not tasks:
            state["status"] = "pending" if state["pending"] else "completed"
            break
        save(state)

    return state
