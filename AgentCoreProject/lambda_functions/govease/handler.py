import math
import re
from datetime import date, datetime, timedelta, timezone

import boto3
REGION = "us-west-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
textract = boto3.client("textract", region_name=REGION)
translate = boto3.client("translate", region_name=REGION)
def _p(n): return ssm.get_parameter(Name=n)["Parameter"]["Value"]
SERVICES = _p("/app/workshop/govease/services-table")
APPS = _p("/app/workshop/govease/applications-table")
DOCS_BUCKET = _p("/app/workshop/govease/documents-bucket")
CITIZENS = _p("/app/workshop/govease/citizens-table")
TOPIC_ARN = _p("/app/workshop/govease/status-topic-arn")
PRIVATE_FIELDS = {"contact", "email", "phone", "home_lat", "home_lon"}
def handler(event, context):
    # The Gateway passes "<target>___<tool>" in the client context; strip the target prefix.
    raw = context.client_context.custom["bedrockAgentCoreToolName"]
    tool = raw.split("___")[-1] if "___" in raw else raw.split("__")[-1]
    return TOOLS[tool](**event)
def _text(block, blocks):
    words = []
    for rel in block.get("Relationships", []):
        if rel["Type"] == "CHILD":
            words += [blocks[c]["Text"] for c in rel["Ids"] if blocks[c]["BlockType"] == "WORD"]
    return " ".join(words)
def _value_text(key_block, blocks):
    for rel in key_block.get("Relationships", []):
        if rel["Type"] == "VALUE":
            return _text(blocks[rel["Ids"][0]], blocks)
    return ""
def extract_document(document_key):
    r = textract.analyze_document(Document={"S3Object": {"Bucket": DOCS_BUCKET, "Name": document_key}}, FeatureTypes=["FORMS"])
    blocks = {b["Id"]: b for b in r.get("Blocks", [])}
    fields = {}
    for b in r.get("Blocks", []):
        if b["BlockType"] == "KEY_VALUE_SET" and "KEY" in b.get("EntityTypes", []):
            key = _text(b, blocks)
            if key:
                fields[key] = _value_text(b, blocks)
    return {"document_key": document_key, "fields": fields}
def _services():
    return [r for r in ddb.Table(SERVICES).scan().get("Items", []) if r.get("record_type") != "office"]


def _offices() -> list[dict]:
    return [r for r in ddb.Table(SERVICES).scan().get("Items", []) if r.get("record_type") == "office"]
def lookup_service(service_type):
    q = str(service_type).strip().lower()
    rows = _services()
    for r in rows:
        name = r.get("name", "").lower()
        if q == r["service_id"].lower() or (q and (q in name or name in q)):
            return r
    return {"error": "not found", "available_services": [{"service_id": r["service_id"], "name": r.get("name")} for r in rows]}
def submit_application(service_type, form_data, citizen_id):
    svc = lookup_service(service_type)
    sid = svc.get("service_id", service_type)
    aid = f"APP-{citizen_id}-{sid}"
    ddb.Table(APPS).put_item(Item={"application_id": aid, "citizen_id": citizen_id, "service_id": sid, "status": "SUBMITTED"})
    return {"application_id": aid, "service_id": sid, "timeline_days": svc.get("timeline_days")}
def check_status(application_id):
    return ddb.Table(APPS).get_item(Key={"application_id": application_id}).get("Item", {"error": "not found"})
def translate_text(text, target_language):
    r = translate.translate_text(Text=text, SourceLanguageCode="auto", TargetLanguageCode=target_language)
    return {"translated_text": r["TranslatedText"], "source_language": r["SourceLanguageCode"], "target_language": r["TargetLanguageCode"]}
# ---- Family renewal tools ----
DUE_SOON_DAYS = 60  # demo threshold: warn the sponsor this many days before expiry


def _num(value: str) -> str:
    """Digits only, so '784-1985-...' and '784198...' compare equal."""
    return re.sub(r"\D", "", str(value))


def _days_left(iso_date: str) -> int:
    return (date.fromisoformat(iso_date) - date.today()).days


def _state(days: int) -> str:
    return "expired" if days < 0 else "due_soon" if days <= DUE_SOON_DAYS else "ok"


def _citizen(citizen_id: str) -> dict:
    return ddb.Table(CITIZENS).get_item(Key={"citizen_id": citizen_id}).get("Item", {})


def _dependents(sponsor_id: str) -> list[dict]:
    # Small demo table, so a scan is fine. A GSI on sponsor_id would replace it at scale.
    items = ddb.Table(CITIZENS).scan().get("Items", [])
    return [i for i in items if i.get("sponsor_id") == sponsor_id]


