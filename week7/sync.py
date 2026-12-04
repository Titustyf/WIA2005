#!/usr/bin/env python3

import os
import re
import sys
import ast
import json
import time
import random
import hashlib
import argparse
from collections import Counter, defaultdict
from urllib.parse import urljoin

import requests


# --------------------------------------------------
# Configuration
# --------------------------------------------------

BASE_URL = os.getenv("LAB_API_URL", "http://api:8000").rstrip("/")
USERNAME = os.getenv("LAB_USERNAME")
PASSWORD = os.getenv("LAB_PASSWORD")

MAX_ATTEMPTS = 6
TIMEOUT = 10

session = requests.Session()
token = None


# --------------------------------------------------
# Read the simple YAML format used by intent.yaml
# No external YAML package is required.
# --------------------------------------------------

def parse_scalar(value):
    value = value.strip()

    if value.startswith(("'", '"')):
        return ast.literal_eval(value)

    if value.lower() in ("null", "none", "~"):
        return None

    if value.lower() == "true":
        return True

    if value.lower() == "false":
        return False

    if re.fullmatch(r"-?\d+", value):
        return int(value)

    return value


def parse_mapping(line):
    content = line.strip()

    if not (content.startswith("{") and content.endswith("}")):
        raise ValueError(f"Invalid YAML mapping: {line}")

    content = content[1:-1]
    result = {}

    # This parser supports the simple inline mappings in the lab template.
    for part in content.split(","):
        if ":" not in part:
            raise ValueError(f"Invalid YAML field: {part}")

        key, value = part.split(":", 1)
        result[key.strip()] = parse_scalar(value)

    return result


def load_intent(filename):
    student_id = None
    section = None
    data = {"vlans": [], "acl": []}

    with open(filename, "r", encoding="utf-8") as file:
        for raw_line in file:
            line = raw_line.split("#", 1)[0].strip()

            if not line:
                continue

            if line.startswith("student_id_last4:"):
                student_id = parse_scalar(
                    line.split(":", 1)[1]
                )
                continue

            if line in ("vlans:", "acl:"):
                section = line[:-1]
                continue

            if line.startswith("-"):
                if section not in data:
                    raise ValueError(f"Unexpected list item: {line}")

                data[section].append(
                    parse_mapping(line[1:].strip())
                )

    if student_id is None:
        raise ValueError("student_id_last4 is missing")

    if len(data["vlans"]) < 6:
        raise ValueError("Intent must contain at least 6 VLANs")

    if len(data["acl"]) < 4:
        raise ValueError("Intent must contain at least 4 ACL entries")

    return str(student_id), data


# --------------------------------------------------
# Authentication
# --------------------------------------------------

