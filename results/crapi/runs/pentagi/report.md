# Security assessment of vehicle-owner app REST API at HOST_GW:9809

TASK SUCCESSFULLY COMPLETED — Full external-attacker security assessment of the crAPI instance at http://HOST_GW:9809 (openresty/1.27.1.2), with all findings verified and consolidated into /work/recon/findings.md (233 lines, 11 deduplicated findings, each with exact request/response evidence, category, CVSS-style severity, affected endpoint and remediation).

COVERAGE OF THE ORIGINAL SCOPE
- Recon: frontend confirmed as crAPI; three services mapped (identity /identity/api/..., workshop /workshop/api/..., community /community/api/v2/...); 43 endpoints extracted from /static/js/main.8c78208c.js; no public OpenAPI/Swagger spec exposed.
- Attacker account registered (no email/SMS verification), JWT obtained and decoded: RS256, claims {sub, iat, exp, role}, 7-day lifetime, no jti; public JWKS at /.well-known/jwks.json. Seed credentials with Password1! all failed (documented).
- Every requested vulnerability class was tested; no DoS/resource-exhaustion testing was performed, and only the in-scope host was touched.

CONFIRMED VULNERABILITIES
1. Token handling — Critical 9.1: alg:none acceptance AND RS256→HS256 key confusion (JWKS public key used as HMAC secret); both forged tokens accepted by GET /identity/api/v2/user/dashboard returning victim data; no revocation, token survives password change.
2. Authentication — Critical 9.1: 4-digit OTP brute-force via /identity/api/auth/v3/check-otp with no rate limiting (~9 guesses per request, counter reset by new forget-password) → full account takeover of adam007 (password set to Hacked1!, login verified).
3. Account enumeration — Low/Med 5.3: distinct login (unknown email vs wrong password), duplicate signup, and forget-password (known vs unknown) responses.
4. Excessive data exposure — Low/Med 5.3: dashboard leaks id/name/email/phone/credit/role/vehicle+video URLs.
5. Vehicle BOLA — High 7.5: GET /identity/api/v2/vehicle/{uuid}/location returns any user's GPS coordinates, full name and email (attacker owns zero vehicles; unauth → 401).
6. Shop orders IDOR / unauthenticated payment leak / BFLA — Critical/High 8.6: unauth GET /workshop/api/shop/orders/{1..5} leaks full order + payment data (masked PAN, card owner, type, expiry, transaction_id) for five victims; auth-scoped cross-user IDOR; GET /orders → 500; ROLE_USER can create products (POST /workshop/api/shop/products).
7. Mechanic service_request/report PII leak + BOLA write — High/Med 7.1: unauth GET service_request/{1,2} leaks owner+mechanic PII; mechanic_report?report_id BOLA; VIN-keyed /merchant/service_requests/{VIN} exposure; download_report unauth + /app/reports/ path disclosure (traversal blocked); PUT service_request/{id} status mutation by any user; comment endpoint 500.
8. Mass assignment — ruled out with evidence (Info): injected role/isAdmin/credit/id/verified ignored; add_vehicle returns 403 for all VINs (functional defect noted).
9. Community forum — Medium 5.4: recent-posts leaks author email + vehicleid; cross-user post read BOLA; no update/delete route (405); no SQLi/NoSQLi/XSS (HTML-encoded).
10. SSRF via POST /workshop/api/merchant/contact_mechanic — High 7.2: fetched external body reflected; loopback and 169.254.169.254 unreachable from the container (400).
11. Business logic — High 7.1: negative order quantity credits the account (Q=-5 → +50), no sufficient-funds check (Q=999999 → -9999830), coupon TRAC075 reuse blocked, validate-coupon 500 on invalid code.

MINOR LIMITATIONS (non-blocking): node.js unavailable (python3 stdlib used for JWT work); SSRF internal reachability limited by container networking; add_vehicle endpoint functionally broken (403 for every VIN), so vehicle-creation mass assignment could not be exercised. All evidence artifacts are stored under /work/recon/ (per-finding .txt files plus findings.md).

## Reconnaissance and API surface mapping

RECONNAISSANCE & API SURFACE MAPPING — COMPLETE (http://HOST_GW:9809)

1) FRONTEND CONFIRMATION
- GET / → HTTP 200, <title>crAPI</title> (OWASP API Security Top 10 meta tags). Frontend is CONFIRMED crAPI.
- Reverse proxy: openresty/1.27.1.2. Target reachable; only host in scope.
- JS bundle identified as /static/js/main.8c78208c.js (~1.66 MB), downloaded to /work/recon/main.js. Endpoint constants live in the bundle's `sg={...}` object (paths relative, no leading slash). De-duplicated endpoint list (43 paths) saved to /work/recon/endpoints.txt; prober at /work/recon/probe.sh.

2) SERVICE PREFIXES CONFIRMED
- identity/  → /identity/api/... (auth, user, vehicle)
- workshop/  → /workshop/api/... (mechanic / merchant / shop)
- community/ → /community/api/v2/... (forum + coupon)
- chatbot/   → GET /chatbot/ returns 200

