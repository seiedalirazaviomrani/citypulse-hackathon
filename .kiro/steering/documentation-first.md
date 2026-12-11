---
inclusion: always
---

# Documentation first

AWS, AgentCore, and Strands Agents change often. Look up current documentation before writing or changing code. Do not rely on prior knowledge.

## MCP servers (configured in `.kiro/settings/mcp.json`)

| Topic | Server | Tools |
|---|---|---|
| AWS services, APIs, CLI | `aws-documentation` | `search_documentation`, `read_documentation` |
| Amazon Bedrock AgentCore | `bedrock-agentcore` | Use the tools the server lists |
| Strands Agents SDK | `strands-agents` | `search_docs`, `fetch_doc` |

## Rules

- Search first, then read the matching page, then write code.
- Use the server that matches the topic. For AgentCore CLI commands, check the AgentCore documentation before suggesting flags or config.
- Take imports, class names, function signatures, CLI flags, and config keys from the documentation you retrieved.
- If a lookup returns nothing relevant or a server is unavailable, say so. Do not guess. Ask the user how to proceed.
- Briefly name the documentation page you relied on when you explain a choice.
