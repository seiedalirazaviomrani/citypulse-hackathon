---
inclusion: always
---

# AWS conventions

## Region

- All AWS operations target `us-west-2`. This covers the AWS CLI, the AgentCore CLI, boto3 clients, and Strands model or service configuration.
- Set the region explicitly. Do not rely on the default profile or environment.
  - CLI: pass `--region us-west-2`.
  - boto3: pass `region_name="us-west-2"`.
- If a service or feature is not available in `us-west-2`, tell the user. Do not switch regions silently.

## AWS CLI

- Include `--no-cli-pager` in every AWS CLI command you write or run.

```bash
aws sts get-caller-identity --region us-west-2 --no-cli-pager
```

## Safety

- Ask before running commands that create, change, or delete AWS resources, or that deploy to AgentCore.
- Never put credentials, keys, or tokens in code, config, or logs.