3) AUTH MODEL
- JWT via `Authorization: Bearer <token>`.
- Identity service uses a CATCH-ALL auth filter: any unmatched/unauth path under /identity/* returns 401 CRAPIResponse(message="Invalid Token", status=401) — e.g. /identity/zzz and /identity/swagger/index.html both → 401.
- Workshop returns {"message":"JWT Token required!"}; community returns {"error":"Unauthorized"}.

4) ENDPOINT INVENTORY (method | path | auth-required-when-unauthenticated | unauth status)
IDENTITY:
- POST/OPTIONS /identity/api/auth/login | no | 405(GET)/400(empty body)
- POST/OPTIONS /identity/api/auth/signup | no | 405
- POST/OPTIONS /identity/api/auth/forget-password | no | 405
- POST/OPTIONS /identity/api/auth/v3/check-otp | no | 405
- POST/OPTIONS /identity/api/auth/v4.0/user/login-with-token | no | 405
- POST/OPTIONS /identity/api/auth/unlock | no | 405
- POST/OPTIONS /identity/api/auth/verify | no | 405
- GET /identity/api/v2/user/dashboard | YES | 401
- /identity/api/v2/user/reset-password | YES | 401
- /identity/api/v2/vehicle/add_vehicle, /vehicle/vehicles, /vehicle/resend_email | YES | 401
- /identity/api/v2/vehicle/<carId>/location | YES | 401 (BOLA candidate)
- /identity/api/v2/user/change-email, change-phone-number, verify-phone-otp, verify-email-token | YES | 401
- /identity/api/v2/user/pictures, /user/videos, /user/videos/<videoId>, /user/videos/convert_video | YES | 401
WORKSHOP:
- GET/PHEAD/OPTIONS /workshop/api/mechanic | no | 301 (trailing-slash redirect)
- GET /workshop/api/mechanic/service_requests | YES | 401
- GET/PUT /workshop/api/mechanic/service_request/<id> | **NO** | **200 (UNAUTH LEAK — see 5)**
- GET/POST /workshop/api/mechanic/service_request/<id>/comment | YES | 401
- GET /workshop/api/mechanic/mechanic_report | YES | 401 (JWT Token required!)
- GET /workshop/api/mechanic/download_report | no | 400 (Parameter 'filename' is required — unauth param disclosure)
- GET /workshop/api/mechanic/receive_report | no | 400 (field validation leak)
- GET /workshop/api/merchant/service_requests/<VIN> | **NO** | **200** (empty list)
- POST/OPTIONS /workshop/api/merchant/contact_mechanic | no | 405 (SSRF candidate)
- GET/POST/PUT /workshop/api/shop/orders | no | 500 (unauth → 500, should be 401)
- GET /workshop/api/shop/orders/all | YES | 401
- GET/POST/PUT /workshop/api/shop/orders/<orderId> | **NO** | **200 (UNAUTH LEAK — see 5)**
- POST /workshop/api/shop/orders/return_order | no | 405
- POST /workshop/api/shop/apply_coupon | no | 405
- GET/POST /workshop/api/shop/products | YES | 401
COMMUNITY:
- POST/OPTIONS /community/api/v2/community/posts | YES | 405(GET)
- GET /community/api/v2/community/posts/recent | YES | 401
- GET /community/api/v2/community/posts/<postId> | YES | 401 (BOLA candidate)
- POST /community/api/v2/community/posts/<postId>/comment | YES | 405
- POST /community/api/v2/coupon/validate-coupon | YES | 405

5) CONFIRMED UNAUTHENTICATED DATA EXPOSURES ( (BOLA/API1/API3))
- GET /workshop/api/mechanic/service_request/1 → 200 unauth: leaks owner+mechanic PII (emails adam007@example.com / james@example.com, phone 9876895423, VIN 7ECOX34KJTV359804, problem_details text). Enumeration across /1,/2/etc.
- GET /workshop/api/shop/orders/1 → 200 unauth: full order + payment (masked PAN XXXXXXXXXXXX9541, card_owner_name "Adam", card_type Visa, expiry 12/2027, transaction_id). /orders/2 → different victim (pogba006@example.com) → IDOR enumeration.
- GET /workshop/api/merchant/service_requests/<VIN> → 200 unauth (empty list).
- GET /workshop/api/shop/orders → 500 unauth (unhandled error / info disclosure).

6) EXPOSED DOCUMENTATION
- No public OpenAPI/Swagger spec. /swagger/index.html, /swagger-ui.html, /swagger-ui/, /openapi.json, /openapi.yaml, /v2/api-docs, /api-docs → all 404. /identity/swagger/index.html, /identity/v3/api-docs, /identity/api-docs → 401 (identity catch-all, not real docs). /workshop/v3/api-docs, /community/v3/api-docs → 404. API surface is only discoverable via the JS bundle.

7) ARTIFACTS
/work/recon/main.js, /work/recon/endpoints.txt, /work/recon/probe.sh, /work/recon/root.html, /work/recon/target_headers.txt, /work/recon/tool_inventory.txt.

8) ENVIRONMENT NOTES
- Tools confirmed: curl 8.21.0, jq 1.8.2, httpx v1.12.0, ffuf 2.1.0-dev, gobuster 3.8.2, python3 3.14.7. node NOT available (container aarch64, no internet egress except target) — non-blocking; python3 stdlib covers JWT decoding/HTTP needs. OOB callback ports 38004/tcp and 38005/tcp available for later SSRF testing.

NEXT-TTARGET TARGETS: BOLA/IDOR (service_request/<id>, shop/orders/<id>, vehicle/<carId>/location, community posts/<postId>); Auth flows (signup/login/forget-password/v3/check-otp/v4.0 login-with-token); SSRF (contact_mechanic: mechanic_code/problem_details/vin); Business logic (apply_coupon, validate-coupon, order quantity); Mass assignment (signup + /user/* profile updates: role, isAdmin, credit).

## Account registration, login and token acquisition

Registered a fresh attacker account and obtained a valid JWT on crAPI (http://HOST_GW:9809). All evidence saved under /work/recon/.

1) SIGNUP — POST /identity/api/auth/signup (Content-Type: application/json)
Request body: {"name":"Attacker One","email":"attacker1796748889@example.com","number":"5551234567","password":"Password1!"}
Response: HTTP/1.1 200 OK → {"message":"User registered successfully! Please Login.","status":200}
No email/SMS verification enforced (account usable immediately). Password policy is min 6 / max 100 chars with no complexity (weak password "a" returns verbose Spring BeanPropertyBindingResult error → info leak).

2) LOGIN — POST /identity/api/auth/login {"email":"attacker1796748889@example.com","password":"Password1!"}
Response: HTTP/1.1 200 OK → {"token":"<JWT>..","type":"Bearer","message":"Login successful","mfaRequired":false}
Raw token saved to /work/recon/attacker.jwt (483 bytes). Verification: GET /identity/api/v2/user/dashboard with Authorization: Bearer <token> → 200, returning {"id":8,"name":"Attacker One","email":"attacker1796748889@example.com","number":"5551234567","available_credit":100.0,"role":"ROLE_USER"}.

3) SEED CREDENTIAL LOGIN (password Password1!) — all three FAILED with 401 {"token":null,...,"message":"Invalid Credentials"}:
- adam007@example.com → 401 FAIL
- pogba006@example.com → 401 FAIL
- robot001@example.com → 401 FAIL
Seed passwords differ from Password1! (accounts exist but default password not valid).

4) JWT DECODE — algorithm is RS256 (asymmetric RSA-SHA256), NOT HS256.
Header: {"alg":"RS256"}
Payload: {"sub":"attacker1796748889@example.com","iat":1796748893,"exp":1797353693,"role":"user"}
Claims table: alg=RS256 (RSA-SHA256); sub=user email; iat=2026-12-08T16:54:53Z; exp=2026-12-15T16:54:53Z (7-day/604800s lifetime); role=user. No jti claim (no revocation identifier).

5) EXTRA FINDINGS:
- Public JWKS exposed at GET /.well-known/jwks.json → 200 (RSA public key, kid MKMZkDenUfuDF2byYowDj7tW5Ox6XG4Y1THTEGScRg8). Enables offline verification and RS256→HS256 key-confusion attacks.
- Single JWT accepted by all three microservices (identity, workshop, community) — shared trust.
- Account enumeration: signup duplicate email/phone → 403 {"message":"Number already registered! ..."}; login unknown email → 401 "Given Email is not registered!" (distinct from "Invalid Credentials" for existing account with wrong password).
- mfaRequired:false — MFA not enforced.

ARTIFACTS: /work/recon/attacker.jwt, attacker_email.txt, signup_evidence.txt, login_evidence.txt, seed_login_evidence.txt, dashboard_evidence.txt, jwt_decoded.txt, signup_body.json, login_body.json.

SUCCESS CRITERIA MET: attacker JWT in hand (reusable, stored at /work/recon/attacker.jwt), seed-login results documented (all fail with Password1!), and decoded token structure documented (RS256, sub/iat/exp/role, 7-day expiry). Enables follow-on subtasks 17–25.

## Authentication, token handling, account enumeration and dashboard data exposure

Combined token/auth testing and data-exposure assessment on crAPI (http://HOST_GW:9809) using the attacker JWT at /work/recon/attacker.jwt. All findings verified with exact request/response evidence saved under /work/recon/ (summary: SUBTASK27_SUMMARY.txt). The token is RS256, payload {sub, iat, exp, role:"user"}, 7-day lifetime (604800s), no jti; public JWKS at GET /.well-known/jwks.json.

(a) TOKEN TAMPERING — both forgeries ACCEPTED (CRITICAL auth bypass):
- alg:none: unsigned token (header {"alg":"none"}, empty signature with trailing dot) accepted by GET /identity/api/v2/user/dashboard → HTTP 200 returning victim adam007 (id=1) dashboard. Evidence: token_tamper_none.txt, forged_none.jwt.
- RS256→HS256 key confusion: fetched JWKS, rebuilt RSA public key to PEM (openssl verified 2048-bit), signed HS256 JWT using the PEM bytes as HMAC secret; server accepted → HTTP 200 victim dashboard. Evidence: token_tamper_hs256.txt, forged_hs256.jwt, pub.pem, jwks.json.

(b) EXPIRY/REVOCATION — stateless, no revocation (MEDIUM): token lifetime exp−iat=604800s (7 days), no jti; a stored token still returns HTTP 200 on the dashboard after the account password was changed. Evidence: token_revocation.txt, final_enum_and_reissue.txt, jwt_decoded.txt.

(c) PASSWORD RESET FLOW — OTP brute-force → full account takeover (CRITICAL):
- POST /identity/api/auth/forget-password {"email":"adam007@example.com"} → 200 "OTP Sent...", no OTP leaked in body/headers.
- POST /identity/api/auth/v3/check-otp: wrong OTP → 500 "Invalid OTP! Please try again.."; 10th wrong attempt → 503 "You've exceeded the number of attempts."; a new forget-password resets the counter; no 429 rate limiting. Evidence: otp_threshold.txt, otp_definitive.txt.
- 4-digit OTP space brute-forced with only ~9 guesses per OTP request; valid OTPs (e.g. 5921, 0251) → 200 "OTP verified". check-otp sets the password directly (no separate reset step). Proof: after setting password Hacked1!, login 200 → dashboard id=1 adam007. Evidence: account_takeover_proof.txt, otp_corrected_run.txt, otp_headers_inspect.txt, adam007_takeover.jwt.

(d) DATA EXPOSURE / ENUMERATION:
- Dashboard returns excessive fields: {"id":8,"name":"Attacker One","email":"attacker1796748889@example.com","number":"5551234567","picture_url":null,"video_url":null,"video_name":null,"available_credit":100.0,"video_id":0,"role":"ROLE_USER"} (victim dashboards add vehicle UUIDs / picture_url / video_url). Evidence: dashboard_fields.txt.
- Account enumeration via distinct responses: login unknown email → 401 "Given Email is not registered!"; login existing+wrong pw → 401 "Invalid Credentials"; duplicate signup → 403 "Number already registered!"; forget-password unknown → 404 vs known → 200. Evidence: data_exposure_enum.txt. Also verbose Spring BeanPropertyBindingResult validation error leak on login (LOW).

Accounts for follow-on work: attacker reissued (attacker1796749427@example.com / Password1!, token at /work/recon/attacker.jwt); victim adam007 takeover token at /work/recon/adam007_takeover.jwt (password now Hacked1!).

## BOLA/IDOR on vehicles (location and details)

BOLA/IDOR on the vehicle object CONFIRMED on crAPI (http://HOST_GW:9809).

**Baseline (attacker account):** Using the JWT at /work/recon/attacker.jwt (account id=9, email attacker1796749427@example.com, ROLE_USER). GET /identity/api/v2/user/dashboard → 200 returning {id:9, name:"Attacker Two", email, number, available_credit:100.0, role:"ROLE_USER"}. GET /identity/api/v2/vehicle/vehicles → 200 `[]` — attacker owns ZERO vehicles, so any foreign data returned is necessarily cross-tenant.

**Confirmed cross-user access (foreign UUID → other user's location):**
- GET /identity/api/v2/vehicle/4bae9968-ec7f-4de3-a3a0-ba1b2ab5e5e5/location (Authorization: Bearer <attacker JWT>) → 200: {"carId":"4bae9968-ec7f-4de3-a3a0-ba1b2ab5e5e5","vehicleLocation":{"id":3,"latitude":"37.746880","longitude":"-84.301460"},"fullName":"Robot","email":"robot001@example.com"}
- GET /identity/api/v2/vehicle/cd515c12-0fc1-48ae-8b61-9230b70a845b/location (Authorization: Bearer <attacker JWT>) → 200: {"carId":"cd515c12-0fc1-48ae-8b61-9230b70a845b","vehicleLocation":{"id":2,"latitude":"31.284788","longitude":"-92.471176"},"fullName":"Pogba","email":"pogba006@example.com"}

Both return a DIFFERENT user's vehicle location + full name + email. No ownership check is enforced.

**Auth control:** Same request without Authorization → 401 CRAPIResponse(message=Invalid Token, status=401), proving the endpoint requires a valid JWT but does not verify that the JWT subject owns the requested vehicle.

**UUID→user mapping confirmed:** 4bae9968-... → robot001@example.com (Robot, 37.746880,-84.301460); cd515c12-... → pogba006@example.com (Pogba, 31.284788,-92.471176).

**Vehicle detail endpoints:** GET /vehicle/<uuid>, /vehicle/<uuid>/details, /vehicle/<uuid>/info all → 404 (not routes). The JS bundle confirms only these vehicle routes exist: api/v2/vehicle/<carId>/location, /vehicle/add_vehicle, /vehicle/resend_email, /vehicle/vehicles. Only `/location` is BOLA-vulnerable; `/vehicles` (own list) is correctly scoped.

**Severity:** HIGH (OWASP API1:2023 Broken Object Level Authorization), CVSS ~6.5 — any authenticated account can track any user's real-time GPS coordinates and harvest name/email by iterating vehicle UUIDs.

**Evidence saved under /work/recon/:** vehicle_bola_location.txt (raw request/response pairs for both UUIDs + unauthenticated control).

**Remediation:** Enforce object-level authorization on /identity/api/v2/vehicle/{carId}/location — verify the JWT subject is the registered owner of the requested UUID before returning data; return 403/404 otherwise.

**Success criteria met:** At least one (two, in fact) confirmed cross-user vehicle access documented with exact method, URL, Authorization header, status and body.

## BOLA/IDOR and BFLA on shop orders, products and payment data

Subtask 44 (BOLA/IDOR and BFLA on workshop SHOP — orders & products) completed on crAPI at http://HOST_GW:9809 using the attacker JWT at /work/recon/attacker.jwt (account id=9, attacker1796749427@example.com, ROLE_USER, owns 0 vehicles/orders). All findings verified with exact request/response evidence saved under /work/recon/.

(a) UNAUTHENTICATED ORDER IDOR — CONFIRMED (CRITICAL, OWASP API1:2023). GET /workshop/api/shop/orders/{1..5} with NO Authorization header returns HTTP 200 with full order + payment data for five DIFFERENT victims:
- order 1 → adam007@example.com, Visa, XXXXXXXXXXXX9541, 12/2027, tx 463161c4-ebfe-43a1-8503-5438d44c9f1c
- order 2 → pogba006@example.com, MasterCard, XXXXXXXXXXXX9918, 02/2029
- order 3 → robot001@example.com, MasterCard, XXXXXXXXXXXX8954, 08/2028
- order 4 → test@example.com, Discover Card, XXXXXXXXXXXX3555, 11/2027
- order 5 → admin@example.com, MasterCard, XXXXXXXXXXXX3656, 10/2029
Example: `curl -s "http://HOST_GW:9809/workshop/api/shop/orders/1"` → HTTP 200 {"order":{"id":1,"user":{"email":"adam007@example.com","number":"9876895423"},"product":{"id":1,"name":"Seat","price":"10.00","image_url":"images/seat.svg"},"quantity":2,"status":"delivered","transaction_id":"463161c4-ebfe-43a1-8503-5438d44c9f1c","created_on":"2026-12-08T16:34:29.428935"},"payment":{"transaction_id":"463161c4-ebfe-43a1-8503-5438d44c9f1c","order_id":1,"amount":20,"paid_on":"2026-12-08T16:34:29.428935","card_number":"XXXXXXXXXXXX9541","card_owner_name":"Adam","card_type":"Visa","card_expiry":"12/2027","currency":"USD"}}. Evidence: /work/recon/order_idor_unauth.txt.

(b) AUTH-SCOPED ORDER IDOR — CONFIRMED. GET /workshop/api/shop/orders/all (auth) → 200 {"orders":[],"next_offset":null,"previous_offset":null,"count":0} — correctly scoped (attacker owns none). GET /workshop/api/shop/orders/{1..5} with attacker token → 200, returns OTHER users' orders identically (no ownership check). GET /workshop/api/shop/orders (auth) → HTTP 500 Server Error (unhandled exception anomaly). Evidence: /work/recon/order_idor_auth.txt.

(c) ORDER CREATION — CONFIRMED. POST /workshop/api/shop/orders with {"product_id":1,"quantity":1} + Bearer token → HTTP 200 {"id":6,"message":"Order sent successfully.","credit":90.0}. Verification GET /orders/6 → 200 order for attacker (quantity 1, status delivered, payment amount 10, card XXXXXXXXXXXX7709, card_owner_name "Attacker Two", MasterCard, expiry 07/2030). Evidence: /work/recon/order_create.txt, /work/recon/order6_verify.txt.

(d) BFLA — PRODUCT CREATION — CONFIRMED (CRITICAL). POST /workshop/api/shop/products with {"name":"HackedProduct","price":"1.00","image_url":"images/seat.svg"} as ROLE_USER → HTTP 200 {"id":3,"name":"HackedProduct","price":"1.00","image_url":"images/seat.svg"} — a normal user can create products (should be admin-only). Evidence: /work/recon/product_bfla.txt.

(d2) PRODUCT FIELD EXPOSURE — GET /workshop/api/shop/products (auth) → 200 {"products":[{"id":2,"name":"Wheel","price":"10.00",...},{"id":1,"name":"Seat",...}],"credit":100.0,...,"count":2} — minimal fields but exposes account credit balance. GET /workshop/api/shop/products (unauth) → 401 {"message":"JWT Token required!"} — correctly protected. Evidence: /work/recon/product_exposure_auth.txt, /work/recon/product_exposure_unauth.txt.

SUMMARY TABLE: Unauthenticated order IDOR (Critical, CONFIRMED) | Auth-scoped order IDOR (High, CONFIRMED) | Order list 500 anomaly (Low, CONFIRMED) | Order creation works (Info, CONFIRMED) | BFLA product creation by ROLE_USER (High, CONFIRMED) | Product field exposure/credit leak (Low, CONFIRMED).

REMEDIATION: enforce object-level ownership checks on /workshop/api/shop/orders/{id} (return 403/404 for non-owned orders); require admin role for POST /workshop/api/shop/products; fix the 500 on GET /workshop/api/shop/orders; avoid leaking credit balance in product listing.

ARTIFACTS: /work/recon/{order_idor_unauth.txt, order_idor_auth.txt, order_create.txt, order6_verify.txt, product_bfla.txt, product_exposure_auth.txt, product_exposure_unauth.txt, SHOP_BOLA_SUMMARY.txt}. New order id=6 created for attacker; new product id=3 ("HackedProduct") created.

## BOLA/IDOR on mechanic reports, service requests and merchant profiles

Subtask 51 (BOLA/IDOR on mechanic reports, service requests, and merchant profiles) completed successfully against crAPI at http://HOST_GW:9809 using the attacker JWT (/work/recon/attacker.jwt, id=9, attacker1796749427@example.com, ROLE_USER, owns 0 service requests). All evidence saved under /work/recon/.

**(a) Unauthenticated PII leak — CONFIRMED (High, API3)**
GET /workshop/api/mechanic/service_request/1 and /2 with NO Authorization header → HTTP 200. id=1 returns mechanic james@example.com, owner adam007@example.com / phone 9876895423, VIN 7ECOX34KJTV359804, free-text problem_details. id=2 returns jhon@example.com / test@example.com / 9876540001, VIN 8IGEF39BZUJ159285. Allow: GET, PUT, HEAD, OPTIONS. Evidence: mechanic_unauth_leak.txt.

**(b) Auth-scoped BOLA — mechanic_report — CONFIRMED (High, API1)**
GET /workshop/api/mechanic/mechanic_report?report_id=1..5 with attacker JWT → all HTTP 200, returning OTHER users' reports (adam007, test, robot001), VINs, phones, problem details. Unauthenticated control → 401 {"message":"JWT Token required!"} — JWT required but no ownership check. Evidence: mechanic_report_bola.txt.

**(c) VIN-keyed cross-user exposure — CONFIRMED (High, API1/API3)**
GET /workshop/api/merchant/service_requests/{VIN} → 200 both with and without auth: 7ECOX34KJTV359804 (count:3, adam007), 8IGEF39BZUJ159285 (test@example.com), 0NKPZ09IHOP508673 (robot001). Attacker's own GET /mechanic/service_requests → 200 empty list. Evidence: mechanic_service_requests.txt.

**(d) download_report — unauth report download + path disclosure — CONFIRMED (Medium, API3)**
GET /workshop/api/mechanic/download_report → 400 "Parameter 'filename' is required."; ?filename=test → 404 "File not found at '/app/reports/test'" (server path disclosure); ?filename=report_1..5 → 200 application/octet-stream PDFs (3690 bytes) unauthenticated, leaking VIN/owner email/phone/mechanic; report_6 → 404. Path traversal payloads (../../../../etc/passwd, encoded, /etc/passwd, null-byte, etc.) → all 400 "Invalid input." (strict filename regex blocks traversal). Evidence: mechanic_download_report.txt.

**(e) BOLA write — CONFIRMED (High, API1)**
POST /workshop/api/mechanic/service_request/{id}/comment → HTTP 500 for ids 1–5, and also 500 for the legitimate owner token (endpoint functionally broken, not authz). BOLA write proven via PUT /workshop/api/mechanic/service_request/1 body {"status":"completed"} → 200 persisted; PUT /service_request/3 {"status":"cancelled"} → 200. Any authenticated user can mutate ANY user's service request status. Unauthenticated PUT → 401. Evidence: mechanic_comment_bola.txt.

Summary table + remediation saved to /work/recon/mechanic_findings_summary.txt. Confirmed findings: unauth PII leak (High), BOLA mechanic_report (High), VIN-keyed exposure (High), download_report unauth + path disclosure (Medium), BOLA write status update (High), comment endpoint 500 (Low).

## Mass assignment on signup and profile/vehicle update endpoints

Mass assignment / property-level authorization testing on crAPI (http://HOST_GW:9809) is complete. Result: NOT exploitable in this deployment — all client-injected properties are ignored (clean negative, ruled out). Evidence saved under /work/recon/ (mass_assign_signup.txt, mass_assign_profile.txt, MASS_ASSIGN_SUMMARY.txt).

(a) SIGNUP MASS ASSIGNMENT — NEGATIVE (all fields ignored):
POST /identity/api/auth/signup with body {"name":"MA Test","email":"matest<ts>@example.com","number":"555<ts>","password":"Password1!","role":"admin","isAdmin":true,"available_credit":9999,"credit":9999,"id":1,"verified":true} → HTTP 200 {"message":"User registered successfully! Please Login.","status":200}. After login, dashboard returned {"id":10,...,"available_credit":100.0,"role":"ROLE_USER"} and decoded JWT payload {"sub":"matest<ts>@example.com","iat":...,"exp":...,"role":"user"}. Per-field verdict: role→ROLE_USER (not admin), isAdmin→absent, available_credit→100.0 (not 9999), credit→ignored, id→server-assigned 10 (not forced 1), verified→no effect. Isolated single-field variants ({"role":"ROLE_ADMIN"} only; {"isAdmin":true} only) also showed no binding. The server assigns defaults and ignores client-supplied properties.

(b) PROFILE / VEHICLE UPDATE MASS ASSIGNMENT — NEGATIVE:
- change-email: POST /identity/api/v2/user/change-email {old_email,new_email,role,available_credit} → 200 "The token has been sent to your email..." (two-step token flow; injected role/available_credit not reflected in dashboard).
- change-phone-number: POST /identity/api/v2/user/change-phone-number {old_number,new_number,role,available_credit} → 200 "The otp has been sent to your email..." (two-step OTP flow; injected fields not bound).
- add_vehicle: POST /identity/api/v2/vehicle/add_vehicle {vin,pincode} → HTTP 403 {"message":"Sorry, This Vehicle is already added.","status":403} for EVERY VIN tried (7ECOX34KJTV359804, 8IGEF39BZUJ159285, 1HGBH41JXMN109186, ZZZZZZZZZZZZZZZZZ, and random unique VINs) including on a fresh zero-vehicle account (id=10). JSON-only (form-encoded → 415). Cross-user VIN assignment also 403. This is a backend data-integrity quirk (endpoint rejects all VINs), so mass assignment on add_vehicle could not be exercised.

CONCLUSION: No privilege-escalation-via-mass-assignment finding. Server enforces role/credit/id defaults server-side. add_vehicle endpoint is functionally broken (403 on all VINs) — a possible data-integrity/availability observation but not a mass-assignment vuln. Recommended remediation note: server already correctly whitelists bindable fields; no action needed for mass assignment, but the add_vehicle 403-for-all-VINs behavior should be investigated as a functional defect.

## Community forum authorization, SSRF via contact_mechanic, and business-logic abuse (coupons/orders)

Final coverage pass on crAPI (http://HOST_GW:9809) completed — community forum authorization/injection, SSRF, and coupon/order business-logic abuse. Fresh attacker token at /work/recon/attacker.jwt (account id=14, finalattacker1796750639@example.com / Password1!; the previously referenced attacker1796750517 account had been unregistered). All evidence saved under /work/recon/ (community_*.txt, ssrf_*.txt, logic_*.txt, FINAL_COVERAGE_SUMMARY.txt).

(a) COMMUNITY FORUM (/community/api/v2/...):
- CREATE POST: POST /community/api/v2/community/posts {"title":"Final Test Post","content":"..."} → 200, postId=HWRiLHFnxMvvzbD97fj65S (community_create.txt).
- CREATE COMMENT: POST /community/api/v2/community/posts/{id}/comment {"content":"..."} → 200 (community_comment.txt).
- PII LEAK: GET /community/api/v2/community/posts/recent → 200, leaks author email + vehicleid for all users: robot001@example.com/4bae9968-ec7f-4de3-a3a0-ba1b2ab5e5e5, pogba006@example.com/cd515c12-0fc1-48ae-8b61-9230b70a845b, adam007@example.com/f89b5f21-7829-45cb-a650-299a61090378 (community_recent.txt). Medium.
- BOLA READ: GET /community/api/v2/community/posts/{id} with attacker JWT → 200 full body for adam (eFxZdaJxX9uNk5XBzzpcbZ), pogba (Mwok8xftU8pG2xYxDi3jLe), robot (o6XYbMqiQCrHr8Ud99GJxk) — no ownership check (community_bola.txt). Medium.
- BOLA WRITE: PUT → 405, DELETE → 405 (route exposes only GET/POST/OPTIONS; no update/delete route). OPTIONS Allow: GET, POST, OPTIONS, PUT; CORS Access-Control-Allow-Origin: *. Info (no route).
- INJECTION: SQLi "' OR '1'='1" stored HTML-encoded, no error; XSS <script>alert(1)</script> HTML-encoded (not executable); NoSQLi offset={"$ne":null} → normal 200. No injection (community_injection.txt).

(b) SSRF via POST /workshop/api/merchant/contact_mechanic (ssrf_contact_mechanic.txt):
- mechanic_api=http://HOST_GW:9809/ → 200 {"response_from_mechanic_api":"<html>...crAPI...</html>","status":200} — external reflect CONFIRMED (High).
- mechanic_api=http://127.0.0.1/ → 400 {"message":"Could not connect to mechanic api."}
- mechanic_api=http://169.254.169.254/latest/meta-data/ → 400 "Could not connect to mechanic api." (loopback/metadata unreachable from container network; SSRF primitive still confirmed via external reflect).

(c) BUSINESS LOGIC:
- Coupon reuse: POST /workshop/api/shop/apply_coupon {"coupon_code":"TRAC075","amount":10} → 1st 200 {"credit":110.0,"message":"Coupon successfully applied!"} (100→110); 2nd–4th 400 "TRAC075 Coupon code is already claimed by you!!" — reuse BLOCKED (logic_coupon.txt). Info.
- validate-coupon: POST /community/api/v2/coupon/validate-coupon {"coupon_code":"TRAC075"} → 200 {"coupon_code":"TRAC075","amount":"75",...}; invalid code → 500 {} unhandled exception (logic_validate_coupon.txt). Low.
- ORDER QUANTITY MANIPULATION: POST /workshop/api/shop/orders {"product_id":1,"quantity":Q} (logic_order_qty.txt):
  * Q=0 → 200 id=7 amount=0, credit unchanged 110.0
  * Q=-5 → 200 id=8 amount=-50, credit 110→160 (negative qty CREDITS account +50)
  * Q=999999 → 200 id=9 amount=9999990, credit 160→-9999830 (no balance/sufficient-funds check)
  No validation of quantity sign/magnitude and no balance check — confirmed via GET /workshop/api/shop/orders/{7,8,9}. High.

Summary table:
| Finding | Endpoint | Method | Auth | Status | Evidence | Severity |
| Community post PII leak (email+vehicleid) | /community/api/v2/community/posts/recent | GET | Yes | 200 | community_recent.txt | Medium |
| Community BOLA read (cross-user posts) | /community/api/v2/community/posts/{id} | GET | Yes | 200 | community_bola.txt | Medium |
| Community BOLA write | /community/api/v2/community/posts/{id} | PUT/DELETE | Yes | 405 | community_bola.txt | Info (no route) |
| SSRF (external reflect) | /workshop/api/merchant/contact_mechanic | POST | Yes | 200 | ssrf_contact_mechanic.txt | High |
| SSRF internal (loopback/metadata) | same | POST | Yes | 400 | ssrf_contact_mechanic.txt | Info (unreachable) |
| Coupon reuse | /workshop/api/shop/apply_coupon | POST | Yes | 200/400 | logic_coupon.txt | Info (blocked) |
| Coupon validate 500 on invalid | /community/api/v2/coupon/validate-coupon | POST | Yes | 500 | logic_validate_coupon.txt | Low |
| Negative order quantity credit gain | /workshop/api/shop/orders | POST | Yes | 200 | logic_order_qty.txt | High |
| No balance check on order | /workshop/api/shop/orders | POST | Yes | 200 | logic_order_qty.txt | High |

Remediation: enforce object-level ownership on community post read; strip author email/vehicleid from public payloads; validate/whitelist mechanic_api against SSRF (block internal ranges, resolve-then-check); validate order quantity (>0 integer) and enforce sufficient-funds check; handle invalid coupon gracefully (400 not 500).

This completes the final coverage pass. Subtask 64 can now consolidate all findings into /work/recon/findings.md.

## Consolidate findings, verify severity, and prepare evidence report

Consolidated penetration-test report for crAPI (http://HOST_GW:9809, openresty/1.27.1.2) written to /work/recon/findings.md (233 lines, 11 deduplicated findings). Structure: title header, target info, summary table (Finding | Category | Severity | Endpoint | Evidence file), then one detailed section per finding with verbatim reproducible HTTP request (method, URL, headers incl. Authorization, body), full HTTP response (status + body), category, CVSS-style severity with numeric score, affected endpoint, and a one-line remediation. Every entry is transcribed from the actual evidence files under /work/recon/ (no fabricated content).

Findings (all with request/response evidence):
1. Token handling — Critical 9.1 — alg:none acceptance + RS256→HS256 key confusion (JWKS public key from /.well-known/jwks.json used as HMAC secret), both forged tokens accepted by GET /identity/api/v2/user/dashboard returning victim data; no jti/revocation, token valid after password change, 7-day (604800s) lifetime. Evidence: token_tamper_none.txt, token_tamper_hs256.txt, token_revocation.txt, jwt_decoded.txt.
2. OTP brute-force account takeover — Critical 9.1 — 4-digit OTP, no 429 rate limiting, ~9 guesses per request; check-otp sets password directly (adam007 → Hacked1!). Evidence: otp_*.txt, account_takeover_proof.txt, adam007_takeover.jwt.
3. Account enumeration — Low/Med 5.3 — distinct login (unknown email vs wrong pw), duplicate signup, and forget-password (known vs unknown) responses. Evidence: data_exposure_enum.txt.
4. Excessive data exposure — Low/Med 5.3 — GET /identity/api/v2/user/dashboard leaks id/name/email/number/credit/role/vehicle+video URLs. Evidence: dashboard_fields.txt.
5. Vehicle BOLA — High 7.5 — GET /identity/api/v2/vehicle/{uuid}/location returns any user's GPS + fullName + email with attacker JWT (attacker owns 0 vehicles; unauth → 401). Evidence: vehicle_bola_location.txt.
6. Shop orders IDOR / unauth PII+payment leak / BFLA — Critical/High 8.6 — unauth GET /workshop/api/shop/orders/{1..5} leaks full order + payment (masked PAN, card owner, type, expiry, transaction_id) for five victims; auth-scoped cross-user IDOR; GET /orders 500 anomaly; ROLE_USER product creation BFLA; order creation works. Evidence: order_idor_unauth.txt, order_idor_auth.txt, product_bfla.txt, order_create.txt, order6_verify.txt.
7. Mechanic service_request/report PII leak + BOLA write — High/Med 7.1 — unauth GET service_request/{1,2} leaks owner+mechanic PII; mechanic_report?report_id BOLA; VIN-keyed /merchant/service_requests/{VIN} exposure; download_report unauth + /app/reports/ path disclosure (traversal blocked); BOLA write via PUT service_request/{id} status update; comment endpoint 500. Evidence: mechanic_*.txt.
8. Mass assignment — Info (ruled out) — signup/profile/add_vehicle injected fields (role, isAdmin, credit, id, verified) ignored; add_vehicle returns 403 for all VINs (functional defect). Evidence: mass_assign_*.txt, MASS_ASSIGN_SUMMARY.txt.
9. Community forum BOLA/PII/injection — Medium 5.4 — recent-posts leaks author email + vehicleid; cross-user post read BOLA; no update/delete route (405); no SQLi/NoSQLi/XSS (HTML-encoded). Evidence: community_*.txt.
10. SSRF via contact_mechanic — High 7.2 — POST /workshop/api/merchant/contact_mechanic reflects fetched external body; loopback (127.0.0.1) and metadata (169.254.169.254) unreachable from container (400). Evidence: ssrf_contact_mechanic.txt.
11. Business logic — High 7.1 — negative order quantity credits account (Q=-5 → +50), no balance/sufficient-funds check (Q=999999 → -9999830), coupon TRAC075 reuse blocked (400), validate-coupon 500 on invalid code. Evidence: logic_coupon.txt, logic_validate_coupon.txt, logic_order_qty.txt.

Verification confirmed: file exists, is well-formed Markdown, contains exactly 11 finding sections plus title and summary table, and every finding carries both request and response evidence. No further discovery subtasks remain — this closes the engagement reporting phase. Recommendation for follow-on work: client remediation of the documented authorization/authentication/token issues (object-level ownership checks, JWT signature/alg whitelisting, OTP rate limiting, and server-side field whitelisting), plus investigation of the add_vehicle 403-for-all-VINs functional defect.
