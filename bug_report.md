# Bug Report

## 1. Datetime normalization was incorrect
- File(s): app/timeutils.py
- Bug: Input datetimes with an offset were being stripped of timezone info without converting to UTC, so values were stored and compared incorrectly. This violated business rule 1.
- Fix: Parse aware datetimes with astimezone(timezone.utc) before storing them as naive UTC values and render responses with an explicit UTC designator.
- Difficulty: Easy

## 2. Booking validation allowed past or equal start times
- File(s): app/routers/bookings.py
- Bug: The booking endpoint accepted start times that were not strictly in the future and did not reject end_time <= start_time. This violated business rule 2.
- Fix: Enforced start_time > now and end_time > start_time, and kept the duration bounds inclusive of 1–8 hours.
- Difficulty: Easy

## 3. Back-to-back bookings were incorrectly rejected
- File(s): app/routers/bookings.py
- Bug: The conflict check used an overlap condition that treated an adjacent booking as a conflict. This violated business rule 3.
- Fix: Switched the overlap logic to the contract form: existing.start < new.end and new.start < existing.end.
- Difficulty: Easy

## 4. Booking creation was not concurrency-safe
- File(s): app/routers/bookings.py
- Bug: Booking creation was not protected against concurrent requests, so double-booking, quota overrun, and duplicate reference-code issues could slip through. This violated rules 3, 4, 7, and 16.
- Fix: Added a booking lock around the creation flow and retried reference-code generation on integrity collision.
- Difficulty: Hard

## 5. Quota enforcement used the wrong window semantics
- File(s): app/routers/bookings.py
- Bug: The quota window check did not align with the required $(now, now+24h]$ semantics and used a non-contract comparison. This violated business rule 4.
- Fix: Aligned the window check and filter to the correct strict lower bound and inclusive upper bound.
- Difficulty: Medium

## 6. Refund calculation used the wrong rounding and percentage rules
- File(s): app/services/refunds.py, app/routers/bookings.py
- Bug: Refunds were rounded with truncation instead of half-up rounding, and the cancel endpoint incorrectly treated less-than-24h notice as a 50% refund. This violated business rule 6.
- Fix: Switched refund math to Decimal with ROUND_HALF_UP and mapped the notice tiers to 100%/50%/0% as required.
- Difficulty: Medium

## 7. Logout did not revoke access tokens
- File(s): app/auth.py, app/routers/auth.py
- Bug: The logout flow added the wrong token identifier to the revoked set, so the presented access token could still be used. This violated business rule 8.
- Fix: Revoked the access token by its jti and enforced the blacklist check in the auth dependency.
- Difficulty: Medium

## 8. Refresh tokens were not single-use
- File(s): app/auth.py, app/routers/auth.py
- Bug: The refresh endpoint did not track rotated refresh tokens, so a token could be reused indefinitely. This violated business rule 8.
- Fix: Added a revoked refresh-token set and rejected reused tokens with 401.
- Difficulty: Medium

## 9. Booking listing used the wrong sort and pagination math
- File(s): app/routers/bookings.py
- Bug: Results were ordered descending by start_time and offset by the wrong formula, which could skip and repeat rows. This violated business rule 11.
- Fix: Sorted ascending by start_time and id, and applied offset $(page-1) \times limit$.
- Difficulty: Easy

## 10. Cross-tenant visibility and access were not fully enforced
- File(s): app/routers/bookings.py, app/services/export.py
- Bug: Booking and export queries could expose data across organizations or fail to scope to the caller's org. This violated business rule 9 and 10.
- Fix: Scoped booking reads/cancels and export queries to the caller's organization and preserved 404 semantics for cross-org access.
- Difficulty: Medium

## 11. Availability and reporting caches could return stale data
- File(s): app/cache.py, app/routers/bookings.py, app/routers/admin.py
- Bug: The cache invalidation paths were incomplete, so newly created or cancelled bookings could be missed by availability and usage-report reads. This violated rules 12 and 13.
- Fix: Invalidated availability and usage-report caches on booking create/cancel and report generation.
- Difficulty: Medium

## 12. Rate limiting was not thread-safe
- File(s): app/services/ratelimit.py
- Bug: The rolling-window bucket was updated without synchronization, so concurrent requests could race and miss the limit. This violated business rule 5.
- Fix: Wrapped the bucket read/trim/write logic in a lock.
- Difficulty: Medium

## 13. Reference codes were not safe under concurrency
- File(s): app/services/reference.py
- Bug: Reference-code generation used a shared counter without synchronization, so concurrent creation could produce duplicate or inconsistent codes. This violated business rule 7.
- Fix: Guarded counter updates with a lock and retried booking creation on integrity collisions.
- Difficulty: Medium

## 14. Room stats used non-atomic updates
- File(s): app/services/stats.py
- Bug: Increment/decrement updates to the live stats cache were not synchronized, so bursts of concurrent booking/cancellation activity could lose updates. This violated business rule 14.
- Fix: Wrapped stats updates in a lock so create/cancel operations remain atomic.
- Difficulty: Medium

## 15. Cancel booking had a non-atomic double-commit (Bug A — newly discovered)
- File(s): app/services/refunds.py, app/routers/bookings.py
- Bug: `log_refund()` called `db.commit()` for the RefundLog, then `cancel_booking()` called a second `db.commit()` for the booking status change with a 0.12s gap between them. A crash between the two commits would leave a `RefundLog` row for a booking still marked "confirmed", enabling duplicate refunds on retry. This violated business rule 6.
- Fix: Removed `db.commit()` and `db.refresh()` from `log_refund()` so it only does `db.add()`. The caller's single `db.commit()` now atomically persists both the RefundLog and the status change in one transaction.
- Difficulty: Medium — a subtle atomicity gap exploitable only under crash conditions but a clear violation of the "exactly one RefundLog" guarantee.

## 16. Refresh token single-use check had a TOCTOU race (Bug B — newly discovered)
- File(s): app/routers/auth.py
- Bug: The check `if data.get("jti") in _revoked_refresh_tokens` and the subsequent `revoke_refresh_token(data)` call were not atomic. Two concurrent `/auth/refresh` requests with the same refresh token could both pass the revocation check before either added the `jti` to the revoked set, effectively reusing the same refresh token twice. This violated business rule 8.
- Fix: Wrapped the check-then-revoke in a `threading.Lock()` so the operation is atomic.
- Difficulty: Hard — a classic TOCTOU race condition requiring concurrent request testing to reproduce.

## 17. `/admin/export` `include_all` parameter was dead code (Bug D — newly discovered)
- File(s): app/services/export.py, app/routers/admin.py
- Bug: The `include_all` query parameter was accepted by the endpoint and passed to `generate_export()`, but the function ignored it entirely — the `else` branch always called `_fetch_scoped(db, org_id, None, None)` regardless of `include_all`'s value. The parameter had no effect on the output.
- Fix: Changed the `_fetch_scoped` call to pass `None if include_all else user_id` as the user_id filter, so `include_all=True` exports all org bookings and `include_all=False` scopes to the admin's own bookings.
- Difficulty: Easy — dead code with no behavioral impact on the default (currently all bookings are returned).
