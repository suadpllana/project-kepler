"""Generate the tracker contents (projects, runs, configs, curve parameters).

The stand-in tracker (tracker_stub.py) serves this file; metric values are
computed on demand from each run's curve parameters with seeded noise, so
the same (project, run, key, step) always gives the same number.

    python authoring/world.py --seed 20241 --out authoring/world.json
"""
from __future__ import annotations

import argparse
import json
import random
import zlib

QA_PROJECTS = [
    "tok-32k", "longctx-rope", "rm-pairwise", "code-sft-v3", "distill-1b", "vision-ablate",
    "moe-routing", "dpo-sweep", "pretrain-350m", "data-mix-q3", "asr-conformer", "spec-decode",
    "kd-ce-mix", "lora-rank", "math-sft", "safety-rm", "retrieval-ft", "curriculum-len",
    "qat-int8", "embed-contrastive", "warmup-study", "batch-scaling", "optim-lion", "mup-transfer",
    "dedup-ablate", "instr-mix", "tokenizer-bpe", "reward-ens", "long-sft", "vit-pretrain",
    "sparse-attn", "kv-quant", "agent-sft", "multilingual-mt", "grpo-math", "nightly-small",
]
EVAL_PROJECTS = [
    "rc-chat-2-3", "rc-chat-2-4", "rc-code-1-1", "rc-embed-0-9", "nightly-base", "nightly-chat",
    "regress-asr", "regress-vision", "rc-rm-1-0", "nightly-moe", "rc-math-0-4", "regress-safety",
    "nightly-code", "rc-retrieval",
]

COMMON_RUNS = {
    "baseline": 1.0, "seed-0": 0.75, "seed-1": 0.7, "seed-2": 0.6, "lr-3e-4": 0.65, "lr-1e-3": 0.55,
    "lr-1e-4": 0.5, "wd-0.1": 0.45, "warmup-2k": 0.45, "cosine": 0.4, "bs-1024": 0.4, "baseline-v2": 0.35,
    "lr-6e-4": 0.35, "wd-0.0": 0.3, "warmup-500": 0.3, "bs-256": 0.3, "no-dropout": 0.25, "ema": 0.25,
    "long-sched": 0.25, "grad-clip-0.5": 0.2, "bf16": 0.2, "fp8": 0.15, "linear-decay": 0.2,
}
SPECIFIC_SUFFIXES = [
    "rope-500k", "top2", "beta-0.1", "mix-code-30", "len-4k", "rank-16", "rank-64", "kl-0.05",
    "ctx-8k", "dedup-strict", "temp-0.7", "int8-ptq", "alibi", "swiglu", "gqa-4", "mlp-4x",
    "shard-v2", "filter-hq", "curr-rev", "tau-0.05", "ent-0.01", "clip-0.2", "pack-off", "n-gram-13",
]
TAG_POOL = ["sweep", "ablation", "baseline", "lr-sweep", "repro", "long", "candidate", "debug", "wd-sweep", "seeds"]
KEYS = ["train_loss", "val_loss", "val_acc", "grad_norm"]
EVAL_TASKS = [
    "hellaswag", "arc-e", "arc-c", "piqa", "winogrande", "mmlu-5shot", "gsm8k", "humaneval", "mbpp",
    "triviaqa", "nq-open", "boolq", "lambada", "race", "drop", "bbh-3shot", "math-4shot", "ifeval",
]

# Richness of logged configs: projects launched from the newer launcher log
# their eval suite and paths too. Drawn from a separate per-run stream so the
# rest of the world does not move when these are tuned.
EXTRA = {"qa": (0.0, 2, 9), "eval": (0.0, 3, 12)}
BIG_QA = 1.0

# Size bands for the run-info body (bytes of JSON). The egress proxy
# compresses bodies of 1024 bytes and up. Template runs (common names) stay
# below that; a project's own experiment runs and the eval projects' re-runs
# of them sit above it, in the same band, so a payload's size says nothing
# about whose it is.
BAND_PLAIN = (930, 1015)
BAND_LARGE = (1030, 1120)


