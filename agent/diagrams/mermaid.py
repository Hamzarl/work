"""
agent/diagrams/mermaid.py — Generate clean, validated Mermaid diagram code.
All diagrams are designed to render correctly in GitHub Markdown / GitHub Pages.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent.detectors.stack_detector import ModuleInfo
    from agent.git import DiffContext

# Mermaid node ID safe chars only
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_]")


def _safe_id(s: str) -> str:
    return _SAFE_ID_RE.sub("_", s)


class MermaidGenerator:
    def modules_diagram(self, modules: list["ModuleInfo"]) -> str:
        """
        graph TD showing all modules, their types, and relationships.
        Groups by parent directory.
        """
        lines = ["graph TD"]
        lines.append("    classDef java fill:#f96,stroke:#333,color:#000")
        lines.append("    classDef node fill:#6af,stroke:#333,color:#000")
        lines.append("    classDef react fill:#61dafb,stroke:#333,color:#000")
        lines.append("    classDef angular fill:#dd0031,stroke:#fff,color:#fff")
        lines.append("    classDef ts fill:#3178c6,stroke:#fff,color:#fff")
        lines.append("")

        # Group by parent path
        groups: dict[str, list] = {}
        for m in modules:
            import os
            parent = os.path.dirname(m.path) if m.path != "." else "root"
            groups.setdefault(parent, []).append(m)

        subgraph_idx = 0
        for group_name, mods in groups.items():
            if len(groups) > 1:
                safe_group = _safe_id(group_name)
                lines.append(f'    subgraph SG{subgraph_idx}["{group_name}"]')
                subgraph_idx += 1

            for m in mods:
                node_id = _safe_id(m.name)
                icon = {
                    "java": "☕",
                    "react": "⚛",
                    "angular": "🅰",
                    "typescript": "🔷",
                    "node": "🟩",
                }.get(m.stack_type, "📦")
                label = f'{icon} {m.name}\\n[{m.stack_type}]\\n{m.path}'
                lines.append(f'        {node_id}["{label}"]:::{m.stack_type}')

            if len(groups) > 1:
                lines.append("    end")
            lines.append("")

        return "\n".join(lines)

    def pipeline_diagram(self, stack: str) -> str:
        """
        graph LR showing the CI pipeline steps for a given stack.
        """
        steps = _pipeline_steps(stack)
        lines = ["graph LR"]
        lines.append("    classDef success fill:#28a745,stroke:#fff,color:#fff")
        lines.append("    classDef check fill:#0366d6,stroke:#fff,color:#fff")
        lines.append("    classDef security fill:#e36209,stroke:#fff,color:#fff")
        lines.append("    classDef report fill:#6f42c1,stroke:#fff,color:#fff")
        lines.append("")

        prev_id = None
        for i, (label, cls) in enumerate(steps):
            node_id = f"S{i}"
            lines.append(f'    {node_id}["{label}"]:::{cls}')
            if prev_id is not None:
                lines.append(f"    {prev_id} --> {node_id}")
            prev_id = node_id

        return "\n".join(lines)

    def dependencies_diagram(self, diff_ctx: "DiffContext") -> str:
        """
        graph TD showing changed dependency files and their impact.
        """
        dep_files = [f for f in diff_ctx.files if f.file_type == "lock" or
                     f.path in {"pom.xml", "build.gradle", "settings.gradle"}]
        if not dep_files:
            return ""

        lines = ["graph TD"]
        lines.append("    classDef changed fill:#ffa500,stroke:#333,color:#000")
        lines.append("    classDef dep fill:#999,stroke:#333,color:#fff")
        lines.append("")
        lines.append('    ROOT["🔍 Dependency Changes"]')

        for f in dep_files[:10]:
            node_id = _safe_id(f.path.replace("/", "_"))
            net = f"+{f.additions}/-{f.deletions}"
            lines.append(f'    {node_id}["{f.path}\\n{net}"]:::changed')
            lines.append(f'    ROOT --> {node_id}')

        return "\n".join(lines)

    def sequence_diagram(self, endpoints: list[str]) -> str:
        """
        sequenceDiagram for modified API endpoints/services.
        """
        if not endpoints:
            return ""

        lines = ["sequenceDiagram"]
        lines.append("    participant Client")
        lines.append("    participant API")
        lines.append("    participant Service")
        lines.append("    participant DB")
        lines.append("")

        for ep in endpoints[:5]:
            safe_ep = ep[:40]
            lines.append(f"    Note over Client,API: {safe_ep}")
            lines.append("    Client->>+API: Request")
            lines.append("    API->>+Service: Process")
            lines.append("    Service->>+DB: Query")
            lines.append("    DB-->>-Service: Result")
            lines.append("    Service-->>-API: Response")
            lines.append("    API-->>-Client: 200 OK")
            lines.append("")

        return "\n".join(lines)


def _pipeline_steps(stack: str) -> list[tuple[str, str]]:
    common_start = [
        ("Checkout Code", "check"),
        ("Detect Stacks", "check"),
    ]
    common_end = [
        ("Gitleaks\\nSecrets Scan", "security"),
        ("OSV Scanner\\nDep Vulns", "security"),
        ("Semgrep SAST", "security"),
        ("LLM Analysis", "report"),
        ("Generate Report", "report"),
        ("Post PR Comment", "report"),
        ("Quality Gate", "success"),
        ("Slack Notify", "report"),
    ]

    stack_steps = {
        "java": [
            ("Maven/Gradle\\nCompile", "check"),
            ("Unit Tests\\n(JUnit)", "success"),
            ("Checkstyle\\n+ SpotBugs", "check"),
        ],
        "react": [
            ("npm ci", "check"),
            ("TypeScript\\ntsc --noEmit", "check"),
            ("ESLint\\n+ react-hooks", "check"),
            ("Jest Tests\\n+ Coverage", "success"),
            ("npm run build", "check"),
        ],
        "angular": [
            ("npm ci", "check"),
            ("ng lint\\n(ESLint)", "check"),
            ("tsc --noEmit", "check"),
            ("ng test\\n(Karma/Jest)", "success"),
            ("ng build --prod", "check"),
        ],
        "typescript": [
            ("npm ci", "check"),
            ("tsc --noEmit", "check"),
            ("ESLint\\n@typescript-eslint", "check"),
            ("Jest/Vitest", "success"),
        ],
        "node": [
            ("npm ci", "check"),
            ("ESLint", "check"),
            ("Jest/Mocha", "success"),
        ],
    }

    middle = stack_steps.get(stack, [("Tests", "success")])
    return common_start + middle + common_end
