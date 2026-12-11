"""Seed the Omar family demo data. All people, numbers, offices, and fees are synthetic.

Usage (dry run prints only; --apply writes to AWS in us-west-2):
    uv run --with boto3 --with fpdf2 python scripts/seed_family.py --email you@example.com --phone +9715XXXXXXXX [--apply]
"""
import argparse
import io
from datetime import date, datetime, timedelta, timezone

import boto3

REGION = "us-west-2"
TODAY = date.today()
DUBAI = timezone(timedelta(hours=4))
SPONSOR_ID = "CIT-03"


def iso(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


def family(email: str, phone: str) -> list[dict]:
    """Omar (sponsor) plus three dependents with different renewal situations."""
    # Home coordinates are [lon, lat] inputs for routing; stored as strings to avoid float types in DynamoDB.
    home = {"home_lon": "55.3694", "home_lat": "25.2896"}
    return [
        {"citizen_id": SPONSOR_ID, "name": "Omar Haddad", "language": "ar", "role": "sponsor",
         "contact": email, "email": email, "phone": phone, **home},
        {"citizen_id": "CIT-11", "name": "Layla Haddad", "language": "ar", "sponsor_id": SPONSOR_ID,
         "relation": "spouse", "situation": ["spouse"], "eid_number": "784198511111111",
         "eid_expiry": iso(20), "visa_expiry": iso(120), "date_of_birth": "1985-03-14"},
        {"citizen_id": "CIT-12", "name": "Yusuf Haddad", "language": "ar", "sponsor_id": SPONSOR_ID,
         "relation": "son", "situation": ["student", "adult_dependent"], "eid_number": "784200622222222",
         "eid_expiry": iso(45), "visa_expiry": iso(45), "date_of_birth": "2006-09-02"},
        {"citizen_id": "CIT-13", "name": "Mariam Haddad", "language": "ar", "sponsor_id": SPONSOR_ID,
         "relation": "daughter", "situation": ["minor"], "eid_number": "784201933333333",
         "eid_expiry": iso(-10), "visa_expiry": iso(200), "date_of_birth": "2019-06-21"},
    ]


# Demo requirements and fees. Not official ICP/GDRFA values.
SERVICES = [
    {"service_id": "SVC-VISA-RENEW", "name": "Residency visa renewal", "department": "Immigration (demo)",
     "required_documents": "passport_copy, current_visa, valid_eid, medical_insurance",
     "fee": "350", "late_fee": "50", "timeline_days": "5",
     "extra_documents": {"spouse": "marriage_certificate", "student": "university_enrolment_certificate",
                         "minor": "birth_certificate, guardian_present"}},
    {"service_id": "SVC-EID-RENEW", "name": "Emirates ID renewal", "department": "Identity (demo)",
     "required_documents": "expiring_eid, passport_copy, passport_photo",
     "fee": "170", "late_fee": "20", "timeline_days": "3",
     "extra_documents": {"minor": "guardian_present"}},
]

OFFICES = [  # name, lon, lat, first free day offset (nearest office is booked out longest)
    ("Demo Center Al Qusais", "55.3790", "25.2780", 4),
    ("Demo Center Deira", "55.3250", "25.2700", 1),
    ("Demo Center Business Bay", "55.2631", "25.1851", 0),
    ("Demo Center Al Barsha", "55.2006", "25.1131", 0),
]


def slots(first_day: int) -> set[str]:
    out = set()
    for d in range(first_day, first_day + 5):
        day = TODAY + timedelta(days=d)
        for hour in (9, 11, 14):
            out.add(datetime(day.year, day.month, day.day, hour, tzinfo=DUBAI).isoformat())
    return out


def eid_pdf(person: dict) -> bytes:
    """Key: value layout so Textract FORMS reads it like the existing sample ID."""
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 12, "SAMPLE Emirates ID (synthetic)", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=13)
    dob = datetime.fromisoformat(person["date_of_birth"]).strftime("%d %B %Y")
    exp = datetime.fromisoformat(person["eid_expiry"]).strftime("%d %B %Y")
    n = person["eid_number"]
    for k, v in [("Full Name", person["name"]), ("ID Number", f"{n[:3]}-{n[3:7]}-{n[7:14]}-{n[14]}"),
                 ("Date of Birth", dob), ("Nationality", "Demo"), ("Expiry Date", exp)]:
        pdf.cell(0, 10, f"{k}: {v}", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--phone", required=True, help="E.164, e.g. +9715XXXXXXXX")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    people = family(a.email, a.phone)
    if not a.apply:
        for p in people:
            print({k: v for k, v in p.items() if k not in ("email", "phone", "contact", "eid_number")})
        print("Dry run. Re-run with --apply to write.")
        return
    ssm = boto3.client("ssm", region_name=REGION)
    ddb = boto3.resource("dynamodb", region_name=REGION)
    s3 = boto3.client("s3", region_name=REGION)
    p = lambda n: ssm.get_parameter(Name=f"/app/workshop/govease/{n}")["Parameter"]["Value"]
    for item in people:
        ddb.Table(p("citizens-table")).put_item(Item=item)
    for item in SERVICES:
        ddb.Table(p("services-table")).put_item(Item=item)
    # Offices share the services table (the role cannot create tables); record_type keeps them separate.
    for i, (name, lon, lat, first) in enumerate(OFFICES, 1):
        ddb.Table(p("services-table")).put_item(Item={
            "service_id": f"OFFICE-{i}", "record_type": "office", "name": name, "lon": lon, "lat": lat,
            "services": {"SVC-VISA-RENEW", "SVC-EID-RENEW"}, "slots": slots(first)})
    bucket = p("documents-bucket")
    for person in people[1:]:
        key = f"samples/emirates-id-{person['name'].split()[0].lower()}.pdf"
        # SSE-S3 keeps the bucket's encryption requirement.
        s3.put_object(Bucket=bucket, Key=key, Body=eid_pdf(person), ServerSideEncryption="AES256")
        print("uploaded", key)
    print("Seed applied.")


if __name__ == "__main__":
    main()
