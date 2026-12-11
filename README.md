# Fawri | فوري

<img src="AgentCoreProject/webapp/static/logo.jpg" alt="Fawri | فوري" width="320">

Family Emirates ID and residency visa renewals, built on the GovEase agent kit.

**Impact statement.** Omar Haddad sponsors his wife, his 19-year-old student son and his 6-year-old daughter. GovEase tells him about every Emirates ID (EID) and residency visa renewal at least 30 days before it expires. It gives each family member a document list that fits their own case, and it books the office and slot with the shortest drive plus wait. **Target: office visits per renewal drop from 3 to 1, with no lapsed IDs and no avoidable late fees.**

All people, ID numbers, offices, fees and requirements in this repo are synthetic demo data, not official ICP or GDRFA values.

## What the agent does

1. **Identify.** Omar uploads an EID scan. Textract reads it, and the agent matches the ID number to a family record.
2. **Follow up.** The agent lists every dependent with EID and visa state (ok, due soon, expired), most urgent first.
3. **Guide.** For each person it gives the renewal order (visa, then EID), the documents for their situation (spouse, student, minor), the fee with any late fee, and the finish date.
4. **Notify.** After Omar approves the text, the agent queues it by email and SMS through Amazon SNS. It reports the message as queued, not delivered, because SNS acceptance does not confirm delivery (see [Known limitations](#known-limitations)).
5. **Book.** The agent ranks offices by traffic-aware drive time plus waiting time, shows the route, and reserves the slot after Omar confirms.
6. **Live traffic.** From a place name (for example "Al Barsha, Dubai" or «البرشا دبي») or the phone's location, the agent reports the distance, the drive time right now, the time without traffic, the delay and the traffic level for each office.

It replies in Omar's stored language (Arabic).

## Tools and data

| Tool (Lambda behind the AgentCore Gateway) | Data and services |
|---|---|
| `identify_from_eid` | Amazon Textract, citizens table |
| `family_status`, `renewal_guidance` | citizens table, services table (the Knowledge Base document `dependents-renewal.md` is not indexed; see [Known limitations](#known-limitations)) |
| `notify_sponsor` | Amazon SNS (topic `workshop-govease-status` for email, direct publish for SMS). Returns `accepted_by_sns` per channel and `delivered: unknown`. |
| `live_route_to_office` | Amazon Location Places `Geocode` (UAE only) and Routes `CalculateRoutes` with `DepartNow` live traffic |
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

## Test the web app locally

`AgentCoreProject/webapp/` is **Fawri | فوري**, a mobile-first chat UI with Arabic (RTL) and English. A small FastAPI backend calls AgentCore Runtime with your local AWS credentials, so the browser never holds credentials.

```bash
cd AgentCoreProject
DEMO_PASSWORD=123456 uv run --with boto3 --with fastapi --with uvicorn python webapp/server.py
```

The server refuses to start without `DEMO_PASSWORD`, so the password is never stored in code. Open `http://127.0.0.1:8080/`. To test on a phone on the same Wi-Fi, add `--host 0.0.0.0` and open `http://<computer-LAN-IP>:8080/` (find the IP with `ipconfig getifaddr en0`).

### Sign in

Users sign in with their **first name** from the citizens table (case-insensitive) and the demo password `123456`.

| Username | Citizen | Role | What they can do |
|---|---|---|---|
| `omar` | CIT-03 Omar Haddad | sponsor | Family status, scan Layla's, Yusuf's and Mariam's ID, find an office, notify, live traffic |
| `layla` | CIT-11 Layla Haddad | dependent (spouse) | Own status, scan own ID, find an office, live traffic |
| `yusuf` | CIT-12 Yusuf Haddad | dependent (son, student) | Same as Layla, for himself |
| `mariam` | CIT-13 Mariam Haddad | dependent (daughter, minor) | Same as Layla, for herself |
| `aisha` | CIT-01 Aisha Rahman | citizen | Service lookups (documents, fees, timelines), live traffic |
| `david` | CIT-02 David Chen | citizen | Same as Aisha |

The role comes from the data: a person with dependents (`sponsor_id` pointing at them) is a sponsor, a person with a `sponsor_id` is a dependent, anyone else is a citizen. The UI language defaults to the user's `language` field, and the quick-action buttons follow the role.

How access is enforced:

- **Backend.** Sign-in sets an HttpOnly, SameSite=Strict session cookie. Every chat and upload needs it. The backend sends the signed-in user (citizen id, role, dependents) to the agent and ignores any identity from the browser. A user can open only their own uploads and the sample ID cards of themselves and their dependents; other documents return 403. Five failed sign-ins in a minute from one client return 429.
- **Agent.** An `AccessGuard` Strands hook (`BeforeToolCallEvent`) checks every tool call before it runs. It cancels calls whose `citizen_id`, `sponsor_id` or `application_id` belongs to someone other than the user or their dependents, and it allows `family_status` and `notify_sponsor` only for sponsors. A cancelled call appears in the proof panel with an error status. The system prompt states the same rules, so the agent usually refuses before trying.
- **Memory.** AgentCore Memory is keyed by the signed-in citizen id, so each user has their own history.

The quick-action buttons run the full workflow. The 📎 button uploads a PDF, PNG or JPG (up to 5 MB) to `uploads/` in the encrypted documents bucket.

## Prove that the agent acts

Every agent reply carries **evidence**: the tools called in that turn, their inputs, status and raw output. The runtime records each call with a Strands `AfterToolCallEvent` hook as soon as the tool finishes, so the record does not depend on the message history, which the conversation manager trims after 40 messages. Calls cancelled by `AccessGuard` appear with status `denied`. The web app shows the evidence under each reply as **🔎 Proof: tool calls**. If no tool ran, the panel says so. Long digit runs are masked before they reach the browser.

### Live traffic demo script

1. Choose **الازدحام الآن من البرشا** (Live traffic from Al Barsha). The agent calls `live_route_to_office` and lists every office with distance, minutes now, minutes without traffic, delay and traffic level, plus the check time in Dubai time.
2. Open **🔎 Proof**. The numbers in the reply match the raw tool output, which shows the Amazon Location values in seconds (`Duration`, `BestCaseDuration`, `TypicalDuration`).
3. Choose **↗ Verify in Google Maps** in the proof panel. The same trip opens in Google Maps with its own live traffic, an independent source.
4. Choose **الازدحام الآن من موقعي** (from my location) or 📍 to use the device location. The ranking changes with the origin.
5. Optional: call Amazon Location directly, outside the agent, and compare:
   ```bash
   aws geo-routes calculate-routes --origin 55.3694 25.2896 --destination 55.3250 25.2700 --depart-now \
     --travel-mode Car --traffic Usage=UseTrafficData --leg-additional-features Summary \
     --query 'Routes[0].Legs[0].VehicleLegDetails.Summary.Overview' --region us-west-2 --no-cli-pager
   ```

Recorded during the build (11 December, about 15:43 Dubai time), from the demo home in Al Qusais to Demo Center Deira:

| Source | Distance | Now | Without traffic |
|---|---|---|---|
| Agent (`live_route_to_office`, 15:42:50) | 8.1 km | 16 min | 11 min |
| Direct CLI call (15:43:49) | 7.6 km | 17 min | 12 min |

The small gap is expected: live data changes minute to minute and the router can choose a different road.

## Enable email notifications

Email reaches Omar only if his address has a confirmed subscription on the SNS topic. The workshop participant role cannot create one (`SNS:Subscribe` is denied), so someone with admin access must do steps 1 and 2.

1. In the AWS console, set the Region to **US West (Oregon) us-west-2** and open **Amazon SNS > Topics > workshop-govease-status**.
2. Choose **Create subscription**, set **Protocol** to **Email**, enter the sponsor's address, and choose **Create subscription**. CLI equivalent:
   ```bash
   aws sns subscribe --topic-arn arn:aws:sns:us-west-2:<account-id>:workshop-govease-status \
     --protocol email --notification-endpoint <address> --region us-west-2 --no-cli-pager
   ```
3. The recipient opens the **AWS Notification - Subscription Confirmation** email (check Spam) and chooses **Confirm subscription**. The link expires after 3 days.
4. Check that the subscription status is **Confirmed**, not **Pending confirmation**.
5. In the web app, choose **Notify me** and approve the text. Every message published to this topic reaches this address.

## Known limitations

These come from the workshop account's permissions or from AWS service rules, verified during the build.

| Area | Limitation | Effect | How to resolve |
|---|---|---|---|
| Email | No confirmed subscription on `workshop-govease-status`; the participant role cannot subscribe. | The topic accepts messages but delivers none. | Follow [Enable email notifications](#enable-email-notifications). |
| SMS to the UAE | AWS End User Messaging SMS requires a **registered sender ID** for the UAE (+971), and UAE long codes are inbound-only. The account may also be in the SMS sandbox (the participant role cannot check). | SNS accepted every SMS publish, and CloudWatch shows all of them failed (`NumberOfNotificationsFailed`, 0 delivered). | Register a UAE sender ID and move the account out of the SMS sandbox. Registration usually takes days. |
| Delivery status | SNS accepting a message does not mean it was delivered, and SMS delivery status logging is not enabled. | The tool returns `accepted_by_sns` and `delivered: unknown`. The agent says "queued", never "delivered". | Enable SNS delivery status logging and read the result back. |
| WhatsApp | Not built. | No WhatsApp channel. | See [What we would build next](#what-we-would-build-next). |
| Knowledge Base | New sources cannot be added to the Knowledge Base because of the workshop AWS account restrictions. The participant role cannot run `bedrock:StartIngestionJob` and has no permission to create or change data sources. | The Knowledge Base contains only the content pre-loaded by the workshop kit. `dependents-renewal.md` was uploaded to the KB bucket but is not indexed, so the Knowledge Base cannot return it. The agent does not depend on it: the EID and visa requirements, fees and timelines come from DynamoDB. | With an account that allows it, run an ingestion job on the GovEase data source, or add a new data source. |
| Offices table | The participant role cannot create DynamoDB tables. | Offices are stored in the services table as items with `record_type = "office"` and are filtered out of service lookups. | Move them to a dedicated `workshop-govease-offices` table if permitted. |
| Public hosting | The participant role has no CloudFront or API Gateway access, cannot set S3 bucket policies, and is denied Lambda function URLs. | The web app runs only locally, behind the demo sign-in. | With those permissions: private S3 + CloudFront for the page, a Lambda backend for `/api/*`, and Cognito sign-in. CloudFront is global, not in `us-west-2`. |
| Live traffic | Traffic comes from the Amazon Location Service data provider, not from Dubai RTA. Traffic level is a demo rule: light under 2 minutes of delay or up to 1.15 times the no-traffic time, moderate up to 1.5 times, heavy above. | Values are estimates and can differ from other apps by a few minutes. | Use the **Verify in Google Maps** link to cross-check. |
| Device location | Phone browsers allow geolocation only on HTTPS or `localhost`. | 📍 works on the computer at `localhost`, not on a phone at `http://<LAN-IP>`. On a phone, use the place-name button. | Serve the app over HTTPS. |
| Map | The route is shown as text, with no map. | No visual map in the app. | Add an Amazon Location map (needs an API key). |
| Sign-in | Demo sign-in: one shared, weak password (`123456`) for every user, usernames are first names, and sessions live in server memory (a restart signs everyone out). | Fine for a local demo; not safe on a network you do not trust. | Use Amazon Cognito with per-user passwords and MFA, and map each Cognito user to a citizen record. |
| Demo data | Fees, requirements, the visa-then-EID order, offices and slots are synthetic, not official ICP or GDRFA values. | Answers are illustrative. | Load official data from the service providers. |
| Appointment slots | Slots cover only the next few days from the seed date, and each booking removes one. | "Find an office" eventually returns nothing. | Re-run `scripts/seed_family.py --apply`. |
| Response time | One agent turn can chain several tool calls. | Replies take about 20 to 60 seconds. | Stream responses to the UI. |

## What we would build next

- **WhatsApp notifications** through AWS End User Messaging Social. This needs a WhatsApp Business Account, a registered sender number and approved message templates.
- **Confirmed delivery.** SNS delivery status logging, so the agent can tell Omar whether a message actually arrived.
- **Public hosting** with CloudFront, a Lambda backend and Cognito sign-in.
- **Scheduled follow-up.** A daily EventBridge Scheduler run that scans every sponsor and sends reminders without Omar opening the app.
- **Live office availability and official requirements** from the real service providers in place of the demo data.
- **A GSI on `sponsor_id`** in the citizens table in place of the scan.
- **Linked-permit status checks** so the agent starts the EID renewal automatically once the visa is approved.
