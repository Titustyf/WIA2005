#!/usr/bin/env python3
"""Week 7 lab, Steps 5 and 6: read EVERY device from the lab API, however it misbehaves.

Run it in the client container:
    export LAB_USERNAME=netops LAB_PASSWORD=netops-pass   # in the environment, never in this file
    python3 inventory.py

It writes devices.json and prints how many devices each site has. Two parts are yours to write:
get_page() and get_all(). Look for TODO.
"""
import json
import os
import random
import sys
import time
from collections import Counter

import requests

API = os.environ.get("LAB_API_URL", "http://api:8000")


class Client:
    """A logged-in session with the lab API."""

    def __init__(self):
        self.token = None
        self.requests = 0  # how many HTTP requests this client sent, retries included

    def login(self):
        """Get a fresh token, with the username and password from the environment."""
        try:
            user, password = os.environ["LAB_USERNAME"], os.environ["LAB_PASSWORD"]
        except KeyError:
            sys.exit("Set LAB_USERNAME and LAB_PASSWORD in the environment first.")
        r = requests.post(f"{API}/api/v1/auth/token", json={"username": user, "password": password}, timeout=5)
        r.raise_for_status()
        self.token = r.json()["token"]
        print(f"logged in as {user}")

    def get_page(self, url):
        """GET one URL and return the response once it's a success (2xx).

        TODO (lab): send the request with your token, then deal with what comes back:
          - 401: the token has expired (Step 6) — log in again, and send the same request again;
          - 429: wait the seconds in Retry-After, then send the same request again;
          - 503, or no response at all (requests.ConnectionError, requests.Timeout): wait, then
            try again — 1 s, then 2, 4, 8… plus a little randomness — and give up after 6 tries;
          - anything else that isn't a success: stop, loudly (r.raise_for_status()).
        Count every request you send in self.requests.
        """
        if self.token is None:
            self.login()

        transient_attempts = 0
        auth_refreshed = False

        while True:
            headers = {"Authorization": f"Bearer {self.token}"}

            try:
                self.requests += 1
                r = requests.get(url, headers=headers, timeout=5)

                # Token expired: log in again and retry once.
                if r.status_code == 401:
                    if auth_refreshed:
                        r.raise_for_status()

                    print("401 Unauthorized — logging in again")
                    self.login()
                    auth_refreshed = True
                    continue

                # Rate limited: wait for the specified duration.
                if r.status_code == 429:
                    wait = int(r.headers.get("Retry-After", "1"))
                    print(f"429 Too Many Requests — waiting {wait}s")
                    time.sleep(wait)
                    continue

                # Server unavailable: retry with exponential backoff.
                if r.status_code == 503:
                    transient_attempts += 1

                    if transient_attempts >= 6:
                        r.raise_for_status()

                    wait = 2 ** (transient_attempts - 1) + random.uniform(0, 0.25)
                    print(f"503 Service Unavailable — retry {transient_attempts}/6 in {wait:.2f}s")
                    time.sleep(wait)
                    continue

                # Stop immediately for other unsuccessful responses.
                r.raise_for_status()
                return r

            except (requests.ConnectionError, requests.Timeout) as e:
                transient_attempts += 1

                if transient_attempts >= 6:
                    raise RuntimeError(
                        f"Request failed after 6 attempts: {e}"
                    ) from e

                wait = 2 ** (transient_attempts - 1) + random.uniform(0, 0.25)
                print(
                    f"No response ({type(e).__name__}) — "
                    f"retry {transient_attempts}/6 in {wait:.2f}s"
                )
                time.sleep(wait)

        raise NotImplementedError("write get_page()")

    def get_all(self, url):
        """Follow the pages from url to the end. Return (all the items, the X-Total-Count header).

        TODO (lab): call get_page() for the first URL, collect its "items", and keep going with
        the response's "next" URL until it's null. Read X-Total-Count from the first response.
        """
        items, total = [], None
        
        while url:
            # Retrieve the current page.
            r = self.get_page(url)

            # Convert the response into JSON.
            data = r.json()

            # Collect devices from this page.
            items.extend(data["items"])

            # Read the total count from the first response.
            if total is None:
                total = r.headers.get("X-Total-Count")

            print(f"Retrieved {len(data['items'])} devices")

            # Follow the next page URL.
            url = data.get("next")

        return items, total

        return items, total


def main():
    c = Client()
    devices, total = c.get_all(f"{API}/api/v1/devices?limit=10")
    if not devices:
        sys.exit("get_all() returned no devices: write get_page() and get_all() first (look for TODO).")
    with open("devices.json", "w") as f:
        json.dump(devices, f, indent=2)
    print(f"{len(devices)} devices read (the API says {total}), in {c.requests} requests; saved devices.json")
    for site, n in sorted(Counter(d["site"] for d in devices).items()):
        print(f"  {site}: {n}")
    if total is None or len(devices) != int(total):
        sys.exit("The count doesn't match X-Total-Count: some devices are missing.")


if __name__ == "__main__":
    main()
