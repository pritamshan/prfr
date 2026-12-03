#!/usr/bin/env python3
"""
End-to-end evaluation runner for the prfr Operations Assistant.
Usage: python -m app.tests.run_eval
Needs: the app on localhost:8000 and Keycloak on localhost:8080.
"""
import json
import sys
import httpx

IDP_TOKEN_ENDPOINT = (
    "http://localhost:8080/realms/prfr/protocol/openid-connect/token"
)
CONVERSE_ENDPOINT = "http://localhost:8000/chat"
OIDC_CLIENT_ID = "prfr-assistant"
OIDC_CLIENT_SECRET = "prfr-secret"
SHARED_DEMO_PASSWORD = "password"


def fetch_access_token(username: str) -> str:
    """Log a demo user in through Keycloak's password grant.

    Args:
        username: Keycloak username of the demo account. Every eval account
            shares the fixed `SHARED_DEMO_PASSWORD`.

    Returns:
        The access token.
    """
    raw_reply = httpx.post(
        IDP_TOKEN_ENDPOINT,
        data={
            "grant_type": "password",
            "client_id": OIDC_CLIENT_ID,
            "client_secret": OIDC_CLIENT_SECRET,
            "username": username,
            "password": SHARED_DEMO_PASSWORD,
        },
        timeout=15,
    )
    raw_reply.raise_for_status()
    return raw_reply.json()["access_token"]


def play_case(case: dict, token: str) -> dict:
    """Send one case's question to `/chat` and return the JSON reply.

    Args:
        case: Eval case (needs `id` and `question`).
        token: Bearer token of the case's user.

    Returns:
        The `/chat` response body.
    """
    raw_reply = httpx.post(
        CONVERSE_ENDPOINT,
        json={"message": case["question"], "session_id": f"eval-{case['id']}"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
    )
    raw_reply.raise_for_status()
    return raw_reply.json()


def grade_case(case: dict, result: dict) -> dict:
    """Score a `/chat` result against the case's expected and forbidden tools
    and its optional answer-shape checks.

    Args:
        case: Eval case with `expected_tools`, `forbidden_tools` and an
            optional `checks` dict (`executive_summary`, `risk_framing`,
            `recommendation`).
        result: The `/chat` response body.

    Returns:
        Pass/fail plus every signal that was checked.
    """
    operations_used = set(result.get("tools_used", []))
    wanted = set(case.get("expected_tools", []))
    banned = set(case.get("forbidden_tools", []))
    verdict = (result.get("answer") or "").lower()

    absent_operations = wanted - operations_used
    banned_called = banned & operations_used
    asks_exec = case.get("checks", {}).get("executive_summary")
    asks_hazard = case.get("checks", {}).get("risk_framing")
    asks_reco = case.get("checks", {}).get("recommendation")

    shows_exec = "executive summary" in verdict
    shows_hazard = "overall risk" in verdict or "risk level" in verdict
    shows_reco = "recommended next action" in verdict or "recommended action" in verdict

    succeeded = (
        not absent_operations
        and not banned_called
        and (asks_exec is None or asks_exec == shows_exec)
        and (asks_hazard is None or asks_hazard == shows_hazard)
        and (asks_reco is None or asks_reco == shows_reco)
    )
    return {
        "id": case["id"],
        "passed": succeeded,
        "tools_used": list(operations_used),
        "missing_expected_tools": list(absent_operations),
        "forbidden_tools_called": list(banned_called),
        "has_executive_summary": shows_exec,
        "has_risk_framing": shows_hazard,
        "has_recommendation": shows_reco,
        "risk_level": result.get("risk_level"),
        "latency_ms": result.get("latency_ms"),
    }


def entrypoint():
    """Run every case in evaluation_cases.json against the live stack, print
    a summary, and exit with 1 if any case failed."""
    with open("app/tests/evaluation_cases.json") as fh:
        scenarios = json.load(fh)

    word_parts: dict[str, str] = {}
    outcomes = []
    succeeded = 0

    for scenario in scenarios:
        login_name = scenario["user"]
        if login_name not in word_parts:
            word_parts[login_name] = fetch_access_token(login_name)

        print(f"Running {scenario['id']} ({scenario['user_role']}): {scenario['question'][:60]}...")
        try:
            outcome = play_case(scenario, word_parts[login_name])
            grading_outcome = grade_case(scenario, outcome)
        except Exception as err:
            grading_outcome = {"id": scenario["id"], "passed": False, "error": str(err)}

        outcomes.append(grading_outcome)
        state = "PASS" if grading_outcome["passed"] else "FAIL"
        print(f"  {state} | tools={grading_outcome.get('tools_used')} | latency={grading_outcome.get('latency_ms')}ms")
        if grading_outcome["passed"]:
            succeeded += 1

    print(f"\n{succeeded}/{len(scenarios)} cases passed.")
    print(json.dumps(outcomes, indent=2))
    sys.exit(0 if succeeded == len(scenarios) else 1)


if __name__ == "__main__":
    entrypoint()