def _person_status(p: dict) -> dict:
    eid, visa = _days_left(p["eid_expiry"]), _days_left(p["visa_expiry"])
    return {"citizen_id": p["citizen_id"], "name": p["name"], "relation": p.get("relation"),
            "situation": sorted(p.get("situation", [])),
            "eid": {"expires": p["eid_expiry"], "days_left": eid, "state": _state(eid)},
            "visa": {"expires": p["visa_expiry"], "days_left": visa, "state": _state(visa)}}


def family_status(sponsor_id: str) -> dict:
    """Every dependent's EID and visa state, most urgent first."""
    people = [_person_status(p) for p in _dependents(sponsor_id)]
    people.sort(key=lambda s: min(s["eid"]["days_left"], s["visa"]["days_left"]))
    sponsor = _citizen(sponsor_id)
    return {"sponsor": sponsor.get("name"), "language": sponsor.get("language"), "dependents": people}


def identify_from_eid(document_key: str) -> dict:
    """Read an Emirates ID scan and match its number to a family record. Never logs field values."""
    fields = extract_document(document_key)["fields"]
    pick = lambda label: next((v for k, v in fields.items() if label in k.lower()), "")
    number = _num(pick("id number"))
    match = next((c for c in ddb.Table(CITIZENS).scan().get("Items", [])
                  if number and _num(c.get("eid_number", "")) == number), None)
    if not match:
        return {"found": False, "reason": "No family record matches this EID number."}
    try:
        card_expiry = datetime.strptime(pick("expiry"), "%d %B %Y").date().isoformat()
    except ValueError:
        card_expiry = None
    return {"found": True, "eid_last4": number[-4:], "card_expiry": card_expiry,
            "matches_record": card_expiry == match["eid_expiry"],
            "person": _person_status(match), "sponsor_id": match.get("sponsor_id")}


def renewal_guidance(citizen_id: str) -> dict:
    """Person-specific steps, order, total fee, and finish date for what is due or expired."""
    p = _citizen(citizen_id)
    status = _person_status(p)
    # Demo ordering rule: renew the visa first, then the Emirates ID.
    wanted = [("visa", "SVC-VISA-RENEW"), ("eid", "SVC-EID-RENEW")]
    steps, total, day = [], 0, date.today()
    for key, sid in wanted:
        if status[key]["state"] == "ok":
            continue
        svc = lookup_service(sid)
        late = int(svc["late_fee"]) if status[key]["state"] == "expired" else 0
        extras = [svc["extra_documents"][s] for s in p.get("situation", []) if s in svc.get("extra_documents", {})]
        day += timedelta(days=int(svc["timeline_days"]))
        fee = int(svc["fee"]) + late
        total += fee
        steps.append({"service_id": sid, "name": svc["name"],
                      "documents": [d.strip() for d in svc["required_documents"].split(",")] + extras,
                      "fee": int(svc["fee"]), "late_fee": late, "subtotal": fee,
                      "timeline_days": int(svc["timeline_days"]), "ready_by": day.isoformat()})
    return {"person": status, "steps": steps, "total_fee": total,
            "finish_date": day.isoformat() if steps else None,
            "note": "Demo fees and requirements, not official values."}