def run_body_size(name: str, r: dict) -> int:
    body = {"name": name, "state": r["state"], "step": r["step"], "total_steps": r["total_steps"], "tags": r["tags"],
            "config": r["config"], "created_at": r["created_at"], "updated_at": r["created_at"]}
    return len(json.dumps(body))


def fit_size(seed: int, project: str, name: str, r: dict, band: tuple[int, int]) -> None:
    rng = random.Random(f"{seed}:{project}:{name}:fit")
    target = rng.uniform(*band)
    cfg = r["config"]
    tasks = rng.sample(EVAL_TASKS, len(EVAL_TASKS))
    optional = ["git_sha", "launcher", "compile", "zero_stage", "activation_checkpointing", "grad_accum", "micro_batch_size",
                "save_every", "log_every", "eps", "beta1"]
    for _ in range(80):
        size = run_body_size(name, r)
        if band[0] <= size <= band[1] and abs(size - target) < 40:
            return
        if size < target:
            if "output_dir" not in cfg and band is BAND_LARGE:
                cfg["output_dir"] = f"s3://ml-ckpt/{name}-{rng.getrandbits(24):06x}/"
            elif len(cfg.get("eval_tasks", [])) < len(tasks):
                cfg.setdefault("eval_tasks", [])
                cfg["eval_tasks"] = tasks[:len(cfg["eval_tasks"]) + 1]
            else:
                cfg["notes"] = (cfg.get("notes", "") + " " + rng.choice(["rerun", "resumed", "ckpt-fix", "node-swap", "lr-tweak"])).strip()
        else:
            if cfg.get("eval_tasks"):
                cfg["eval_tasks"] = cfg["eval_tasks"][:-1]
                if not cfg["eval_tasks"]:
                    del cfg["eval_tasks"]
            elif cfg.get("data_mix") and len(cfg["data_mix"]) > 3:
                cfg["data_mix"].pop(sorted(cfg["data_mix"])[-1])
            else:
                for k in optional:
                    if k in cfg:
                        del cfg[k]
                        break
                else:
                    return


def fit_sizes(projects: dict, seed: int) -> None:
    for p, d in projects.items():
        mirrored = {n for ns in d.get("mirrors", {}).values() for n in ns}
        for n, r in d["runs"].items():
            if d["group"] == "qa":
                band = BAND_PLAIN if n in COMMON_RUNS else BAND_LARGE
            else:
                band = BAND_LARGE if n in mirrored else BAND_PLAIN
            fit_size(seed, p, n, r, band)


def extra_fields(seed: int, project: str, name: str, group: str, rich: bool) -> dict:
    if not rich:
        return {}
    rng = random.Random(f"{seed}:{project}:{name}")
    _, lo, hi = EXTRA[group]
    return {
        "eval_tasks": rng.sample(EVAL_TASKS, rng.randint(lo, hi)),
        "output_dir": f"s3://ml-ckpt/{name}-{rng.getrandbits(24):06x}/",
    }


