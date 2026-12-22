import json
from tools.planner import create_plan
from tools.executor import execute_diagnostics


def process_instruction(instruction):
    """Plan an instruction and execute only approved diagnostics."""

    if not isinstance(instruction, str) or not instruction.strip():
        return {"error": "Instruction cannot be empty"}

    plan = create_plan(instruction)

    if "error" in plan:
        return {
            "status": "planning_failed",
            "error": plan["error"]
        }

    diagnostics = plan.get("diagnostics", [])

    if not isinstance(diagnostics, list):
        return {"error": "Invalid diagnostics structure"}

    result = execute_diagnostics({
        "diagnostics": diagnostics
    })

    return {
        "status": "completed" if "error" not in result else "execution_rejected",
        "instruction": instruction,
        "plan": plan,
        "diagnostic_results": result,
        "linux_operations_executed": False
    }


if __name__ == "__main__":
    import sys

    instruction = " ".join(sys.argv[1:])

    if not instruction:
        print("Usage: python -m tools.assistant 'Your instruction'")
        sys.exit(1)

    output = process_instruction(instruction)
    print(json.dumps(output, indent=2))
