"""AI rule check with a local model (a fake stands in for Ollama): suggestions are validated by code before the user
sees them, applied only when accepted, and an AI finding accepted 3 times becomes a definitive check (synthetic data)."""


import pytest
from test_categorization import category
from test_ledger_categories import audit
from test_register import seed
from test_rule_merchant_editing import add_rule
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)

import accounting.ai_check as ai


@pytest.fixture
def model(monkeypatch):
    """A fake local model: answers come from ``answers`` (by prompt kind); prompts are recorded."""
    state = {"answers": {"new_rules": {"new_rules": []}, "same_business": {"same_business": []}}, "prompts": [], "models": ["llama3.1:latest"]}

    def ask(name, prompt):
        state["prompts"].append(prompt)
        kind = "new_rules" if '"new_rules"' in prompt else "same_business"
        return state["answers"][kind]

    def models():
        if state["models"] is None:
            raise ai.AiError(ai.UNAVAILABLE, 503)
        return state["models"]

    monkeypatch.setattr(ai, "ask_model", ask)
    monkeypatch.setattr(ai, "list_models", models)
    monkeypatch.setattr(ai, "_spawn", lambda work: work())  # run the check inline
    return state


def run(client, scope=PERSONAL, model_name="llama3.1:latest"):
    response = client.post(f"/scopes/{scope}/ai-check/run", json={"model": model_name})
    assert response.status_code == 202, response.text
    return client.get(f"/scopes/{scope}/ai-check").json()


