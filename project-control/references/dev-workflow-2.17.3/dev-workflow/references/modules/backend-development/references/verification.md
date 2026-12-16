# Backend verification matrix

Select applicable checks using project tools and isolated fixtures. Assert public behavior instead of private implementation details.

| Change | Evidence |
| --- | --- |
| API | Valid and invalid requests, response contract and errors |
| User or tenant access | Correctly allow authorized access and reject unauthorized or cross-tenant access |
| State | Valid transitions succeed, invalid transitions fail, no corrupt intermediate state |
| Migration | Upgrade representative old schemas and isolated data, check compatibility, constraints and rollback or repair |
| Queue or callback | Duplicate delivery, failures, retry termination and idempotency |
| External service | Timeouts and failures, distinguish mocks and contracts from live integration |
| Full stack | Real local backend, main journey and failure feedback |
| Performance | Comparable measurements before and after |

Report missing dependencies and their effects. Never remove assertions, convert failures to skips or keep only passing mocks.

## References

- [OWASP REST Security](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html) for authorization, validation and errors.
- [OWASP Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) for resource boundaries.
- Official framework, ORM and database documentation matching installed versions.
