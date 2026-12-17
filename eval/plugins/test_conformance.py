"""Both harnesses must apply the same rules and say the same things: the shared cases in policy_cases.json run through
the OpenCode plugin (TypeScript, via conformance.ts), the Hermes plugin's hooks and the runner's gates (Python).
  python3 eval/plugins/test_conformance.py"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
import gates  # noqa: E402

cases = json.loads((HERE / "policy_cases.json").read_text())
out = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(HERE / "conformance.ts")],
                     capture_output=True, text=True, check=True).stdout
ts = json.loads(out.strip().splitlines()[-1])

os.environ.update({"EVAL_RUN_DIR": tempfile.mkdtemp(), "EVAL_REPO": tempfile.mkdtemp(), "EVAL_TOOLS": str(HERE.parent / "tools")})
spec = importlib.util.spec_from_file_location("hg", HERE / "hermes_guardrail" / "__init__.py")
hg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hg)

fails = 0
for case, ts_d in zip(cases["shell"], ts["shell"]):
    py_d = gates.shell_decision(case["command"])
    hook = hg._pre_tool_call("terminal", {"command": case["command"]})
    hermes_d = None if hook is None else (["refuse", hook["message"]] if hook["action"] == "block" else ["rewrite", hook["args"]["command"]])
    want = case["expect"]
    ok = (py_d is None) == (want is None) and (want is None or (py_d[0] == want[0] and (len(want) < 2 or py_d[1] == want[1])))
    ok = ok and list(py_d or []) == list(ts_d or []) == list(hermes_d or [])
    fails += not ok
    print(("ok  " if ok else "FAIL"), case["command"], "| python:", py_d, "| opencode:", ts_d, "| hermes hook:", hermes_d)
for case, ts_d in zip(cases.get("prisma_pending", []), ts.get("prisma_pending", [])):
    py_d = gates.prisma_pending(case["out"])
    ok = py_d == ts_d == case["expect"]
    fails += not ok
    print(("ok  " if ok else "FAIL"), "prisma_pending", repr(case["out"][-60:]), "| python:", py_d, "| opencode:", ts_d)
for case, ts_d in zip(cases.get("prisma_removed", []), ts.get("prisma_removed", [])):
    py_d = gates.prisma_removed(case["before"], case["after"])
    ok = py_d == ts_d == case["expect"]
    fails += not ok
    print(("ok  " if ok else "FAIL"), "prisma_removed", case["expect"], "| python:", py_d, "| opencode:", ts_d)
for case, ts_d in zip(cases.get("prisma_fields_removed", []), ts.get("prisma_fields_removed", [])):
    py_d = gates.prisma_fields_removed(case["before"], case["after"])
    ok = py_d == ts_d == case["expect"]
    fails += not ok
    print(("ok  " if ok else "FAIL"), "prisma_fields_removed", case["expect"], "| python:", py_d, "| opencode:", ts_d)
for name, values in cases["messages"].items():
    ok = gates.message(name, **values) == ts["messages"][name]
    fails += not ok
    print(("ok  " if ok else "FAIL"), "message", name)
print("conformance:", "all cases agree" if not fails else f"{fails} mismatches")
sys.exit(1 if fails else 0)
