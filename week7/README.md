# E4 — Design and Implementation Explanation

## 1. How does `sync.py` decide what to change?

The script first reads the current VLANs and ACL entries from the API using `GET` requests. It then compares the current resources with the desired configuration in `intent.yaml` and generates a plan:

* **VLAN creation:** If a VLAN ID exists in the intent but not in the API, the script plans to create it. For example, VLAN 40 (`management`) was missing, so the script created it.
* **VLAN deletion:** If a VLAN exists in the API but is not defined in the intent, the script plans to delete it, except VLAN 1. For example, VLAN 99 (`old-guest`) was deleted because it was not required.
* **VLAN update:** If the VLAN ID exists in both places but its name is different, the script plans to update the VLAN name using `PUT`.
* **ACL creation:** The script compares ACL entries using their `action`, `source`, `destination`, `protocol`, `port`, and `description`. For example, the `users-to-servers-https` ACL entry was created because it was defined in the intent but missing from the API.

The script also compares duplicate ACL entries using their counts, so it can identify missing or extra entries.

---

## 2. For each kind of request, why is it safe to retry?

The script uses different retry strategies depending on the HTTP method:

* **`GET`:** Does not modify resources, so it is safe to retry when the API returns `503` or the connection is lost.
* **`PUT`:** Is idempotent. Sending the same VLAN ID and configuration multiple times produces the same final state, so it is safe to retry.
* **`DELETE`:** Is idempotent because deleting an already-deleted resource does not change the final state. The script also treats a `404` after a previous delete attempt as a successful deletion.
* **`POST`:** Normally creates a new ACL entry each time, so blindly retrying could create duplicates. The script uses an `Idempotency-Key` header to make retries of the same logical request safe.

### Error & Rate-Limit Handling
* **HTTP `429`:** The script waits for the `Retry-After` duration before trying again.
* **HTTP `503` & connection failures:** Uses exponential backoff with a small random delay (jitter).
* **HTTP `401`:** Logs in again to obtain a fresh token before retrying the request.

---

## 3. How did `PUT` and `POST` change the design, and how are Idempotency-Keys chosen?

VLANs support `PUT`, which is naturally idempotent. Therefore, the script can use `PUT` to create or update a VLAN safely without creating duplicate VLAN resources.

ACL entries only support `POST` for creation. Since `POST` is not naturally idempotent, the script generates an `Idempotency-Key` using the student ID and a SHA-256 hash of the ACL entry's contents (specifically `action`, `source`, `destination`, `protocol`, `port`, and `description`).

* **Reusing keys during retries:** The same key must be reused when retrying the same `POST` request. If a new key is generated for every attempt, a lost response could cause the API to create duplicate ACL entries because it would treat each retry as a new request.
* **Re-creation edge case:** Reusing the exact same content-derived key for every future creation of an identical ACL entry can also cause a problem. If an entry is deleted and later needs to be created again, the API might replay the original idempotency response instead of creating a new entry.
* **Improved design:** Generate one unique key per logical creation operation, reuse it across all retries of that specific operation, and generate a new key when the entry is genuinely being created again later.

---

## 4. What happens if two people run `sync.py` with different intents simultaneously?

The current implementation does not provide complete protection against concurrent synchronisation:

* **Last-write-wins race condition:** If one person wants VLAN 40 named `management` while another wants it named `staff`, both scripts could read the original state and send conflicting `PUT` requests. The final VLAN name depends purely on which request is processed last.
* **Conflicting creation/deletion:** One script could delete a resource that the other script has just created.

To make concurrent synchronisation safe, the API should support:

* **Locking:** Allow only one synchronisation operation to modify the same resources at a time.
* **Version checking:** Use `ETag` headers or version numbers with conditional requests (`If-Match`) to prevent overwriting changes made by another client.
* **Transactions:** Apply a complete set of changes atomically, or roll back if the operation fails.
* **Ownership or conflict detection:** Identify which intent owns each resource and reject conflicting changes.

These mechanisms would prevent different intents from silently overwriting each other's changes.

---

## 5. Where are the credentials, and how are they kept out of the repository?

The API URL, username, and password are provided through environment variables:

* `LAB_API_URL`
* `LAB_USERNAME`
* `LAB_PASSWORD`

The script reads these values at runtime using Python's `os.getenv()`, so the source code does not contain any hardcoded API tokens or passwords. The authentication token is obtained dynamically via the API login endpoint and stored only in memory while the script runs.

To keep credentials out of Git:
* Sensitive local files (such as `.env` files, token files, and credential caches) are excluded via `.gitignore`.
* The repository is checked for accidentally committed secrets before submission.