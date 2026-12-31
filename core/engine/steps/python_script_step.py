"""
core/engine/steps/python_script_step.py

Migrated from MasterActionRunner._run_python().
Injects WorkflowStepAPI as ``workflow_api`` instead of exposing raw runner state.
"""
from __future__ import annotations

from core.engine.steps.base_step import BaseStep
from core.plugins.plugin_step_protocol import StepContext
from core.registries import local_features


class PythonScriptStep(BaseStep):
    step_type = "PYTHON_SCRIPT"
    label = "Python Script"
    category = "Transform"
    description = "Run a Python script. It is not sandboxed: it has the user's own rights."
    input_schema = {
        "script": {"type": "string", "label": "Python Script", "required": True},
    }

    def execute(self, context: StepContext, inputs: dict):
        script = inputs.get("script", "")
        if not script.strip():
            return self.build_result("")

        # Build the local scope — workflow_api is the only bridge to the runner.
        local_scope: dict = {
            "state": dict(context.state),   # read-only snapshot
            "result": None,
            "workflow_api": context.api,
        }

        local_scope.update(local_features.call("script_scope", context, default={}))

        try:
            exec(script, {}, local_scope)  # noqa: S102
        except Exception as e:
            return self.build_result(f"Script Execution Error: {e}")

        return self.build_result(local_scope.get("result", ""))