def notify_sponsor(sponsor_id: str, subject: str, message: str) -> dict:
    """Send email (via the SNS topic) and SMS (direct SNS publish). One channel failing does not block the other."""
    # Guard: personal ID numbers must not leave the system in a notification.
    if re.search(r"\d[\d\- ]{12,}\d", message):
        return {"sent": False, "error": "Message appears to contain an ID number. Remove it and retry."}
    sponsor = _citizen(sponsor_id)
    sns = boto3.client("sns", region_name=REGION)
    result = {}
    for channel, send in {
        "email": lambda: sns.publish(TopicArn=TOPIC_ARN, Subject=subject[:100], Message=message),
        "sms": lambda: sns.publish(PhoneNumber=sponsor["phone"], Message=f"{subject}: {message}"[:600],
                                   MessageAttributes={"AWS.SNS.SMS.SMSType": {"DataType": "String", "StringValue": "Transactional"}}),
    }.items():
        try:
            send()
            result[channel] = "accepted_by_sns"
        except Exception as exc:  # report the error class only, never message content
            result[channel] = f"failed: {type(exc).__name__}"
    # SNS accepting a message is not delivery: email needs a confirmed topic subscription,
    # and UAE SMS needs a registered sender ID. Say so, so the agent never claims delivery.
    return {"accepted": any(v == "accepted_by_sns" for v in result.values()), "delivered": "unknown",
            "channels": result,
            "note": "Accepted by Amazon SNS only. Delivery is not confirmed. Tell the sponsor it was queued, not received."}


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line distance, used only to shortlist offices before the routing call."""
    (lo1, la1), (lo2, la2) = a, b
    h = math.sin(math.radians(la2 - la1) / 2) ** 2 + math.cos(math.radians(la1)) * math.cos(math.radians(la2)) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def _drive(origin: tuple[float, float], dest: tuple[float, float], arrive_by: str, language: str) -> dict:
    """Traffic-aware drive for one slot: Amazon Location Routes, arriving by the slot time."""
    routes = boto3.client("geo-routes", region_name=REGION)  # created lazily: older SDKs lack this client
    r = routes.calculate_routes(Origin=list(origin), Destination=list(dest), ArrivalTime=arrive_by,
                                TravelMode="Car", TravelStepType="Default", Languages=[language],
                                LegAdditionalFeatures=["TravelStepInstructions", "Summary"],
                                Traffic={"Usage": "UseTrafficData"})["Routes"][0]
    leg = r["Legs"][0]["VehicleLegDetails"]
    steps = [s.get("Instruction") for s in leg.get("TravelSteps", []) if s.get("Instruction")][:6]
    summary = r["Summary"]
    return {"minutes": round(summary["Duration"] / 60), "km": round(summary["Distance"] / 1000, 1), "steps": steps}


def find_best_office(citizen_id: str, service_id: str, earliest_date: str) -> dict:
    """Rank offices by drive time at the slot (with traffic) plus the wait for that slot."""
    person = _citizen(citizen_id)
    home = _citizen(person.get("sponsor_id", citizen_id))
    origin = (float(home["home_lon"]), float(home["home_lat"]))
    offices = [o for o in _offices() if service_id in o.get("services", set())]
    offices.sort(key=lambda o: _km(origin, (float(o["lon"]), float(o["lat"]))))
    options = []
    for o in offices[:3]:  # shortlist by distance, then let traffic decide
        free = sorted(s for s in o.get("slots", set()) if s[:10] >= earliest_date)[:3]
        for slot in free:
            d = _drive(origin, (float(o["lon"]), float(o["lat"])), slot, home.get("language", "en"))
            wait_days = (datetime.fromisoformat(slot).date() - date.today()).days
            # Each day of waiting costs like 2 hours of driving. Tunable demo weight.
            options.append({"office_id": o["service_id"], "office": o["name"], "slot": slot,
                            "drive_minutes": d["minutes"], "distance_km": d["km"], "route": d["steps"],
                            "wait_days": wait_days, "score": d["minutes"] + 120 * wait_days})
    options.sort(key=lambda x: x["score"])
    # One option per office, so alternatives are real choices rather than other times at the same place.
    seen, ranked = set(), []
    for o in options:
        if o["office_id"] not in seen:
            seen.add(o["office_id"]); ranked.append(o)
    return {"best": ranked[0] if ranked else None, "alternatives": ranked[1:3]}


def _origin(origin: str) -> dict:
    """'lon,lat' from the phone's GPS, or a place name resolved by Amazon Location Places (UAE only)."""
    parts = [p.strip() for p in str(origin).split(",")]
    if len(parts) == 2 and all(re.fullmatch(r"-?\d+(\.\d+)?", p) for p in parts):
        return {"position": [float(parts[0]), float(parts[1])], "label": "current device location"}
    places = boto3.client("geo-places", region_name=REGION)
    hits = places.geocode(QueryText=origin, Filter={"IncludeCountries": ["ARE"]}, MaxResults=1)["ResultItems"]
    if not hits:
        return {}
    return {"position": hits[0]["Position"], "label": hits[0].get("Title", origin)}


def _traffic_level(now_s: int, free_s: int) -> str:
    # Ratio of live duration to free-flow duration. Thresholds are a simple demo rule;
    # delays under 2 minutes count as light so short trips are not over-reported.
    ratio = now_s / free_s if free_s else 1
    if now_s - free_s < 120 or ratio <= 1.15:
        return "light"
    return "moderate" if ratio <= 1.5 else "heavy"


