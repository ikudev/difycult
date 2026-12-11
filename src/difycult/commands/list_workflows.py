"""Discover and display workflows under the active workflows directory."""
import os
from typing import List, Optional

from rich.console import Console
from rich.table import Table

from difycult.core.config import get_workflows_dir


def discover_workflows(workflows_dir: Optional[str] = None) -> List[dict]:
    """Return sorted metadata dicts for each workflow under workflows_dir."""
    base_dir = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    if not os.path.isdir(base_dir):
        return []

    found: List[dict] = []
    for entry in sorted(os.listdir(base_dir)):
        wf_dir = os.path.join(base_dir, entry)
        if not os.path.isdir(wf_dir):
            continue
        has_template = os.path.isfile(os.path.join(wf_dir, "template.yml")) or os.path.isfile(
            os.path.join(wf_dir, "workflow.t.yml")
        )
        has_make = os.path.isfile(os.path.join(wf_dir, "make_template.py"))
        if not (has_template or has_make):
            continue

        nodes_dir = os.path.join(wf_dir, "nodes")
        code_nodes = 0
        if os.path.isdir(nodes_dir):
            code_nodes = sum(
                1
                for fname in os.listdir(nodes_dir)
                if fname.endswith(".py") and fname != "__init__.py"
            )
        has_e2e = os.path.isfile(os.path.join(wf_dir, "e2e", "testcases.json"))
        found.append(
            {
                "name": entry,
                "mode": "generated" if has_make else "studio",
                "code_nodes": code_nodes,
                "has_e2e": has_e2e,
            }
        )
    return found


def list_workflows(workflows_dir: Optional[str] = None) -> int:
    """Print discovered workflows in a formatted Rich table."""
    base_dir = os.path.abspath(workflows_dir) if workflows_dir else get_workflows_dir()
    workflows = discover_workflows(workflows_dir=base_dir)
    console = Console()

    if not workflows:
        console.print(f"No workflows found in {base_dir}")
        return 0

    table = Table(title=f"Workflows ({base_dir})")
    table.add_column("Workflow", style="cyan", no_wrap=True)
    table.add_column("Mode", style="magenta")
    table.add_column("Code Nodes", justify="right", style="green")
    table.add_column("E2E Cases", justify="center")

    for wf in workflows:
        table.add_row(
            wf["name"],
            wf["mode"],
            str(wf["code_nodes"]),
            "yes" if wf["has_e2e"] else "no",
        )

    console.print(table)
    return 0
