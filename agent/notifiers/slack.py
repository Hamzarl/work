"""
agent/notifiers/slack.py — Slack Incoming Webhook notification.
Sends a structured message with scores, gate status, and links.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import requests

if TYPE_CHECKING:
    from agent.config import Config

logger = logging.getLogger(__name__)


def _score_emoji(score: int) -> str:
    if score >= 80:
        return ":large_green_circle:"
    elif score >= 60:
        return ":large_yellow_circle:"
    return ":red_circle:"


def _gate_emoji(gate: str) -> str:
    return ":white_check_mark:" if gate == "PASS" else ":x:"


class SlackNotifier:
    def __init__(self, webhook_url: str) -> None:
        self.webhook_url = webhook_url

    def notify(
        self,
        module_name: str,
        stack: str,
        scores: dict,
        security_results: list[dict],
        run_url: str,
        pr_number: Optional[str],
        repo: str,
        config: "Config",
    ) -> None:
        notify_on = config.get("notifications.slack.notify_on", ["fail", "pass"])
        mention = config.get("notifications.slack.mention_on_fail", "")

        q = scores.get("quality", 0)
        s = scores.get("security", 0)
        t = scores.get("tests", 0)
        overall = scores.get("overall", 0)

        # Determine gate status
        thresholds = config.thresholds
        secret_count = sum(r.get("secret_count", 0) for r in security_results)
        critical_vulns = sum(r.get("critical_count", 0) for r in security_results)
        gate_fails = []
        if secret_count > 0 and thresholds.get("fail_on_secrets"):
            gate_fails.append(f"{secret_count} secret(s) detected")
        if critical_vulns > 0 and thresholds.get("fail_on_critical_vulns"):
            gate_fails.append(f"{critical_vulns} CRITICAL CVE(s)")
        if overall < thresholds.get("min_overall_score", 65):
            gate_fails.append(f"Score {overall} < {thresholds.get('min_overall_score', 65)}")

        gate_status = "FAIL" if gate_fails else "PASS"

        # Check if we should notify
        if gate_status == "PASS" and "pass" not in notify_on and "all" not in notify_on:
            logger.info("Skipping Slack notification (gate=PASS, notify_on=%s)", notify_on)
            return
        if gate_status == "FAIL" and "fail" not in notify_on and "all" not in notify_on:
            logger.info("Skipping Slack notification (gate=FAIL, notify_on=%s)", notify_on)
            return

        # Build title
        context = f"PR #{pr_number}" if pr_number else "push"
        title = f"AI Code Review — `{module_name}` [{stack}] — {context}"

        # Build mention text
        mention_text = ""
        if gate_status == "FAIL" and mention:
            mention_text = f"{mention} Quality Gate FAILED!\n"

        # Color
        color = "#28a745" if gate_status == "PASS" else "#dc3545"

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{_gate_emoji(gate_status)} AI Code Review: {module_name}",
                    "emoji": True,
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*Repository:* `{repo}` | *Context:* {context} | *Stack:* `{stack}`\n"
                        f"*Quality Gate:* {_gate_emoji(gate_status)} `{gate_status}`"
                    ),
                },
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Quality*\n{_score_emoji(q)} {q}/100"},
                    {"type": "mrkdwn", "text": f"*Security*\n{_score_emoji(s)} {s}/100"},
                    {"type": "mrkdwn", "text": f"*Tests*\n{_score_emoji(t)} {t}/100"},
                    {"type": "mrkdwn", "text": f"*Overall*\n{_score_emoji(overall)} {overall}/100"},
                ],
            },
        ]

        # Gate failures
        if gate_fails:
            fail_text = "\n".join(f"• {f}" for f in gate_fails)
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":warning: *Gate Violations:*\n{fail_text}",
                },
            })

        # Security highlights
        high_vulns = sum(r.get("high_count", 0) for r in security_results)
        if secret_count > 0 or critical_vulns > 0 or high_vulns > 0:
            sec_text = []
            if secret_count:
                sec_text.append(f":rotating_light: {secret_count} secret(s) detected")
            if critical_vulns:
                sec_text.append(f":red_circle: {critical_vulns} CRITICAL CVE(s)")
            if high_vulns:
                sec_text.append(f":large_orange_circle: {high_vulns} HIGH CVE(s)")
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Security:* " + " | ".join(sec_text),
                },
            })

        # Action buttons
        actions: list[dict] = []
        if run_url:
            actions.append({
                "type": "button",
                "text": {"type": "plain_text", "text": "View Workflow Run"},
                "url": run_url,
                "style": "primary" if gate_status == "PASS" else "danger",
            })
        if pr_number and repo:
            pr_url = f"https://github.com/{repo}/pull/{pr_number}"
            actions.append({
                "type": "button",
                "text": {"type": "plain_text", "text": f"View PR #{pr_number}"},
                "url": pr_url,
            })

        if actions:
            blocks.append({"type": "actions", "elements": actions})

        payload = {
            "text": mention_text + f"{_gate_emoji(gate_status)} AI Code Review: `{module_name}` — Gate: {gate_status} | Overall: {overall}/100",
            "blocks": blocks,
            "attachments": [{"color": color, "fallback": title}],
        }

        self._send(payload)

    def _send(self, payload: dict) -> None:
        try:
            resp = requests.post(
                self.webhook_url,
                json=payload,
                timeout=15,
            )
            if resp.status_code == 200:
                logger.info("Slack notification sent successfully")
            else:
                logger.warning("Slack returned %d: %s", resp.status_code, resp.text[:200])
        except Exception as exc:
            logger.error("Failed to send Slack notification: %s", exc)
