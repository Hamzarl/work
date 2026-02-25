# Slack Message Sample

> This is what the Slack message looks like when the quality gate FAILS.
> The message uses Block Kit for rich formatting.

---

## Example: Gate FAIL (with @oncall mention)

```
@oncall Quality Gate FAILED!

❌ AI Code Review: backend-api
Repository: myorg/myrepo | Context: PR #42 | Stack: java
Quality Gate: ❌ FAIL

Quality          Security         Tests            Overall
🔴 71/100        🔴 35/100        🟡 60/100        🔴 55/100

⚠️ Gate Violations:
• 1 secret(s) detected
• Score 55 < 65

🔐 Security:
:rotating_light: 1 secret(s) detected | :large_orange_circle: 1 HIGH CVE(s)

[View Workflow Run ❌]  [View PR #42]
```

---

## Example: Gate PASS

```
✅ AI Code Review: frontend-app
Repository: myorg/myrepo | Context: PR #43 | Stack: react
Quality Gate: ✅ PASS

Quality          Security         Tests            Overall
🟢 88/100        🟢 91/100        🟢 85/100        🟢 89/100

[View Workflow Run ✅]  [View PR #43]
```

---

## JSON Payload Structure (for reference)

```json
{
  "text": "✅ AI Code Review: `frontend-app` — Gate: PASS | Overall: 89/100",
  "blocks": [
    {
      "type": "header",
      "text": {
        "type": "plain_text",
        "text": ":white_check_mark: AI Code Review: frontend-app",
        "emoji": true
      }
    },
    {
      "type": "section",
      "text": {
        "type": "mrkdwn",
        "text": "*Repository:* `myorg/myrepo` | *Context:* PR #43 | *Stack:* `react`\n*Quality Gate:* :white_check_mark: `PASS`"
      }
    },
    {
      "type": "section",
      "fields": [
        { "type": "mrkdwn", "text": "*Quality*\n:large_green_circle: 88/100" },
        { "type": "mrkdwn", "text": "*Security*\n:large_green_circle: 91/100" },
        { "type": "mrkdwn", "text": "*Tests*\n:large_green_circle: 85/100" },
        { "type": "mrkdwn", "text": "*Overall*\n:large_green_circle: 89/100" }
      ]
    },
    {
      "type": "actions",
      "elements": [
        {
          "type": "button",
          "text": { "type": "plain_text", "text": "View Workflow Run" },
          "url": "https://github.com/myorg/myrepo/actions/runs/12345678",
          "style": "primary"
        },
        {
          "type": "button",
          "text": { "type": "plain_text", "text": "View PR #43" },
          "url": "https://github.com/myorg/myrepo/pull/43"
        }
      ]
    }
  ],
  "attachments": [{ "color": "#28a745", "fallback": "AI Code Review: frontend-app" }]
}
```

---

## Configuration

Slack notifications are configured in `ai-review.config.yml`:

```yaml
notifications:
  slack:
    enabled: true
    # Webhook URL from secret SLACK_WEBHOOK_URL
    notify_on: ["fail", "pass"]     # or ["fail"] for failures only
    mention_on_fail: "@oncall"      # Slack user/group to mention on FAIL
    include_diff_summary: true
```

To create a Slack Incoming Webhook:
1. Go to [Slack API](https://api.slack.com/apps) → Create App → Incoming Webhooks
2. Activate and add webhook to your channel
3. Copy the webhook URL
4. Add to GitHub Secrets as `SLACK_WEBHOOK_URL`
