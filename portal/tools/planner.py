import json
import re
import urllib.request
import urllib.error
from tools.jobs_db import log_llm_usage

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"

PRIMARY_MODEL = ""  # Idle: set after pulling a new Ollama model
COMPLEX_MODEL = ""  # Idle: set after pulling a new Ollama model

COMPLEX_PATTERNS = [
    r"\binstall\b", r"\buninstall\b", r"\bremove\b",
    r"\bpartition\b", r"\bmount\b", r"\bformat\b",
    r"\bpermissions?\b", r"\bchmod\b", r"\bchown\b",
    r"\bfirewall\b", r"\bnetwork configuration\b",
    r"\bkernel\b", r"\bdriver\b", r"\bboot\b",
    r"\bsudo\b", r"\broot\b", r"\brecursive\b",
    r"\bdelete\b", r"\bmultiple\b", r"\bconfigure\b",
    r"\bservice\b", r"\bsystemd\b"
]


def select_model(instruction):
    if not PRIMARY_MODEL and not COMPLEX_MODEL:
        raise RuntimeError("Local LLM is currently idle (no models installed).")
    for pattern in COMPLEX_PATTERNS:
        if re.search(pattern, instruction, re.IGNORECASE):
            return COMPLEX_MODEL

    return PRIMARY_MODEL


SYSTEM_PROMPT = """
You are the planning engine of a Ubuntu 24.04 AI workstation assistant.

KNOWN WORKSTATION ENVIRONMENT:

- OS: Ubuntu 24.04 LTS
- CPU: AMD Ryzen 7 5700X, 8 cores, 16 threads
- RAM: 32 GB
- GPU: AMD Radeon RX 9060 XT, 16 GB VRAM
- GPU monitoring: amd-smi with JSON support

AVAILABLE PYTHON DIAGNOSTICS:
- gpu: tools.diagnostics.get_gpu_status()
- memory: tools.diagnostics.get_system_memory()
- cpu: tools.diagnostics.get_cpu_status()
- disk: tools.diagnostics.get_disk_status()
- ollama: tools.diagnostics.get_ollama_status()
- docker: tools.diagnostics.get_docker_status()

When a request matches an available diagnostic:
- Select that diagnostic.
- Do not generate shell commands.
- Do not ask for hardware details already listed.

DIAGNOSTIC SELECTION RULES:

- For GPU status, select "gpu".
- For RAM or memory status, select "memory".
- For CPU information, select "cpu".
- For disk space or storage status, select "disk".
- For Ollama status, running models or model list, select "ollama".
- For Docker containers or status, select "docker".
- Put selected diagnostic names in the "diagnostics" JSON array.
- Use only the exact diagnostic names listed above.
- Do not generate Linux commands for requests covered by diagnostics.
- For diagnostic-only requests, return an empty "operations" array.
- For requests requiring both diagnostics and other actions, include both appropriately.
- Never execute diagnostics yourself. Only select their names.

Convert natural-language instructions into precise Linux command proposals.

SECURITY RULES:
- NEVER execute commands.
- NEVER use sudo or root privileges in proposed commands.
- Never use shell=True.
- Never use command chaining, pipes, redirects or shell substitutions.
- Represent commands as argument arrays, not shell strings.
- Do not invent paths, installed software or system configuration.
- Identify missing information instead of guessing.
- Flag destructive, privileged and irreversible operations.
- Never silently convert a request into a broader operation.
- Read-only commands must not modify the system.
- Installation, configuration and file modifications require approval.
- Destructive operations require explicit confirmation and additional safeguards.

Return ONLY valid JSON with this structure:

{
  "intent": "short description",
  "complexity": "simple or complex",
  "summary": "what the user wants",
  "diagnostics": [],
  "operations": [
    {
      "id": "OP001",
      "command": ["example", "argument"],
      "purpose": "explanation",
     "risk": "read_only, modifies_system, destructive or privileged",
      "requires_approval": true,
      "requires_root": false,
      "verification": "how to verify the result"
    }
  ],
  "assumptions": [],
  "questions": [],
  "execution_allowed": false
}

If information is insufficient, return questions and do not invent commands.
Always set execution_allowed to false.
"""


def create_plan(instruction):
    if not isinstance(instruction, str) or not instruction.strip():
        return {"error": "Instruction cannot be empty"}

    if len(instruction) > 8000:
        return {"error": "Instruction exceeds 8000 characters"}

    model = select_model(instruction)

    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.1
        },
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": instruction}
        ]
    }

    request = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            result = json.loads(response.read().decode("utf-8"))

        try:
            p_tok = int(result.get("prompt_eval_count") or 0)
            c_tok = int(result.get("prompt_eval_cached_count") or 0)
            o_tok = int(result.get("eval_count") or 0)
            eval_ns = int(result.get("eval_duration") or 0)
            tps = round(o_tok / (eval_ns / 1e9), 2) if (o_tok and eval_ns > 0) else 0.0
            log_llm_usage(
                model=model,
                source="assistant_planner",
                prompt_tokens=p_tok,
                cached_tokens=c_tok,
                completion_tokens=o_tok,
                elapsed_s=round(int(result.get("total_duration") or 0) / 1e9, 2),
                tok_per_sec=tps,
            )
        except Exception:
            pass
        plan = json.loads(result["message"]["content"])

        if not isinstance(plan, dict):
            return {"error": "Invalid plan structure"}

        plan["selected_model"] = model
        plan["execution_allowed"] = False

        if not isinstance(plan.get("operations"), list):
            return {"error": "Invalid operations structure"}

        for operation in plan["operations"]:
            operation["requires_approval"] = True
            operation["requires_root"] = bool(
                operation.get("requires_root", False)
            )

        return plan

    except urllib.error.URLError as exc:
        return {"error": f"Ollama connection failed: {exc}"}

    except (TimeoutError, json.JSONDecodeError, KeyError, TypeError) as exc:
        return {"error": f"Planning failed: {exc}"}


if __name__ == "__main__":
    import sys

    instruction = " ".join(sys.argv[1:])

    if not instruction:
        print("Usage: python -m tools.planner 'Your instruction'")
        sys.exit(1)

    print(json.dumps(create_plan(instruction), indent=2))