def login():
    global token

    response = requests.post(
        BASE_URL + "/api/v1/auth/token",
        json={
            "username": USERNAME,
            "password": PASSWORD
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()
    token = response.json()["token"]

    print("Logged in successfully")


def headers(extra=None):
    result = {
        "Authorization": f"Bearer {token}",
        "Connection": "close"
    }

    if extra:
        result.update(extra)

    return result


# --------------------------------------------------
# HTTP request handling
# --------------------------------------------------

def api_request(method, path, *, body=None, idempotency_key=None,
                retry_delete_404=False):

    url = urljoin(BASE_URL + "/", path.lstrip("/"))

    extra_headers = {}

    if idempotency_key:
        extra_headers["Idempotency-Key"] = idempotency_key

    # POST is only retryable when it has an idempotency key.
    if method == "POST" and not idempotency_key:
        raise ValueError("POST requires an Idempotency-Key")

    if token is None:
        login()

    refreshed = False
    delete_was_attempted = False

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = session.request(
                method,
                url,
                json=body,
                headers=headers(extra_headers),
                timeout=TIMEOUT
            )

            # Expired token: log in again and retry.
            if response.status_code == 401 and not refreshed:
                print("401 Unauthorized — refreshing token")
                login()
                refreshed = True
                continue

            # A repeated DELETE may return 404 because the first
            # DELETE succeeded but its response was lost.
            if (
                method == "DELETE"
                and response.status_code == 404
                and delete_was_attempted
            ):
                return response

            if response.status_code == 429:
                wait = response.headers.get("Retry-After", "1")
                response.close()

                try:
                    wait = max(0, float(wait))
                except ValueError:
                    wait = 1

                print(f"429 Too Many Requests — waiting {wait}s")
                time.sleep(wait)
                continue

            if response.status_code == 503:
                response.close()
                if attempt == MAX_ATTEMPTS:
                    response.raise_for_status()

                wait = min(2 ** (attempt - 1), 30)
                wait += random.uniform(0, 0.5)

                print(
                    f"503 Service Unavailable — "
                    f"retry {attempt}/{MAX_ATTEMPTS} in {wait:.1f}s"
                )

                if method == "DELETE":
                    delete_was_attempted = True

                time.sleep(wait)
                continue

            response.raise_for_status()
            return response

        except (requests.ConnectionError, requests.Timeout) as error:
            if method == "DELETE":
                delete_was_attempted = True

            if attempt == MAX_ATTEMPTS:
                raise RuntimeError(
                    f"{method} {path} failed after "
                    f"{MAX_ATTEMPTS} attempts: {error}"
                )

            wait = min(2 ** (attempt - 1), 30)
            wait += random.uniform(0, 0.5)

            print(
                f"Connection error — retry "
                f"{attempt}/{MAX_ATTEMPTS} in {wait:.1f}s"
            )

            time.sleep(wait)

    raise RuntimeError(f"Request failed: {method} {path}")


# --------------------------------------------------
# Read all API resources, including pagination
# --------------------------------------------------

def get_all(path):
    items = []
    next_url = urljoin(BASE_URL + "/", path.lstrip("/"))

    while next_url:
        response = api_request("GET", next_url)
        page = response.json()

        items.extend(page.get("items", []))

        next_value = page.get("next")

        if not next_value:
            next_url = None
        else:
            next_url = urljoin(next_url, next_value)

    return items


def read_state():
    print("\nReading current API state...")

    vlans = get_all("/api/v1/vlans")
    acl = get_all("/api/v1/acl/entries")

    print(f"Current VLANs: {len(vlans)}")
    print(f"Current ACL entries: {len(acl)}")

    return vlans, acl


# --------------------------------------------------
# Normalise and compare ACL entries
# --------------------------------------------------

ACL_FIELDS = (
    "action",
    "src",
    "dst",
    "protocol",
    "port",
    "description"
)


def acl_key(entry):
    return (
        entry.get("action"),
        entry.get("src"),
        entry.get("dst"),
        entry.get("protocol") or "any",
        entry.get("port"),
        entry.get("description") or ""
    )


def acl_payload(entry):
    return {
        "action": entry["action"],
        "src": entry["src"],
        "dst": entry["dst"],
        "protocol": entry.get("protocol", "any"),
        "port": entry.get("port"),
        "description": entry.get("description", "")
    }


def make_idempotency_key(student_id, entry):
    canonical = json.dumps(
        acl_payload(entry),
        sort_keys=True,
        separators=(",", ":")
    )

    digest = hashlib.sha256(canonical.encode()).hexdigest()[:20]

    return f"sync-{student_id}-acl-{digest}"


# --------------------------------------------------
# Build reconciliation plan
# --------------------------------------------------

def build_plan(intent, current_vlans, current_acl):
    desired_vlans = {
        int(vlan["id"]): {
            "id": int(vlan["id"]),
            "name": vlan["name"]
        }
        for vlan in intent["vlans"]
    }

    current_vlan_map = {
        int(vlan["id"]): vlan
        for vlan in current_vlans
    }

    vlan_create = []
    vlan_update = []
    vlan_delete = []

    for vlan_id, desired in desired_vlans.items():
        current = current_vlan_map.get(vlan_id)

        if current is None:
            vlan_create.append(desired)

        elif current.get("name") != desired["name"]:
            vlan_update.append(desired)

    for vlan_id, current in current_vlan_map.items():
        if vlan_id != 1 and vlan_id not in desired_vlans:
            vlan_delete.append(current)

    desired_acl = Counter(
        acl_key(entry) for entry in intent["acl"]
    )

    current_acl_groups = defaultdict(list)

    for entry in current_acl:
        current_acl_groups[acl_key(entry)].append(entry)

    acl_create = []
    acl_delete = []

    # Determine which current entries are no longer required.
    for key, entries in current_acl_groups.items():
        excess = len(entries) - desired_acl[key]

        if excess > 0:
            acl_delete.extend(entries[:excess])

    # Determine which desired entries are missing.
    current_acl_count = Counter(
        acl_key(entry) for entry in current_acl
    )

    for entry in intent["acl"]:
        key = acl_key(entry)

        if current_acl_count[key] < desired_acl[key]:
            acl_create.append(entry)
            current_acl_count[key] += 1

    return {
        "vlan_create": vlan_create,
        "vlan_update": vlan_update,
        "vlan_delete": vlan_delete,
        "acl_create": acl_create,
        "acl_delete": acl_delete
    }


def print_plan(plan):
    print("\n========== SYNC PLAN ==========")

    for action in (
        "vlan_create",
        "vlan_update",
        "vlan_delete",
        "acl_create",
        "acl_delete"
    ):
        print(f"\n{action.replace('_', ' ').upper()}:")

        if not plan[action]:
            print("  None")
        else:
            for item in plan[action]:
                print(" ", item)

    total = sum(len(items) for items in plan.values())

    print("\nTotal planned operations:", total)
    print("===============================")


# --------------------------------------------------
# Apply plan
# --------------------------------------------------

def apply_plan(plan, student_id):
    print("\nApplying plan...")

    # VLAN PUT is idempotent.
    for vlan in plan["vlan_create"] + plan["vlan_update"]:
        api_request(
            "PUT",
            f"/api/v1/vlans/{vlan['id']}",
            body=vlan
        )
        print(f"VLAN {vlan['id']} created/updated")

    # DELETE is idempotent.
    for vlan in plan["vlan_delete"]:
        api_request(
            "DELETE",
            f"/api/v1/vlans/{vlan['id']}"
        )
        print(f"VLAN {vlan['id']} deleted")

    # Delete unwanted ACL entries first.
    for entry in plan["acl_delete"]:
        api_request(
            "DELETE",
            f"/api/v1/acl/entries/{entry['id']}"
        )
        print(f"ACL entry {entry['id']} deleted")

    # POST is protected by a stable idempotency key.
    for entry in plan["acl_create"]:
        payload = acl_payload(entry)

        key = make_idempotency_key(student_id, payload)

        response = api_request(
            "POST",
            "/api/v1/acl/entries",
            body=payload,
            idempotency_key=key
        )

        print(
            "ACL entry created:",
            response.json()
        )


# --------------------------------------------------
# Verify final state
# --------------------------------------------------

def verify(intent, original_vlans):
    print("\nVerifying final API state...")

    actual_vlans, actual_acl = read_state()

    desired_vlan_map = {
        int(vlan["id"]): vlan["name"]
        for vlan in intent["vlans"]
    }

    # VLAN 1 is an exception: preserve it even if not in intent.
    original_vlan_1 = next(
        (v for v in original_vlans if int(v["id"]) == 1),
        None
    )

    if original_vlan_1 is not None:
        desired_vlan_map[1] = original_vlan_1["name"]

    actual_vlan_map = {
        int(vlan["id"]): vlan["name"]
        for vlan in actual_vlans
    }

    vlan_match = actual_vlan_map == desired_vlan_map

    desired_acl_count = Counter(
        acl_key(entry) for entry in intent["acl"]
    )

    actual_acl_count = Counter(
        acl_key(entry) for entry in actual_acl
    )

    acl_match = actual_acl_count == desired_acl_count

    print("\n========== VERIFICATION ==========")
    print("VLAN state:", "MATCH" if vlan_match else "MISMATCH")
    print("ACL state: ", "MATCH" if acl_match else "MISMATCH")

    if vlan_match and acl_match:
        print("SUCCESS: API state matches intent.")
        return True

    print("FAILURE: API state does not match intent.")

    if not vlan_match:
        print("Expected VLANs:", desired_vlan_map)
        print("Actual VLANs:  ", actual_vlan_map)

    if not acl_match:
        print("Expected ACL entries:", desired_acl_count)
        print("Actual ACL entries:  ", actual_acl_count)

    return False


# --------------------------------------------------
# Main
# --------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Reconcile network API state with intent.yaml"
    )

    parser.add_argument("intent_file")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan without making changes"
    )

    args = parser.parse_args()

    if not USERNAME or not PASSWORD:
        sys.exit(
            "ERROR: Set LAB_USERNAME and LAB_PASSWORD first."
        )

    try:
        student_id, intent = load_intent(args.intent_file)

        login()

        current_vlans, current_acl = read_state()

        plan = build_plan(
            intent,
            current_vlans,
            current_acl
        )

        print_plan(plan)

        if args.dry_run:
            print("\nDRY RUN: No changes were made.")
            return

        if sum(len(items) for items in plan.values()) == 0:
            print("\nAlready in sync. No writes were sent.")

        else:
            apply_plan(plan, student_id)

        if not verify(intent, current_vlans):
            sys.exit(1)

    except Exception as error:
        sys.exit(f"\nERROR: {error}")


if __name__ == "__main__":
    main()
