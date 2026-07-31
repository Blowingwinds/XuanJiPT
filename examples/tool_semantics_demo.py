"""Demo for semantic tool capability selection and invocation."""

from __future__ import annotations

import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tool_library.blackboard import SemanticBlackboard
from tool_library.engine import ToolInvocationEngine
from tool_library.models import AbstractAction
from tool_library.policy import SafetyPolicy
from tool_library.registry import ToolRegistry


def main() -> None:
    registry = ToolRegistry.from_file(
        PROJECT_ROOT / "knowledge_base" / "tool_capabilities" / "semantic_tools.yaml"
    )
    blackboard = SemanticBlackboard()
    policy = SafetyPolicy(scope=["192.168.56.10"])
    engine = ToolInvocationEngine(registry=registry, blackboard=blackboard, policy=policy)

    action = AbstractAction.from_dict(
        {
            "action_type": "service_fingerprint",
            "target": "192.168.56.10",
            "target_type": "host",
            "constraints": {
                "max_risk": "low",
                "max_noise": "medium",
            },
            "required_outputs": ["service_name", "service_version"],
        }
    )

    result = engine.invoke(action)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    print(json.dumps(blackboard.get_target_state("192.168.56.10"), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
