#!/usr/bin/env python3
"""Route one request without any model or key: rules, material priors, retrieval, decision.

Example: python3 scripts/route.py "第二段BGM降三分贝" --work
         python3 scripts/route.py "帮我剪一下" --material talking
         python3 scripts/route.py "口播精剪一下，然后做抖音和B站两个版本" --material talking --spec
         python3 scripts/route.py "把口播里的口误删掉" --material talking --spec --diagnose
Material archetypes are synthetic stand-ins (see harness/evals/materials.py), not real probes.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.evals.materials import NAMES, archetype  # noqa: E402
from harness.intent import availability, route, task_spec  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("utterance")
    parser.add_argument("--work", action="store_true", help="a current work exists (revision context)")
    parser.add_argument("--material", choices=NAMES)
    parser.add_argument("--material-text", default="", help="transcript or other text found in the materials")
    parser.add_argument("--full", action="store_true", help="print the whole trace, not just the decision")
    parser.add_argument("--spec", action="store_true", help="print the compiled task-spec/1 instead")
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="read this machine's dependency inventory and report capability gaps (read-only)",
    )
    parser.add_argument("--unavailable", default="", help="comma-separated entry ids to treat as unavailable")
    args = parser.parse_args(argv)
    unavailable = tuple(x for x in args.unavailable.split(",") if x)
    if args.spec:
        spec = task_spec.compile_spec(
            args.utterance,
            work={"exists": args.work},
            brief=archetype(args.material),
            material_text=args.material_text,
            unavailable=unavailable,
            availability=availability.diagnose() if args.diagnose else None,
        )
        print(json.dumps(spec, ensure_ascii=False, indent=1))
        return 0
    if args.diagnose:
        unavailable += tuple(availability.diagnose()["unavailable"])
    result = route.route(
        args.utterance,
        work_exists=args.work,
        brief=archetype(args.material),
        material_text=args.material_text,
        unavailable=unavailable,
    )
    if not args.full:
        result = {
            "decision": result["decision"],
            "delivery_mode": result["rules"]["delivery_mode"],
            "frozen": result["rules"]["frozen"],
            "fired_rules": result["rules"]["fired_rules"],
            "priors_fired": result["priors"]["fired"],
            "backend": result["retrieval"]["backend"],
            "candidates": [(c["id"], c["score"], c["source"]) for c in result["retrieval"]["candidates"]],
            "injection_flags": [f["kind"] for f in result["injection_flags"]],
        }
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