def live_route_to_office(origin: str, office_id: str = "") -> dict:
    """Live-traffic drive from an origin to one office, or to every office when office_id is empty."""
    start = _origin(origin)
    if not start:
        return {"error": "Origin not found in the UAE. Try a district name such as 'Al Barsha, Dubai'."}
    routes = boto3.client("geo-routes", region_name=REGION)
    offices = [o for o in _offices() if not office_id or o["service_id"] == office_id]
    checked_at = datetime.now(timezone(timedelta(hours=4))).isoformat(timespec="seconds")
    results = []
    for o in offices:
        dest = [float(o["lon"]), float(o["lat"])]
        # DepartNow makes Amazon Location use live traffic and closures, not only historical patterns.
        r = routes.calculate_routes(Origin=start["position"], Destination=dest, DepartNow=True, TravelMode="Car",
                                    Traffic={"Usage": "UseTrafficData"},
                                    LegAdditionalFeatures=["Summary", "TypicalDuration", "Incidents"])["Routes"][0]
        leg = r["Legs"][0]["VehicleLegDetails"]
        ov = leg["Summary"]["Overview"]
        now_s, free_s, typ_s = ov["Duration"], ov.get("BestCaseDuration", ov["Duration"]), ov.get("TypicalDuration", ov["Duration"])
        results.append({
            "office_id": o["service_id"], "office": o["name"], "distance_km": round(ov["Distance"] / 1000, 1),
            "minutes_now": round(now_s / 60), "minutes_no_traffic": round(free_s / 60), "minutes_typical": round(typ_s / 60),
            "delay_minutes": round((now_s - free_s) / 60), "traffic_level": _traffic_level(now_s, free_s),
            "vs_usual": "heavier than usual" if now_s > typ_s * 1.15 else "lighter than usual" if now_s < typ_s * 0.85 else "as usual",
            "incidents": [i.get("Type") for i in leg.get("Incidents", [])],
            # Independent cross-check: the same trip in Google Maps, which shows its own live traffic.
            "verify_url": "https://www.google.com/maps/dir/?api=1&travelmode=driving"
                          f"&origin={start['position'][1]},{start['position'][0]}&destination={dest[1]},{dest[0]}",
            "raw_seconds": {"Duration": now_s, "BestCaseDuration": free_s, "TypicalDuration": typ_s},
        })
    results.sort(key=lambda x: x["minutes_now"])
    return {"origin": start["label"], "checked_at_dubai": checked_at, "source": "Amazon Location Service Routes, DepartNow live traffic",
            "routes": results}


def book_appointment(office_id: str, slot: str, citizen_id: str, service_id: str) -> dict:
    """Reserve a slot. The condition makes the booking fail if someone else took it."""
    try:
        ddb.Table(SERVICES).update_item(
            Key={"service_id": office_id}, UpdateExpression="DELETE slots :s",
            ConditionExpression="contains(slots, :v)",
            ExpressionAttributeValues={":s": {slot}, ":v": slot})
    except ddb.meta.client.exceptions.ConditionalCheckFailedException:
        return {"confirmed": False, "error": "Slot no longer available."}
    return {"confirmed": True, "office_id": office_id, "slot": slot, "citizen_id": citizen_id, "service_id": service_id}


# ---- Merged from the other deployment of this Lambda (get_citizen_profile) ----
def _public(item):
    """Drop contact details and mask ID numbers before anything reaches the model."""
    out = {k: v for k, v in item.items() if k not in PRIVATE_FIELDS}
    if out.get("eid_number"):
        out["eid_number"] = "****" + str(out["eid_number"])[-4:]
    return out


def _all_citizens():
    t = ddb.Table(CITIZENS)
    r = t.scan()
    items = r.get("Items", [])
    while "LastEvaluatedKey" in r:
        r = t.scan(ExclusiveStartKey=r["LastEvaluatedKey"])
        items += r.get("Items", [])
    return items


def get_citizen_profile(citizen_id):
    rows = _all_citizens()
    me = next((r for r in rows if r.get("citizen_id") == citizen_id), None)
    if not me:
        return {"error": "citizen not found", "citizen_id": citizen_id}
    deps = [_public(r) for r in rows if r.get("sponsor_id") == citizen_id]
    return {"citizen": _public(me), "dependents": deps}


TOOLS = {"extract_document": extract_document, "lookup_service": lookup_service,
         "submit_application": submit_application, "check_status": check_status,
         "book_appointment": book_appointment, "translate_text": translate_text,
         "identify_from_eid": identify_from_eid, "family_status": family_status,
         "renewal_guidance": renewal_guidance, "notify_sponsor": notify_sponsor,
         "find_best_office": find_best_office, "live_route_to_office": live_route_to_office,
         "get_citizen_profile": get_citizen_profile}
