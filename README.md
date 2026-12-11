# GovEase Family Renewals

**Impact statement.** Omar Haddad sponsors his wife, his 19-year-old student son and his 6-year-old daughter. GovEase tells him about every Emirates ID (EID) and residency visa renewal at least 30 days before it expires. It gives each family member a document list that fits their own case, and it books the office and slot with the shortest drive plus wait. **Target: office visits per renewal drop from 3 to 1, with no lapsed IDs and no avoidable late fees.**

All people, ID numbers, offices, fees and requirements in this repo are synthetic demo data, not official ICP or GDRFA values.

## What the agent does

1. **Identify.** Omar uploads an EID scan. Textract reads it, and the agent matches the ID number to a family record.
2. **Follow up.** The agent lists every dependent with EID and visa state (ok, due soon, expired), most urgent first.
3. **Guide.** For each person it gives the renewal order (visa, then EID), the documents for their situation (spouse, student, minor), the fee with any late fee, and the finish date.
4. **Notify.** After Omar approves the text, the agent sends it by email and SMS.
5. **Book.** The agent ranks offices by traffic-aware drive time plus waiting time, shows the route, and reserves the slot after Omar confirms.

It replies in Omar's stored language (Arabic).

## Tools and data

| Tool (Lambda behind the AgentCore Gateway) | Data and services |
|---|---|
| `identify_from_eid` | Amazon Textract, citizens table |
| `family_status`, `renewal_guidance` | citizens table, services table, Knowledge Base document `dependents-renewal.md` |
| `notify_sponsor` | Amazon SNS (topic for email, direct publish for SMS) |
| `find_best_office`, `book_appointment` | office records in the services table, Amazon Location Service Routes |
| `extract_document`, `lookup_service`, `submit_application`, `check_status`, `translate_text` | existing kit tools |

Memory uses AgentCore Memory for sponsor preferences. Model: `us.anthropic.claude-sonnet-5-5` in `us-west-2`.

## Architecture

```mermaid
flowchart LR
  Omar[Omar, web UI] --> RT[AgentCore Runtime: Strands agent]
  RT <--> MEM[AgentCore Memory]
  RT --> GW[AgentCore Gateway]
  GW --> L[Lambda: govease tools]
  L --> TX[Textract] & DDB[(DynamoDB: citizens, services + offices)] & SNS[SNS: email, SMS] & LOC[Location Routes]
  RT --> KB[Bedrock Knowledge Base]
  TX --- S3[(S3 documents, encrypted)]
```

## Privacy

The documents bucket blocks public access and enforces server-side encryption. Extracted ID numbers are never written to logs or traces, and `notify_sponsor` rejects messages that contain an ID number.

## Seed the demo data

`AgentCoreProject/scripts/seed_family.py` writes the family, the two renewal services, four offices with appointment slots, and three sample Emirates ID PDFs. It prints a dry run unless you pass `--apply`.

## What we would build next

- **WhatsApp notifications** through AWS End User Messaging Social. This needs a WhatsApp Business Account, a registered sender number and approved message templates.
- **Scheduled follow-up.** A daily EventBridge Scheduler run that scans every sponsor and sends reminders without Omar opening the app.
- **Live office availability and official requirements** from the real service providers in place of the demo data.
- **A GSI on `sponsor_id`** in the citizens table in place of the scan.
- **Linked-permit status checks** so the agent starts the EID renewal automatically once the visa is approved.
