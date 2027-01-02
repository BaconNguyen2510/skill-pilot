"""CLI entrypoint for Skill Pilot Power Edition FastMCP server."""

from __future__ import annotations

import argparse
import json
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--rebuild-index", action="store_true")
    parser.add_argument("--workspace", default=".")
    args = parser.parse_args()

    from skill_pilot_mcp import server

    if args.self_test:
        res = server.run_self_test()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.rebuild_index:
        import pathlib

        from skill_pilot_mcp import hybrid_index

        ws = pathlib.Path(args.workspace).expanduser().resolve()
        res = hybrid_index.rebuild_skill_index(workspace=ws)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    server.mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
