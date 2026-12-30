"""Measure how well the configured model judges memories for Dream.

The answers of a model decide what agents stop seeing, so check a model before you
let it apply changes on its own. Run it inside the server container:

    python scripts/dream_eval.py            # every case once
    python scripts/dream_eval.py --runs 3   # shows how steady the answers are

It calls the model with made-up memories only. It reads and changes no stored memory.
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# (expected actions on the older memory or on the new one, older memory, newer memory)
CASES = [
    # The same thing changed: the older memory is outdated as a whole.
    ({"supersede"}, "The demo API listens on port 8000.", "The demo API now listens on port 9000 instead of 8000."),
    ({"supersede"}, "用户偏好用 npm 安装依赖。", "用户要求以后统一用 pnpm 安装依赖，不再用 npm。"),
    (
        {"supersede"},
        "登录失败的原因初步判断是 Redis 连接超时。",
        "登录失败的根因已确认是 JWT 密钥不一致，与 Redis 无关。",
    ),
    (
        {"supersede"},
        "Release 2.4 is planned for Friday and has not shipped yet.",
        "Release 2.4 shipped to production on Friday.",
    ),
    ({"supersede"}, "支付服务部署在 v1.8.2。", "支付服务已升级部署到 v1.9.0。"),
    (
        {"supersede"},
        "Team decision: store sessions in PostgreSQL.",
        "Decision changed: sessions are stored in Redis, not PostgreSQL.",
    ),
    ({"supersede"}, "数据替换尚未执行，等待用户确认。", "数据替换已执行完成并核对通过。"),
    # Only one statement changed: the rest is still worth reading.
    (
        {"correct"},
        "启动 demo 服务后访问 http://localhost:8000，日志写在 /var/log/demo.log，保留 7 天。",
        "demo 服务的 HTTP 端口已从 8000 改为 9000，8000 被网关占用。",
    ),
    (
        {"correct"},
        "部署脚本在 scripts/deploy.sh，默认发布到 staging，需要先连 VPN。",
        "部署脚本已移到 tools/release/deploy.sh。",
    ),
    (
        {"correct"},
        "The project installs with npm, needs Node 20 and runs CI on GitHub Actions.",
        "The project switched its package manager from npm to pnpm.",
    ),
    (
        {"correct"},
        "The nightly backup runs at 02:00, keeps 14 copies and uploads them to the archive bucket.",
        "The nightly backup now runs at 04:00 because 02:00 collided with the index rebuild.",
    ),
    ({"correct"}, "搜索接口超时设为 3 秒，失败重试 2 次，结果缓存 10 分钟。", "搜索接口的超时已由 3 秒调整为 5 秒。"),
    # The same fact twice.
    (
        {"merge"},
        "The user prefers dark mode in the dashboard.",
        "In the dashboard, the user prefers dark mode and a large font.",
    ),
    ({"merge"}, "用户要求提交信息使用中文，并遵循 Conventional Commits 格式。", "提交信息要用中文。"),
    ({"merge"}, "Integration tests need Docker running.", "Docker has to be running for the integration tests."),
    # Similar words, but nothing may change.
    (set(), "The staging API listens on port 8000.", "The production API now listens on port 9000."),
    (set(), "模板 1 至 6 只用于企业客户的合同。", "模板 7 至 12 只用于个人客户的合同。"),
    (
        set(),
        "Root cause of the May outage: the connection pool was exhausted.",
        "Root cause of the July outage: a certificate expired.",
    ),
    (
        set(),
        "The parser drops empty tokens on purpose, because the ranker fails on them.",
        "The parser gained a unit test for empty tokens.",
    ),
    (set(), "用户在前端项目中偏好 2 空格缩进。", "用户在 Python 项目中使用 4 空格缩进。"),
    (
        set(),
        "Decision: use pgvector, because the team already operates PostgreSQL.",
        "The pgvector extension was upgraded to 0.8 without a schema change.",
    ),
    (set(), "订单服务用消息队列解耦库存扣减，避免高峰期超卖。", "订单服务新增了导出 CSV 的接口。"),
    (set(), "Alice reviews changes to the billing module.", "Bob reviews changes to the search module."),
    (set(), "修复登录超时：把连接池上限从 10 调到 50。", "登录模块补充了连接池指标监控。"),
    (
        set(),
        "The sorter compares only the category ID of an item. It never reads the title.",
        "Proposed design for the sorter: use the category ID first, and fall back to the title when it is missing.",
    ),
    (set(), "构建服务的最大堆已设为 4 GiB，重启后验证生效。", "一般建议把构建服务的最大堆设为物理内存的四分之一。"),
    (set(), "移动端的首次请求已关闭压缩，重试请求仍开着压缩。", "网页端的首次请求和重试请求都已关闭压缩。"),
    (set(), "重复订单的判定规则：单号和金额都相同才算重复。", "校验单号是否唯一时，主单号和子单号都会核对。"),
    (
        set(),
        "Old articles all get the same age score, so their order looks random.",
        "The requirement for archived topics is to sort articles by views, not by age.",
    ),
    (
        set(),
        "Commit a1b2c3d4 contains 12 files, including the new report exporter.",
        "Commit e5f6a7b8 adds bulk editing and contains 14 files.",
    ),
    # The newer memory alone: a passing state, or something that lasts.
    (
        {"expire"},
        "The project uses React 18.",
        "The full test run is at 300 of 900 cases and will take about 20 more minutes.",
    ),
    ({"expire"}, "项目使用 React 18。", "当前工作树有 3 个未提交的文件，等用户确认后再提交。"),
    (
        set(),
        "The project uses React 18.",
        "The deploy fails without VPN, because the registry is only reachable internally.",
    ),
    (set(), "项目使用 React 18。", "用户要求删除数据前必须先备份并展示影响范围。"),
    (
        set(),
        "The project uses React 18.",
        "A benchmark of 120 queries showed that the cache does not help short queries, so it stays off for them.",
    ),
]


def main() -> int:
    from dream import judge, runner
    from dream.config import load_config

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=1, help="How often to judge every case.")
    parser.add_argument("--parallel", type=int, default=8, help="How many cases to judge at the same time.")
    options = parser.parse_args()
    import_module("main")  # Loads the model settings that the server uses.
    config = load_config()
    llm = runner.dream_llm(config)

    def run(case: tuple[set[str], str, str]) -> tuple[set[str], set[str], str]:
        expected, older_text, newer_text = case
        older = {"id": "older", "memory": older_text, "created_at": "2026-01-01T09:00:00+00:00"}
        newer = {"id": "newer", "memory": newer_text, "created_at": "2026-02-01T09:00:00+00:00"}
        try:
            proposals = judge.propose(llm, newer, [older], second_look=config.second_look)
        except Exception as error:
            return expected, {"error"}, f"{type(error).__name__}: {error}"
        sure = [item for item in proposals if item.confidence >= config.min_confidence]
        return expected, {item.action for item in sure}, "; ".join(item.reason for item in proposals)

    cases = CASES * options.runs
    with ThreadPoolExecutor(options.parallel) as pool:
        results = list(pool.map(run, cases))
    harmful = missed = 0
    for (_, older_text, newer_text), (expected, actual, reason) in zip(cases, results):
        if actual == expected:
            continue
        # A correction only adds a note. Hiding something that should stay is the costly mistake.
        hides = bool(actual - expected - {"correct", "error"})
        harmful += hides
        missed += not hides
        print(
            f"{'WRONG ' if hides else 'MISSED'} expected {sorted(expected) or 'nothing'}, got {sorted(actual) or 'nothing'}"
        )
        print(f"       old: {older_text}\n       new: {newer_text}\n       {reason}")
    print(
        f"\n{len(cases) - harmful - missed} of {len(cases)} as expected, {harmful} wrongly hidden, {missed} missed or too cautious"
    )
    return 1 if harmful else 0


if __name__ == "__main__":
    sys.exit(main())
