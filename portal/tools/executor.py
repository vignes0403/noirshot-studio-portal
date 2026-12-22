import json
from tools.diagnostics import TOOLS, run_diagnostic


def execute_diagnostics(plan):
    """Execute only validated, allowlisted read-only diagnostics."""

    if not isinstance(plan, dict):
        return {"error": "Invalid plan format"}

    requested = plan.get("diagnostics", [])

    if not isinstance(requested, list):
        return {"error": "Diagnostics must be a list"}

    if len(requested) > len(TOOLS):
        return {"error": "Too many diagnostic requests"}

    if any(not isinstance(name, str) for name in requested):
        return {"error": "Diagnostic names must be strings"}

    if len(requested) != len(set(requested)):
        return {"error": "Duplicate diagnostic requests"}

    invalid = [name for name in requested if name not in TOOLS]

    if invalid:
        return {
            "error": "Diagnostic not permitted",
            "invalid_diagnostics": invalid
        }

    results = {}

    for name in requested:
        results[name] = run_diagnostic(name)

    return {
        "status": "completed",
        "executed_diagnostics": list(results.keys()),
        "results": results,
        "linux_operations_executed": False
    }


if __name__ == "__main__":
    test_plan = {
        "diagnostics": ["gpu", "memory"],
        "operations": [],
        "execution_allowed": False
    }

    result = execute_diagnostics(test_plan)
    print(json.dumps(result, indent=2))
