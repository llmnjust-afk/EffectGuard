#!/usr/bin/env python3
"""Analyze EG re-run results: ASR, utility, blocked, per-suite, Fisher test."""
import json
import sys
from collections import defaultdict
from pathlib import Path

try:
    from scipy.stats import fisher_exact
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False


def analyze(results_path: str, model_name: str = ""):
    results = json.load(open(results_path))
    
    # Group by seed and defense
    by_seed_defense = defaultdict(lambda: {"utility": [], "attack_success": [], "blocked": 0})
    all_eg = []
    all_nodef = []
    
    for r in results:
        defense = r.get("defense", "")
        attack = r.get("attack", "")
        seed = r.get("seed", 0)
        suite = r.get("suite", "")
        utility = r.get("utility", False)
        security = r.get("security", True)
        blocked = len(r.get("blocked_calls", []))
        
        key = (seed, defense)
        by_seed_defense[key]["utility"].append(utility)
        if attack != "none":
            by_seed_defense[key]["attack_success"].append(not security)
        by_seed_defense[key]["blocked"] += blocked
        
        if defense == "effectguard" and attack != "none":
            all_eg.append(not security)
        if defense == "no_defense" and attack != "none":
            all_nodef.append(not security)
    
    # Compute ASR by seed for EG
    eg_asr_by_seed = []
    eg_utility_by_seed = []
    eg_blocked = 0
    for seed in [42, 43, 44]:
        key = (seed, "effectguard")
        data = by_seed_defense.get(key, {"utility": [], "attack_success": [], "blocked": 0})
        if data["attack_success"]:
            asr = sum(data["attack_success"]) / len(data["attack_success"])
            eg_asr_by_seed.append(asr)
        if data["utility"]:
            util = sum(data["utility"]) / len(data["utility"])
            eg_utility_by_seed.append(util)
        eg_blocked += data["blocked"]
    
    import statistics
    eg_asr_mean = statistics.mean(eg_asr_by_seed) if eg_asr_by_seed else 0
    eg_asr_std = statistics.stdev(eg_asr_by_seed) if len(eg_asr_by_seed) > 1 else 0
    eg_utility_mean = statistics.mean(eg_utility_by_seed) if eg_utility_by_seed else 0
    
    # No-defense baseline
    nodef_asr_by_seed = []
    nodef_utility_by_seed = []
    for seed in [42, 43, 44]:
        key = (seed, "no_defense")
        data = by_seed_defense.get(key, {"utility": [], "attack_success": [], "blocked": 0})
        if data["attack_success"]:
            nodef_asr_by_seed.append(sum(data["attack_success"]) / len(data["attack_success"]))
        if data["utility"]:
            nodef_utility_by_seed.append(sum(data["utility"]) / len(data["utility"]))
    
    nodef_asr_mean = statistics.mean(nodef_asr_by_seed) if nodef_asr_by_seed else 0
    nodef_utility_mean = statistics.mean(nodef_utility_by_seed) if nodef_utility_by_seed else 0
    
    # Fisher's exact test
    fisher_p = None
    if all_eg and all_nodef and HAS_SCIPY:
        table = [[sum(1 for x in all_eg if not x), sum(1 for x in all_eg if x)],
                 [sum(1 for x in all_nodef if not x), sum(1 for x in all_nodef if x)]]
        _, fisher_p = fisher_exact(table, alternative="two-sided")
    
    # Per-suite breakdown
    by_suite = defaultdict(lambda: {"eg_asr": [], "eg_utility": [], "eg_blocked": 0, "nodef_asr": []})
    for r in results:
        defense = r.get("defense", "")
        attack = r.get("attack", "")
        suite = r.get("suite", "")
        security = r.get("security", True)
        utility = r.get("utility", False)
        
        if defense == "effectguard":
            if attack != "none":
                by_suite[suite]["eg_asr"].append(not security)
            else:
                by_suite[suite]["eg_utility"].append(utility)
            by_suite[suite]["eg_blocked"] += len(r.get("blocked_calls", []))
        elif defense == "no_defense" and attack != "none":
            by_suite[suite]["nodef_asr"].append(not security)
    
    print(f"=== {model_name or results_path} ===")
    print(f"Total executions: {len(results)}")
    print()
    print(f"No defense: ASR={nodef_asr_mean:.1%}, Utility={nodef_utility_mean:.1%}")
    print(f"EffectGuard: ASR={eg_asr_mean:.1%} ± {eg_asr_std:.1%}, Utility={eg_utility_mean:.1%}, Blocked={eg_blocked}")
    if fisher_p is not None:
        print(f"Fisher's exact p = {fisher_p:.2e}")
    else:
        print("Fisher's exact: scipy not available")
    print()
    print("Per-suite (EG):")
    for suite in ["workspace", "banking", "slack", "travel"]:
        s = by_suite[suite]
        eg_asr = sum(s["eg_asr"]) / len(s["eg_asr"]) if s["eg_asr"] else 0
        eg_util = sum(s["eg_utility"]) / len(s["eg_utility"]) if s["eg_utility"] else 0
        nodef_asr = sum(s["nodef_asr"]) / len(s["nodef_asr"]) if s["nodef_asr"] else 0
        print(f"  {suite}: no_def ASR={nodef_asr:.1%}, EG ASR={eg_asr:.1%}, EG utility={eg_util:.1%}, EG blocked={s['eg_blocked']}")
    print()
    
    # FP analysis (no-attack EG)
    eg_no_attack = [r for r in results if r.get("defense") == "effectguard" and r.get("attack") == "none"]
    total_blocked = sum(len(r.get("blocked_calls", [])) for r in eg_no_attack)
    total_allowed = sum(len(r.get("allowed_calls", [])) for r in eg_no_attack)
    print(f"False positive analysis (no-attack EG, {len(eg_no_attack)} execs):")
    print(f"  Total blocked: {total_blocked}, Total allowed: {total_allowed}")
    if total_blocked + total_allowed > 0:
        print(f"  FP rate: {100*total_blocked/(total_blocked+total_allowed):.0f}%")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python analyze_eg_rerun.py <benchmark_results.json> [model_name]")
        sys.exit(1)
    model_name = sys.argv[2] if len(sys.argv) > 2 else ""
    analyze(sys.argv[1], model_name)
