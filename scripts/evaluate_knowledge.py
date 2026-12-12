"""Run only against a local development stack with an explicitly scoped test model."""

import argparse
import time

import httpx

from tests.integration.test_knowledge import samples

CASES = [
    ("杭州出差酒店住三晚最多报销多少钱？请用阿拉伯数字计算。", "1440", {"travel.docx"}),
    ("北京出差酒店最多报销多少？", None, set()),
    ("采购了多少个松林传感器？", "317", {"delivery.xlsx"}),
    ("星河项目什么时候验收？", "16", {"launch.md"}),
    ("CT-86 在 2025 年的单价是多少？", "720", {"devices.txt"}),
    ("CT-86 在 2024 年的单价是多少？", None, set()),
    ("CT-86 和 CT-88 在 2025 年的单价相差多少元？", "120", {"devices.txt", "other.txt"}),
    ("西安员工每年可休几天带薪假？", "12", {"policy.txt"}),
    ("上海员工每年可休几天带薪假？", "15", {"policy.txt", "exception.txt"}),
]


def run(client):
    token = client.post("/auth/dev-token", json={"email": "dev@deep-agent.local"}).raise_for_status().json()
    client.headers["Authorization"] = "Bearer " + token["access_token"]
    me = client.get("/me").raise_for_status().json()
    client.headers["X-Tenant-Id"] = me["memberships"][0]["tenant_id"]
    ws = next(w["workspace_id"] for w in client.get("/workspaces").json() if w["kind"] == "personal")
    space = client.post("/knowledge/spaces", json={"name": "RAG 回归样本"}).raise_for_status().json()["space_id"]
    files = [(name, data) for name, data, *_ in samples()] + [
        ("devices.txt", "2025 年 CT-86 单价为 720 元。"),
        ("other.txt", "2025 年 CT-88 单价为 600 元。"),
        ("policy.txt", "全国员工每年享有 12 天带薪年休假，各地另有规定的除外。"),
        ("exception.txt", "上海员工每年享有 15 天带薪年休假。"),
    ]
    for name, data in files:
        client.post(
            f"/knowledge/spaces/{space}/uploads", data={"workspace_id": ws}, files={"file": (name, data)}
        ).raise_for_status()
    failures = 0
    for question, expected, names in CASES:
        start = time.monotonic()
        response = client.post("/knowledge/ask", json={"question": question, "space_id": space})
        result = response.json()
        answer = result.get("answer", "")
        sources = {h["filename"] for h in result.get("citations", [])}
        if not result.get("generated"):
            status = "unavailable"
        elif not (expected in answer if expected else answer == "未找到相关依据。"):
            status = "answer"
        elif sources != names:
            status = "citation"
        else:
            status = "pass"
        failures += status != "pass"
        print(status, round(time.monotonic() - start, 2), question, answer, sorted(sources), flush=True)
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}/api/v1", timeout=240, trust_env=False) as client:
        raise SystemExit(run(client))
