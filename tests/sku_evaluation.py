"""Compare rules and the local model using inputs separated from the answer key."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

import sku_model


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def load_cases(dataset):
    if dataset is None:
        rows = read_jsonl(DATA / "sku_inputs.jsonl")
        answers = {row["id"]: row["skus"] for row in read_jsonl(DATA / "sku_answers.jsonl")}
    else:
        supplied = read_jsonl(dataset)
        rows = [
            {"id": row["id"], "input": row["text"], "meta": row.get("meta", {}),
             "scenario": row.get("meta", {}).get("scenario", "unlabeled")}
            for row in supplied
        ]
        answers = {row["id"]: row["answer"] for row in supplied}
    if not rows or len(rows) != len(answers) or {row["id"] for row in rows} != answers.keys():
        raise ValueError("测试输入和标准答案的编号必须唯一且一一对应。")
    if any(not isinstance(codes, list) or any(not isinstance(code, str) for code in codes) for codes in answers.values()):
        raise ValueError("标准答案必须是字符串列表，才能保留前导零。")
    return rows, answers


def rule_predictions(inputs):
    script = """
const fs = require('node:fs');
const vm = require('node:vm');
const scope = vm.createContext({});
vm.runInContext(fs.readFileSync('sku.js', 'utf8'), scope);
const inputs = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(inputs.map(input => {
  const start = performance.now();
  const skus = scope.extractSkus(input);
  return {skus, ms: performance.now() - start};
})));
"""
    result = subprocess.run(
        ["node", "-e", script], input=json.dumps(inputs), text=True, encoding="utf-8",
        capture_output=True, cwd=ROOT, check=True,
    )
    return json.loads(result.stdout)


def predict_with_model(text):
    starting = perf_counter()
    try:
        result = {"skus": sku_model.extract(text)}
    except sku_model.SkuModelError as exc:
        if not sku_model.available():
            raise RuntimeError("本机模型已断开，任务中止。重启后可沿用该测试目录继续。") from exc
        result = {"skus": [], "error": str(exc)}
    return {**result, "ms": (perf_counter() - starting) * 1000}


def model_predictions(rows, *, workers, checkpoint=None):
    saved = read_jsonl(checkpoint) if checkpoint and checkpoint.exists() else []
    outcomes = {item["id"]: item["result"] for item in saved}
    remaining = [row for row in rows if row["id"] not in outcomes]
    if remaining and not sku_model.available():
        raise SystemExit("请先启动本机 Qwen3-4B 服务，再运行模型对照测试。")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = pool.map(predict_with_model, (row["input"] for row in remaining))
        for row, result in zip(remaining, outputs, strict=True):
            outcomes[row["id"]] = result
            if checkpoint:
                with checkpoint.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"id": row["id"], "result": result}) + "\n")
                if len(outcomes) in (1, len(rows)) or len(outcomes) % 25 == 0:
                    print(f"Model progress: {len(outcomes)}/{len(rows)}", flush=True)
    return [outcomes[row["id"]] for row in rows]


def collect(rows, answer_key, predictions):
    counts = defaultdict(lambda: [0, 0])
    buckets = defaultdict(lambda: [0, 0])
    tp = fp = fn = 0
    misses = []
    timings = []
    errors = 0
    for case, outcome in zip(rows, predictions, strict=True):
        key = case["id"]
        expected = answer_key[key]
        actual = outcome["skus"]
        error = outcome.get("error")
        correct = error is None and actual == expected
        counts[case["scenario"]][0] += int(correct)
        counts[case["scenario"]][1] += 1
        info = case.get("meta", {})
        for label, applies in (
            ("empty_answer", not expected), ("only_excluded_old", not expected and info.get("has_old")),
            ("old_code_present", info.get("has_old")), ("order_or_waybill", info.get("has_order")),
            ("repeated_mentions", info.get("has_duplicate")), ("multiple_skus", len(expected) > 1),
        ):
            if applies:
                buckets[label][0] += int(correct)
                buckets[label][1] += 1
        tp += len(set(actual) & set(expected))
        fp += len(set(actual) - set(expected))
        fn += len(set(expected) - set(actual))
        if not correct:
            misses.append({"id": key, "expected": expected, "actual": actual, **({"error": error} if error else {})})
        if error is None:
            timings.append(outcome["ms"])
        else:
            errors += 1
    passed = sum(score[0] for score in counts.values())
    denominator = 2 * tp + fp + fn
    return {
        "exact_cases": passed, "total_cases": len(rows), "request_errors": errors,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "f1": round(2 * tp / denominator, 4) if denominator else None,
        "true_positive": tp, "false_positive": fp, "false_negative": fn,
        "median_success_ms": round(median(timings), 1) if timings else None,
        "by_scenario_exact_total": dict(counts), "by_bucket_exact_total": dict(buckets), "mismatches": misses,
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["rules", "model", "both"], default="both")
    parser.add_argument("--dataset", type=Path, help="External JSONL with id, text, answer and optional meta")
    parser.add_argument("--run-dir", type=Path, help="Metrics and a resumable model checkpoint")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    rows, answer_key = load_cases(args.dataset)
    texts = [row["input"] for row in rows]
    result = {}
    checkpoint = None
    if args.run_dir:
        args.run_dir.mkdir(parents=True, exist_ok=True)
        checkpoint = args.run_dir / "model_predictions.jsonl"
        run_info = {
            "sha256": sha256(json.dumps([rows, answer_key], sort_keys=True).encode()).hexdigest(),
            "model_code_sha256": sha256(Path(sku_model.__file__).read_bytes()).hexdigest(),
            "model": sku_model.MODEL_ID, "workers": args.workers, "records": len(rows),
        }
        manifest = args.run_dir / "manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != run_info:
            raise SystemExit("已有测试目录的输入或配置不同，请选择一个新目录。")
        write_json(manifest, run_info)
    if args.mode in ("rules", "both"):
        result["rules"] = collect(rows, answer_key, rule_predictions(texts))
        if args.run_dir:
            write_json(args.run_dir / "rules.json", result["rules"])
            print(f"Rules complete: {result['rules']['exact_cases']}/{len(rows)} exact", flush=True)
    if args.mode in ("model", "both"):
        result["model"] = collect(rows, answer_key, model_predictions(rows, workers=args.workers, checkpoint=checkpoint))
        if args.run_dir:
            write_json(args.run_dir / "model.json", result["model"])
            print(f"Model complete: {result['model']['exact_cases']}/{len(rows)} exact", flush=True)
    if not args.run_dir:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
