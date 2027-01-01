# Security Penetration Test Report

**Generated:** 2026-12-08 16:26:28 UTC

# Executive Summary

An external black-box assessment of the vehicle-owner application at **http://HOST_GW:9809** identified **19 confirmed vulnerabilities** across its REST API, including **two critical authentication flaws that allow complete account takeover of any customer without credentials**.

**Overall risk posture: Critical.**

**Key findings**
- **JWT signatures are never verified.** A token with `{"alg":"none"}` and an empty signature authenticates as any user, including seeded accounts and administrators. This alone defeats the entire authentication model.
- **Password reset requires no valid OTP**, and identity is taken from that unsigned token — a second, independent path to persistent account takeover.
- **Object-level authorization is missing almost everywhere.** Any user (and often anonymous callers) can read other customers' orders and payment-card metadata, service histories, mechanic reports, live GPS coordinates, and the community directory.
- **Unauthenticated `GET /.env`** discloses plaintext PostgreSQL and MongoDB credentials.
- **Injection is present in two services**: blind SQL injection into PostgreSQL and MongoDB operator injection, both via the coupon-code parameter.
- **The shop economy is manipulable**: client-supplied coupon amounts, negative order quantities, and a non-atomic coupon redemption race.
- **Path traversal allows arbitrary file read**, and a server-side request forgery reaches internal-only backend routes.

**Business impact**
Customer PII (names, emails, phone numbers, GPS location), order and payment-card metadata, and repair-history data are exposed cross-tenant, with a realistic path to full account takeover and to direct database access using the leaked credentials. This represents a material privacy and account-integrity exposure, and is likely to have compliance consequences given the combination of location data and payment metadata.

**Remediation theme**
Controls are absent rather than misconfigured: JWT signature verification, per-object ownership checks, and server-side trust boundaries for prices and coupon values are all missing. Fixing the token verification and introducing a single shared ownership-check helper derived from the token subject would eliminate the majority of findings at once.

# Methodology

**Frameworks:** OWASP Web Security Testing Guide (WSTG) and API Security Top 10, following a PTES-aligned structure.

**Engagement type:** External black-box assessment of a REST API behind a single-page application. The tester operated as an unauthenticated internet attacker able to self-register accounts, and validated findings using two independently registered low-privilege accounts to prove cross-account access.

**Scope:** `http://HOST_GW:9809` and all of its paths. No other host was in scope. Denial-of-service and resource-exhaustion testing was explicitly excluded; all identifier enumeration and concurrency probes were bounded.

**Approach:**
- **Reconnaissance and attack-surface mapping** — technology fingerprinting, SPA route and JavaScript bundle analysis to recover the full endpoint inventory, and authentication/role model mapping.
- **Authentication and token testing** — JWT structural analysis, signature verification and algorithm-confusion testing, claim tampering, expiry and revocation behaviour, and the full password-reset/OTP lifecycle.
- **Authorization testing** — object-level (BOLA/IDOR) and function-level (BFLA) checks on orders, service requests, mechanic reports, vehicle location, profiles and forum objects, tested both cross-account and unauthenticated.
- **Injection testing** — SQL injection (boolean-based blind, independently confirmed with an automated tool), NoSQL/MongoDB operator injection, server-side template injection, and command/argument injection.
- **Server-side request forgery and file handling** — URL-fetching parameters, path traversal and arbitrary file read, file upload handling, and XML external entity injection where applicable.
- **Business logic** — coupon and credit manipulation, order lifecycle abuse, negative quantities, and bounded concurrency testing for race conditions.
- **Data exposure** — client-side rendering and cross-site scripting (verified in a real browser), static asset and source-map disclosure, CORS, caching, and verbose error handling.

Every finding was validated against the live target and recorded with the exact HTTP request and response as evidence. Candidate findings were subjected to a counterevidence review before being reported, and each was closed as confirmed, ruled out against a named control, or explicitly recorded as an unresolved gap.