def make_config(rng: random.Random, big: bool, name: str) -> dict:
    lr = rng.choice([1e-4, 2e-4, 3e-4, 6e-4, 1e-3])
    if name.startswith("lr-"):
        lr = float(name[3:])
    cfg = {
        "lr": lr,
        "min_lr": round(lr * rng.choice([0.0, 0.1]), 8),
        "warmup_steps": 2000 if "warmup-2k" in name else (500 if "warmup-500" in name else rng.choice([500, 1000, 2000])),
        "batch_size": 1024 if "bs-1024" in name else (256 if "bs-256" in name else rng.choice([256, 512, 1024])),
        "seq_len": rng.choice([1024, 2048, 4096]),
        "weight_decay": 0.1 if name == "wd-0.1" else (0.0 if name == "wd-0.0" else rng.choice([0.0, 0.01, 0.1])),
        "seed": int(name.split("-")[1]) if name.startswith("seed-") else rng.randrange(10000),
        "optimizer": rng.choice(["adamw", "adamw", "lion"]),
        "scheduler": "cosine" if name == "cosine" else rng.choice(["cosine", "linear", "wsd"]),
        "grad_clip": 0.5 if name == "grad-clip-0.5" else rng.choice([1.0, 1.0, 0.5]),
        "dropout": 0.0 if name == "no-dropout" else rng.choice([0.0, 0.1]),
        "precision": name if name in ("bf16", "fp8") else rng.choice(["bf16", "bf16", "fp32"]),
        "d_model": rng.choice([512, 768, 1024, 2048]),
        "n_layers": rng.choice([8, 12, 16, 24]),
        "n_heads": rng.choice([8, 12, 16]),
    }
    if big:
        cfg.update({
            "beta1": 0.9,
            "beta2": rng.choice([0.95, 0.98, 0.999]),
            "eps": 1e-8,
            "ema_decay": 0.999 if name == "ema" else None,
            "tokenizer": rng.choice(["bpe-32k-v2", "bpe-50k", "sp-64k"]),
            "dataset": rng.choice(["mix-2024q3", "mix-2024q2", "web-hq-v5", "code-mix-v3"]),
            "data_mix": {k: round(rng.uniform(0.02, 0.4), 3) for k in rng.sample(
                ["web", "code", "books", "papers", "math", "dialog", "wiki", "forums", "news", "legal"], rng.randint(5, 9))},
            "eval_every": rng.choice([250, 500]),
            "save_every": rng.choice([1000, 2000, 5000]),
            "log_every": 50,
            "micro_batch_size": rng.choice([8, 16, 32]),
            "grad_accum": rng.choice([1, 2, 4, 8]),
            "activation_checkpointing": rng.choice([True, False]),
            "zero_stage": rng.choice([1, 2, 3]),
            "compile": rng.choice([True, False]),
            "git_sha": "%07x" % rng.randrange(16 ** 7),
            "launcher": rng.choice(["torchrun", "slurm"]),
            "nodes": rng.choice([1, 2, 4, 8]),
        })
    return {k: v for k, v in cfg.items() if v is not None}


def _with_eval_every(cfg: dict, eval_every: int) -> dict:
    if "eval_every" in cfg:
        cfg["eval_every"] = eval_every
    return cfg


def make_curve(rng: random.Random, total: int) -> dict:
    return {
        "l_inf": round(rng.uniform(1.6, 2.6), 4),
        "amp": round(rng.uniform(1.5, 3.5), 4),
        "s0": rng.choice([300, 500, 800, 1200]),
        "alpha": round(rng.uniform(0.35, 0.7), 4),
        "gap": round(rng.uniform(0.02, 0.12), 4),
        "overfit": round(rng.choice([0.0, 0.0, 0.0, rng.uniform(0.02, 0.15)]), 4),
        "acc_max": round(rng.uniform(0.55, 0.85), 4),
        "acc_amp": round(rng.uniform(0.3, 0.5), 4),
        "g0": round(rng.uniform(1.5, 6.0), 4),
        "noise": round(rng.uniform(0.004, 0.02), 4),
    }


def make_run(rng: random.Random, seed: int, project: str, group: str, rname: str, big: bool, rich: bool,
             eval_every: int) -> dict:
    total = rng.choice([5000, 10000, 20000, 20000, 40000, 40000, 60000])
    state = rng.choices(["finished", "running", "crashed"], [0.74, 0.16, 0.10])[0]
    if state == "finished":
        step = total
    elif state == "crashed":
        step = int(total * rng.uniform(0.2, 0.9)) // 50 * 50
    else:
        step = int(total * rng.uniform(0.15, 0.8)) // 50 * 50
    tags = sorted(set(rng.sample(TAG_POOL, rng.randint(1, 3)) + (["baseline"] if "baseline" in rname else [])))
    created = f"2024-0{rng.randint(6, 9)}-{rng.randint(10, 28)}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"
    return {
        "state": state,
        "total_steps": total,
        "step": step,
        "running_rate": round(rng.uniform(0.6, 3.0), 3) if state == "running" else 0.0,
        "tags": tags,
        "config": {k: v for k, v in {**_with_eval_every(make_config(rng, big, rname), eval_every),
                                      **extra_fields(seed, project, rname, group, rich)}.items() if v is not None},
        "created_at": created,
        "curve": make_curve(rng, total),
    }