def apply(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/ai-check/apply", json={"suggestion_ids": ids})


def reject(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/ai-check/reject", json={"suggestion_ids": ids})


def rules(client, scope=PERSONAL):
    return {r["match_text"]: r["category_name"] for r in client.get(f"/scopes/{scope}/vendor-rules").json() if r["is_active"]}


def setup(client, db_path):
    shopping, groceries = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping", "Groceries"))
    add_rule(client, PERSONAL, "Synthetic Amazon", shopping)
    seed(db_path, PERSONAL, [("2026-03-01", "SYNTHETIC AMZN MKTP #77", 1000, None), ("2026-03-02", "SYNTHETIC OLIVE BRANCH", 500, None),
                             ("2026-03-03", "SYNTHETIC OLIVE BRANCH", 700, None)])
    return shopping, groceries


def test_the_model_is_only_ever_reached_on_this_computer():
    assert ai.OLLAMA_URL.startswith("http://127.0.0.1:")


def test_a_question_is_posted_to_the_local_model_as_json(monkeypatch):
    """The real request (the other tests replace ask_model): a POST with the prompt in a JSON body, no sampling."""
    import io
    import json
    sent = {}

    def urlopen(request, timeout):
        sent.update(url=request.full_url, method=request.get_method(), body=json.loads(request.data), timeout=timeout,
                    content_type=request.get_header("Content-type"))
        return io.BytesIO(json.dumps({"response": '{"new_rules": []}'}).encode())

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    assert ai.ask_model("llama3.1:latest", "Which category?") == {"new_rules": []}
    assert sent["url"] == "http://127.0.0.1:11434/api/generate" and sent["method"] == "POST" and sent["content_type"] == "application/json"
    assert sent["body"]["prompt"] == "Which category?" and sent["body"]["model"] == "llama3.1:latest"
    assert sent["body"]["format"] == "json" and sent["body"]["options"]["temperature"] == 0


def test_models_are_listed_with_a_get(monkeypatch):
    import io
    import json
    seen = {}

    def urlopen(request, timeout):
        seen.update(method=request.get_method(), data=request.data)
        return io.BytesIO(json.dumps({"models": [{"name": "llama3.1:latest"}]}).encode())

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    assert ai.list_models() == ["llama3.1:latest"] and seen == {"method": "GET", "data": None}


def test_models_are_listed_with_a_sensible_default(api, model):
    client, _, _ = api
    model["models"] = ["llama3.2:3b", "llama3.1:latest", "codellama:7b"]
    assert client.get("/ai/models").json() == {"available": True, "models": ["llama3.2:3b", "llama3.1:latest", "codellama:7b"],
                                               "default": "llama3.1:latest"}
    model["models"] = None
    assert client.get("/ai/models").json() == {"available": False, "models": [], "default": None}


def test_suggestions_are_checked_before_they_are_shown(api, model):
    client, db_path, _ = api
    setup(client, db_path)
    model["answers"]["new_rules"] = {"new_rules": [
        {"merchant": "synthetic amzn mktp", "category": "shopping", "like": "synthetic amazon"},  # good (category case ignored)
        {"merchant": "synthetic olive branch", "category": "Groceries", "like": ""},             # good
        {"merchant": "synthetic olive branch", "category": "Groceries", "like": ""},             # a repeat
        {"merchant": "synthetic invented", "category": "Groceries"},                             # not an uncategorized merchant
        {"merchant": "synthetic amazon", "category": "Shopping"},                                # already has a rule
        {"merchant": "synthetic amzn mktp", "category": "Travel"},                               # not a category
        "not an object",
    ]}
    body = run(client)
    assert body["run"]["status"] == "done" and body["run"]["done_steps"] == body["run"]["total_steps"]
    found = {(s["kind"], tuple(s["after"])) for s in body["suggestions"]}
    assert found == {("ai_new_rule", ("synthetic amzn mktp → Shopping",)), ("ai_new_rule", ("synthetic olive branch → Groceries",))}
    amzn = next(s for s in body["suggestions"] if "amzn" in s["after"][0])
    assert "synthetic amazon" in amzn["detail"] and amzn["before"] == ["synthetic amzn mktp: no rule (1 uncategorized)"]
    prompt = "\n".join(model["prompts"])
    assert "synthetic amzn mktp" in prompt and "Shopping" in prompt and "1000" not in prompt  # names only, never amounts


def test_accepting_creates_the_rule_and_rejecting_keeps_it_from_coming_back(api, model):
    client, db_path, _ = api
    setup(client, db_path)
    model["answers"]["new_rules"] = {"new_rules": [{"merchant": "synthetic amzn mktp", "category": "Shopping", "like": "synthetic amazon"},
                                                   {"merchant": "synthetic olive branch", "category": "Groceries"}]}
    body = run(client)
    amzn, olive = sorted(body["suggestions"], key=lambda s: s["after"][0])
    assert apply(client, [amzn["id"]]).json() == {"applied": 1}
    assert reject(client, [olive["id"]]).json() == {"rejected": 1}
    assert rules(client)["synthetic amzn mktp"] == "Shopping" and "synthetic olive branch" not in rules(client)
    again = run(client)
    assert again["suggestions"] == []  # amzn now has a rule; olive → Groceries was rejected
    assert apply(client, [amzn["id"]]).status_code == 409
    assert audit(db_path, "ai_suggestions_applied") and audit(db_path, "ai_suggestions_rejected")


def test_rules_naming_one_business_with_different_categories_are_aligned(api, model):
    client, _, _ = api
    shopping, groceries = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping", "Groceries"))
    add_rule(client, PERSONAL, "Synthetic Restore", shopping)
    add_rule(client, PERSONAL, "Synthetic Habitat Restore", groceries)
    model["answers"]["same_business"] = {"same_business": [
        {"rules": ["synthetic restore", "synthetic habitat restore"], "category": "Shopping"},
        {"rules": ["synthetic restore", "household"], "category": "Shopping"},  # not a rule
    ]}
    [suggestion] = run(client)["suggestions"]
    assert suggestion["kind"] == "ai_align"
    assert suggestion["before"] == ["synthetic habitat restore → Groceries", "synthetic restore → Shopping"]
    assert suggestion["after"] == ["synthetic habitat restore → Shopping", "synthetic restore → Shopping"]
    apply(client, [suggestion["id"]])
    assert rules(client) == {"synthetic restore": "Shopping", "synthetic habitat restore": "Shopping"}


def test_an_ai_finding_accepted_three_times_becomes_a_definitive_check(api, model):
    client, db_path, _ = api
    [shopping] = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping",))
    add_rule(client, PERSONAL, "Synthetic Amazon Prime", shopping)
    add_rule(client, PERSONAL, "Synthetic Amazon Music", shopping)
    add_rule(client, PERSONAL, "Synthetic Amazon Fresh", shopping)
    for n, (merchant, like) in enumerate((("synthetic amzn prime", "synthetic amazon prime"), ("synthetic amzn music", "synthetic amazon music"),
                                          ("synthetic amzn fresh", "synthetic amazon fresh"))):
        seed(db_path, PERSONAL, [(f"2026-04-0{n + 1}", merchant.upper(), 100 + n, None)])
        model["answers"]["new_rules"] = {"new_rules": [{"merchant": merchant, "category": "Shopping", "like": like}]}
        [suggestion] = run(client)["suggestions"]
        apply(client, [suggestion["id"]])
    learned = client.get(f"/scopes/{PERSONAL}/ai-check").json()["learned"]
    assert learned == [{"kind": "alias", "pattern": "amzn ≈ amazon", "accepted": 3, "promoted": True}]
    # A new spelling is now found by the definitive rule check, without the AI.
    add_rule(client, PERSONAL, "Synthetic Amazon Books", shopping)
    seed(db_path, PERSONAL, [("2026-04-09", "SYNTHETIC AMZN BOOKS #4", 900, None)])
    seed(db_path, PERSONAL, [("2026-04-10", "SYNTHETIC AMZN KINDLE", 900, None)])  # no amazon kindle rule: nothing to borrow
    findings = client.get(f"/scopes/{PERSONAL}/rules/check").json()["findings"]
    learned_findings = [f for f in findings if f["kind"] == "learned"]
    assert [f["after"] for f in learned_findings] == [["synthetic amzn books → Shopping"]]
    assert "amzn ≈ amazon" in learned_findings[0]["detail"]
    client.post(f"/scopes/{PERSONAL}/rules/tidy", json={"finding_ids": [learned_findings[0]["id"]]})
    assert rules(client)["synthetic amzn books"] == "Shopping"


def test_two_accepts_are_not_enough(api, model):
    client, db_path, _ = api
    [shopping] = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping",))
    for n, word in enumerate(("prime", "music")):
        add_rule(client, PERSONAL, f"Synthetic Amazon {word}", shopping)
        seed(db_path, PERSONAL, [(f"2026-04-0{n + 1}", f"SYNTHETIC AMZN {word.upper()}", 100 + n, None)])
        model["answers"]["new_rules"] = {"new_rules": [{"merchant": f"synthetic amzn {word}", "category": "Shopping", "like": f"synthetic amazon {word}"}]}
        apply(client, [run(client)["suggestions"][0]["id"]])
    assert client.get(f"/scopes/{PERSONAL}/ai-check").json()["learned"] == [
        {"kind": "alias", "pattern": "amzn ≈ amazon", "accepted": 2, "promoted": False}]


def test_a_run_without_ollama_fails_with_a_clear_message(api, model):
    client, db_path, _ = api
    setup(client, db_path)

    def unavailable(name, prompt):
        raise ai.AiError(ai.UNAVAILABLE, 503)

    model_ask = ai.ask_model
    ai.ask_model = unavailable
    try:
        body = run(client)
    finally:
        ai.ask_model = model_ask
    assert body["run"]["status"] == "failed" and "Ollama" in body["run"]["error"]


def test_suggestions_and_runs_belong_to_their_scope(api, model):
    client, db_path, _ = api
    setup(client, db_path)
    model["answers"]["new_rules"] = {"new_rules": [{"merchant": "synthetic olive branch", "category": "Groceries"}]}
    [suggestion] = run(client)["suggestions"]
    assert client.get(f"/scopes/{BUSINESS}/ai-check").json()["suggestions"] == []
    assert apply(client, [suggestion["id"]], scope=BUSINESS).status_code == 409
    assert client.get("/scopes/nope/ai-check").status_code == 404
    assert client.post(f"/scopes/{PERSONAL}/ai-check/run", json={"model": "not-installed"}).status_code == 422


def test_prompts_stay_small_and_runs_work_through_merchants_in_turns(api, model):
    """A laptop CPU reads long prompts slowly: each request carries few rules, and a run asks about few merchants."""
    from accounting.db import connect

    client, db_path, _ = api
    [shopping] = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping",))
    connection = connect(db_path)
    connection.executemany("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)",
                           [(f"r{n}", PERSONAL, f"synthetic rulename{n}", shopping) for n in range(200)])
    connection.commit()
    connection.close()
    seed(db_path, PERSONAL, [("2026-03-01", f"OTHERSHOP{n:03d} PLACE", 100, None) for n in range(90)])
    run(client)
    first = "\n".join(model["prompts"])
    assert all(p.count(" -> Shopping") <= ai.RULES_IN_PROMPT for p in model["prompts"])
    asked_first = {n for n in range(90) if f"othershop{n:03d}" in first}
    assert len(asked_first) == ai.MAX_MERCHANTS
    model["prompts"].clear()
    run(client)
    asked_second = {n for n in range(90) if f"othershop{n:03d}" in "\n".join(model["prompts"])}
    assert asked_second == set(range(90)) - asked_first  # the rest, not the same ones again


def test_only_rules_that_could_name_one_business_are_compared(api, model):
    client, _, _ = api
    shopping, groceries = (category(client, PERSONAL, name).json()["id"] for name in ("Shopping", "Groceries"))
    add_rule(client, PERSONAL, "Synthetic Restore", shopping)
    add_rule(client, PERSONAL, "Habitat Restore", groceries)  # shares "restore", other category: compared
    add_rule(client, PERSONAL, "Olive Branch", groceries)     # shares nothing: not sent
    add_rule(client, PERSONAL, "Restore Outlet", shopping)    # shares "restore"
    run(client)
    [prompt] = [p for p in model["prompts"] if '"same_business"' in p]
    assert "habitat restore" in prompt and "synthetic restore" in prompt and "olive branch" not in prompt


def test_a_run_cut_off_by_closing_the_app_is_marked_stopped_at_start(api, model):
    from accounting.db import connect

    client, db_path, _ = api
    connection = connect(db_path)
    connection.execute("INSERT INTO ai_runs(id, scope_id, model, status) VALUES ('cut', ?, 'llama3.1:latest', 'running')", (PERSONAL,))
    connection.commit()
    assert ai.stop_interrupted_runs(connection) == 1
    connection.close()
    body = client.get(f"/scopes/{PERSONAL}/ai-check").json()
    assert body["run"]["status"] == "failed" and "closed" in body["run"]["error"]
    run(client)  # a new run can start


def branches(client, db_path, extra=()):
    groceries = category(client, PERSONAL, "Groceries").json()["id"]
    category(client, PERSONAL, "Transportation")
    seed(db_path, PERSONAL, [("2026-03-01", "MEGAMART THORNHILL ON", 1000, None), ("2026-03-02", "MEGAMART THORNHILL ON (Apple Pay)", 500, None),
                             ("2026-03-03", "MEGAMART KINGSTON ON", 700, None), *extra])
    return groceries


def answer(model, *pairs):
    model["answers"]["new_rules"] = {"new_rules": [{"merchant": m, "category": c, "like": ""} for m, c in pairs]}


def test_answers_for_branches_of_one_business_become_one_rule(api, model):
    client, db_path, _ = api
    branches(client, db_path, [("2026-03-04", "MEGAMART BARRIE ON", 300, None)])
    answer(model, ("megamart thornhill", "Groceries"), ("megamart kingston", "Groceries"))
    body = run(client)
    assert len(body["suggestions"]) == 1
    merged = body["suggestions"][0]
    assert merged["after"] == ["megamart → Groceries"]
    assert "4 uncategorized transactions" in merged["detail"]
    # Today: each merchant it covers, plainly; the one the AI did not look at is marked.
    assert merged["before"] == ["megamart thornhill: no rule (2 uncategorized)", "megamart kingston: no rule (1 uncategorized)",
                                "megamart barrie: no rule (1 uncategorized, the AI was unsure)"]
    assert apply(client, [merged["id"]]).json() == {"applied": 1}
    assert rules(client) == {"megamart": "Groceries"}


def test_a_merged_rule_names_branches_the_ai_has_not_looked_at_yet(api, model, monkeypatch):
    client, db_path, _ = api
    branches(client, db_path, [("2026-03-04", "MEGAMART BARRIE ON", 300, None)])
    monkeypatch.setattr(ai, "MAX_MERCHANTS", 2)
    answer(model, ("megamart thornhill", "Groceries"), ("megamart kingston", "Groceries"))
    assert run(client)["suggestions"][0]["before"][-1] == "megamart barrie: no rule (1 uncategorized, not checked by the AI yet)"


def test_branches_are_not_merged_when_categories_disagree(api, model):
    client, db_path, _ = api
    branches(client, db_path)
    answer(model, ("megamart thornhill", "Groceries"), ("megamart kingston", "Transportation"))
    assert sorted(s["after"][0] for s in run(client)["suggestions"]) == ["megamart kingston → Transportation", "megamart thornhill → Groceries"]


def test_branches_are_not_merged_over_a_rule_with_another_category(api, model):
    client, db_path, _ = api
    branches(client, db_path)
    add_rule(client, PERSONAL, "Megamart Pharmacy", category(client, PERSONAL, "Health").json()["id"])
    answer(model, ("megamart thornhill", "Groceries"), ("megamart kingston", "Groceries"))
    assert len(run(client)["suggestions"]) == 2


def test_a_rejected_merge_comes_back_as_separate_rules(api, model):
    client, db_path, _ = api
    branches(client, db_path)
    answer(model, ("megamart thornhill", "Groceries"), ("megamart kingston", "Groceries"))
    merged = run(client)["suggestions"]
    assert reject(client, [merged[0]["id"]]).json() == {"rejected": 1}
    assert sorted(s["after"][0] for s in run(client)["suggestions"]) == ["megamart kingston → Groceries", "megamart thornhill → Groceries"]


def test_merchants_left_undecided_are_asked_again_on_the_next_run(api, model, monkeypatch):
    client, db_path, _ = api
    branches(client, db_path, [("2026-03-04", "OTHERCO NORTH", 300, None)])
    monkeypatch.setattr(ai, "MAX_MERCHANTS", 1)
    answer(model, ("megamart thornhill", "Groceries"))
    assert [s["after"] for s in run(client)["suggestions"]] == [["megamart thornhill → Groceries"]]
    model["prompts"].clear()
    run(client)  # the thornhill card was neither applied nor rejected: thornhill is asked again, not skipped
    assert "megamart thornhill" in model["prompts"][0]


def test_rules_that_share_no_name_are_never_one_business(api, model):
    client, db_path, _ = api
    home, groceries = (category(client, PERSONAL, name).json()["id"] for name in ("Home", "Groceries"))
    add_rule(client, PERSONAL, "Megamart Thornhill", home)
    add_rule(client, PERSONAL, "Megamart Kingston", groceries)
    add_rule(client, PERSONAL, "Otherco Kingston", home)
    model["answers"]["same_business"] = {"same_business": [
        {"rules": ["megamart thornhill", "megamart kingston"], "category": "Home"},  # one name: kept
        {"rules": ["megamart thornhill", "otherco kingston"], "category": "Home"},   # nothing in common: dropped
    ]}
    model["answers"]["same_business"]["same_business"].append({"rules": ["otherco kingston", "megamart kingston"], "category": "Home"})  # a town only: dropped
    body = run(client)
    assert [s["before"] for s in body["suggestions"]] == [["megamart kingston → Groceries", "megamart thornhill → Home"]]


def test_a_shared_town_at_the_start_is_not_one_business(api, model):
    """"toronto hydro" and "toronto pizza" share only the town; "toronto hydro electric" is the same business."""
    client, db_path, _ = api
    utilities, dining = (category(client, PERSONAL, name).json()["id"] for name in ("Utilities", "Dining"))
    add_rule(client, PERSONAL, "Toronto Hydro", utilities)
    add_rule(client, PERSONAL, "Toronto Pizza", dining)
    add_rule(client, PERSONAL, "Toronto Hydro Electric", dining)
    model["answers"]["same_business"] = {"same_business": [
        {"rules": ["toronto hydro", "toronto pizza"], "category": "Utilities"},           # a town only: dropped
        {"rules": ["toronto hydro", "toronto hydro electric"], "category": "Utilities"},  # one name contains the other: kept
    ]}
    body = run(client)
    assert [s["after"] for s in body["suggestions"]] == [["toronto hydro → Utilities", "toronto hydro electric → Utilities"]]


def test_bank_wording_is_never_sent_to_the_model_as_a_merchant(api, model):
    client, db_path, _ = api
    category(client, PERSONAL, "Home")
    seed(db_path, PERSONAL, [("2026-03-01", "VISA DEBIT REFUND OTHERCO", None, 500), ("2026-03-02", "VISA DEBIT REVERSAL MEGAMART", None, 900)])
    run(client)
    prompt = chr(10).join(model["prompts"])
    assert "otherco" in prompt and "megamart" in prompt and "visa debit" not in prompt