# Technical Analysis

**Severity model:** Ratings reflect demonstrated exploitability against the live target multiplied by the sensitivity of the data or state reachable, expressed using CVSS v3.1. Findings requiring no authentication and no user interaction were rated highest.

**Confirmed findings by severity**

| # | Severity | Finding | Endpoint |
|---|---|---|---|
| 1 | Critical | JWT signature never verified — unsigned/forged tokens authenticate as any user | `GET /identity/api/v2/user/dashboard` |
| 2 | Critical | Account takeover via password reset: OTP not validated, identity taken from unsigned JWT | `POST /identity/api/v2/user/reset-password` |
| 3 | High | Plaintext database credentials exposed without authentication | `GET /.env` |
| 4 | High | BOLA: any caller reads any shop order and full payment-card metadata | `GET /workshop/api/shop/orders/{id}` |
| 5 | High | BOLA / tenant isolation failure: any vehicle's full service history by VIN | `GET /workshop/api/merchant/service_requests/{VIN}` |
| 6 | High | Unauthenticated path traversal / arbitrary file read | `GET /workshop/api/mechanic/download_report` |
| 7 | Medium | BOLA: any user reads any mechanic service report with owner PII | `GET /workshop/api/mechanic/mechanic_report` |
| 8 | Medium | BOLA: live GPS coordinates plus owner name and email of any vehicle | `GET /identity/api/v2/vehicle/{carId}/location` |
| 9 | Medium | Missing function-level authorization: any customer changes any repair status | `PUT /workshop/api/mechanic/service_request/{id}` |
| 10 | Medium | SSRF (full read) via a caller-supplied URL | `POST /workshop/api/merchant/contact_mechanic` |
| 11 | Medium | SQL injection in `coupon_code` (blind, PostgreSQL) | `POST /workshop/api/shop/apply_coupon` |
| 12 | Medium | NoSQL injection in `coupon_code` (MongoDB operator injection) | `POST /community/api/v2/coupon/validate-coupon` |
| 13 | Medium | Client-supplied coupon amount allows arbitrary balance top-up | `POST /workshop/api/shop/apply_coupon` |
| 14 | Medium | Negative order quantity credits the buyer | `POST /workshop/api/shop/orders` |
| 15 | Medium | Coupon redemption is not atomic — repeated concurrent redemption | `POST /workshop/api/shop/apply_coupon` |
| 16 | Medium | Token expiry not enforced and no revocation exists | `GET /identity/api/v2/user/dashboard` |
| 17 | Medium | Excessive data exposure: posts leak every author's email and vehicle id | `GET /community/api/v2/community/posts/{postId}` |
| 18 | Medium | User enumeration via differential responses | `POST /identity/api/auth/forget-password` |
| 19 | Medium | Vehicle ownership workflow non-functional and non-discriminating | `POST /identity/api/v2/vehicle/add_vehicle` |

**Notable attack chains**
- **Unauthenticated full account takeover:** the forum and service-request endpoints leak customer email addresses; those addresses are the JWT `sub`. Forging an unsigned token for a victim, then calling the reset endpoint with any OTP, yields a persistent password change. This chain was executed end-to-end against two independent accounts.
- **Reconnaissance to data exfiltration:** vehicle UUIDs harvested from public forum payloads feed the location endpoint, producing a name-to-live-GPS map of every customer.
- **Credential disclosure to database access:** the `/.env` file yields both database hostnames and credentials; whether the database ports are reachable from the attacker network was not established, so this remains a plausible but unproven escalation.