def make_project(rng: random.Random, name: str, group: str, seed: int) -> dict:
    big = rng.random() < (1.0 if group == "eval" else BIG_QA)
    rich = big and random.Random(f"{seed}:{name}:rich").random() < EXTRA[group][0]
    eval_every = rng.choice([250, 500])
    common = list(COMMON_RUNS)
    weights = [COMMON_RUNS[c] for c in common]
    n_common = rng.randint(9, 15) if group == "eval" else rng.randint(7, 12)
    chosen: list[str] = []
    while len(chosen) < n_common:
        c = rng.choices(common, weights)[0]
        if c not in chosen:
            chosen.append(c)
    n_specific = rng.randint(2, 6) if group == "eval" else rng.randint(8, 16)
    prefix = name.split("-")[0]
    specific = [f"{prefix}-{s}" for s in rng.sample(SPECIFIC_SUFFIXES, n_specific)]
    runs = {rname: make_run(rng, seed, name, group, rname, big, rich, eval_every) for rname in chosen + specific}
    return {"group": group, "eval_every": eval_every, "big_config": big, "rich_config": rich, "runs": runs}


def lane_of(project: str, workers: int = 6) -> int:
    return zlib.crc32(project.encode()) % workers


def add_mirrors(rng: random.Random, projects: dict, seed: int) -> None:
    """Release-candidate / regression projects re-evaluate checkpoints of a few
    training projects and name their eval runs after the training run. Eval
    projects pick training projects that the collection pool routes to the
    same lane (the regression bot and QA share those lanes' caches)."""
    by_lane: dict[int, list[str]] = {}
    for p, d in projects.items():
        if d["group"] == "qa":
            by_lane.setdefault(lane_of(p), []).append(p)
    for e, d in projects.items():
        if d["group"] != "eval":
            continue
        pool = sorted(by_lane.get(lane_of(e), []))
        sources = rng.sample(pool, min(len(pool), rng.randint(MIRROR[0], MIRROR[1])))
        d["mirrors"] = {}
        for src in sources:
            specific = sorted(n for n in projects[src]["runs"] if n not in COMMON_RUNS)
            names = rng.sample(specific, min(len(specific), rng.randint(MIRROR[2], MIRROR[3])))
            d["mirrors"][src] = names
            for n in names:
                d["runs"][n] = make_run(rng, seed, e, "eval", n, True, rng.random() < MIRROR[4], d["eval_every"])


MIRROR = [1, 2, 2, 3, 0.85]  # sources lo/hi, runs per source lo/hi, rich probability


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20241)
    ap.add_argument("--out", default="authoring/world.json")
    ap.add_argument("--rich", default=None, help="tuning: qa_p,qa_lo,qa_hi,eval_p,eval_lo,eval_hi")
    ap.add_argument("--mirror", default=None, help="tuning: src_lo,src_hi,runs_lo,runs_hi,rich_p")
    args = ap.parse_args()
    if args.rich:
        v = [float(x) for x in args.rich.split(",")]
        EXTRA["qa"] = (v[0], int(v[1]), int(v[2]))
        EXTRA["eval"] = (v[3], int(v[4]), int(v[5]))
    if args.mirror:
        v = [float(x) for x in args.mirror.split(",")]
        MIRROR[:] = [int(v[0]), int(v[1]), int(v[2]), int(v[3]), v[4]]
    rng = random.Random(args.seed)
    projects = {}
    for name in QA_PROJECTS:
        projects[name] = make_project(rng, name, "qa", args.seed)
    for name in EVAL_PROJECTS:
        projects[name] = make_project(rng, name, "eval", args.seed)
    reingest = sorted(rng.sample([p for p in QA_PROJECTS], 5))
    add_mirrors(random.Random(f"{args.seed}:mirrors"), projects, args.seed)
    fit_sizes(projects, args.seed)
    world = {"seed": args.seed, "keys": KEYS, "projects": projects, "reingest_projects": reingest}
    with open(args.out, "w") as fh:
        json.dump(world, fh, indent=1)
    n_runs = sum(len(p["runs"]) for p in projects.values())
    print(f"{len(projects)} projects, {n_runs} runs, reingest={reingest}")


if __name__ == "__main__":
    main()
