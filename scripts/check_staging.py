"""Check the staging patient API using two synthetic questions from the evaluation suite."""

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8001"
SUITE = Path(__file__).resolve().parents[1] / "medical_rag/eval_data.json"


def request(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=150) as response:
        return json.load(response)


def check():
    if request("/ready").get("index_exists") is not True:
        raise RuntimeError("staging index unavailable")
    try:
        request("/health")
    except HTTPError as exc:
        if exc.code != 401:
            raise
    else:
        raise RuntimeError("anonymous access to admin health endpoint")

    cases = {q["id"]: q for q in json.loads(SUITE.read_text())["questions"]}
    for key in ("q1", "q2"):
        case = cases[key]
        result = request("/ask", {"question": case["question"], "answer_mode": "patient"})
        answer = result["answer"].lower()
        if not result["generation_model"] or "generation backend was unavailable" in answer:
            raise RuntimeError(f"{key}: generation unavailable")
        if not any(term in answer for term in case["expected_answer_terms"]):
            raise RuntimeError(f"{key}: no expected answer terms")
        if result["citation_validation"]["status"] != "ids_valid":
            raise RuntimeError(f"{key}: missing or invalid citations")
        evidence = " ".join(c["source"] + " " + c["excerpt"] for c in result["citations"])
        if not any(hint in evidence.lower() for hint in case["expected_source_hints"]):
            raise RuntimeError(f"{key}: expected evidence missing")
        print(f"{key} passed")


if __name__ == "__main__":
    check()