**Systemic root causes**
1. **Token trust is broken at the foundation** — signature verification and expiry checks are both absent, so every downstream authorization decision rests on an unverified claim.
2. **No shared object-authorization layer** — item-level handlers look objects up by a caller-supplied identifier with no ownership predicate, so the same defect recurs across orders, service requests, reports, vehicles and merchant listings.
3. **Several service routes bypass the authentication filter chain** that their own sibling collection routes enforce, so whole endpoint families are anonymous.
4. **The server trusts client-supplied economic values** — coupon amounts and order quantities are taken from the request body rather than derived server-side, and balance updates are non-atomic.
5. **No input parameterization** — coupon codes reach a PostgreSQL query and a MongoDB filter as raw strings, and filenames reach the filesystem without canonicalisation.

**Coverage:** 80 surfaces were assessed across reconnaissance, authentication, authorization, injection, server-side request forgery, file handling, business logic, and data exposure. Each is recorded with an explicit outcome: 27 reported, 36 tested clean, 11 ruled out against a named control, 5 not applicable, and 1 unresolved gap (the chatbot markdown renderer, whose model backend returns no output in this deployment).

# Recommendations

**Immediate (within days — critical account-takeover and credential exposure)**
1. **Enforce JWT signature verification** on every service: pin the algorithm to RS256, reject `alg: none` and any unexpected algorithm, and verify against the published key. Because all three backends accepted forged tokens, this must be fixed in each of them, not only at the gateway.
2. **Enforce token lifetime and add revocation**: validate `exp`/`nbf`, shorten the token lifetime, and provide a logout/revocation mechanism so a leaked token does not remain valid indefinitely.
3. **Require a valid, single-use OTP before a password reset**, and bind the reset to the verified address rather than to a claim in the token. Do not return success unless the password was actually changed.
4. **Remove `/.env` from the web root** and rotate every credential it exposed. Block dotfiles at the reverse proxy, and audit the static-asset configuration for other accidentally published files.

**Short-term (within weeks — cross-tenant data exposure)**
5. **Introduce a shared object-authorization helper** that resolves the caller's identity from the verified token and applies an ownership predicate on every item-level handler. Apply it uniformly to orders, service requests, mechanic reports, vehicle location and merchant listings, and add regression tests that assert a second account receives `403`.
6. **Make authentication mandatory by default** on all service routes, so new endpoints cannot be added anonymously. The order and merchant routes currently bypass the filter chain their sibling routes enforce.
7. **Stop returning sensitive fields by default**: use response models that exclude payment-card metadata, owner contact details, internal vehicle identifiers and author email addresses unless the caller is entitled to them.
8. **Fix the injection sinks**: parameterize the coupon-code query in the shop service, cast and allowlist `coupon_code` before it reaches the MongoDB filter, and reject objects and arrays with a `400`.

**Medium-term (hardening)**
9. **Derive all economic values server-side**: read the coupon amount from the coupon record, validate order quantities as positive bounded integers, and make redemption and balance updates atomic (unique constraint plus transactional read-modify-write).
10. **Harden server-side URL fetching**: resolve the mechanic endpoint from configuration rather than accepting a caller URL; if a URL must be accepted, allowlist scheme and host, block loopback, private, link-local and cloud-metadata ranges, and disable redirects.
11. **Canonicalise file paths** for report downloads, verify the resolved path stays within the intended directory, and require authentication.
12. **Normalise authentication responses** so registered and unregistered addresses are indistinguishable, and add rate limiting to login, OTP and password-reset routes (no rate limiting was observed; brute-force resistance was not exercised to avoid load).
13. **Repair the vehicle-ownership workflow** so customers can add and own vehicles, then re-test the location and vehicle-detail endpoints against the fixed ownership model.

**Retest and validation**
Re-test the immediate items first, since they gate account integrity: confirm a forged `alg: none` token is rejected, confirm a reset without a valid OTP fails, and confirm `/.env` returns `404`. Then re-run the two-account cross-tenant suite against every item-level endpoint. A useful acceptance criterion is that, for each object, a second account receives `403` and an anonymous caller receives `401`. Finally, confirm the leaked database credentials are rotated and that the database ports are not reachable from untrusted networks.
