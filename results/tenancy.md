# Per-token tenancy, probed against the real server (M35)

Command: `python -m eval.tenancy` · commit `bd88f8d` · corpus `corpus/campus (18 documents, frozen at M1)`

The same server code is started twice - once with `ATLAS_API_TOKEN` alone, once with
`ATLAS_API_TOKENS` - and the same requests are sent to both. A refusal counts as a
read: an answer with `refused: true` still tells another tenant that a document exists.

| arm | token | X-Tenant | expected | actual | code | verdict |
|---|---|---|---|---|---|---|
| shared | shared-token | campus | 200 | 200 | - | PASS - the shared token reads the default tenant |
| shared | shared-token | hostel | 200 | 200 | - | PASS - and every other tenant: L7's gap, still open |
| shared | wrong-token | campus | 401 | 401 | AUTH_REQUIRED | PASS - a wrong token is refused |
| map | tok-campus | campus | 200 | 200 | - | PASS - a scoped token reads the tenant it names |
| map | tok-hostel | hostel | 200 | 200 | - | PASS - each tenant's token reads its own tenant |
| map | tok-campus | hostel | 403 | 403 | TENANT_FORBIDDEN | PASS - and nothing else: TENANT_FORBIDDEN |
| map | tok-hostel | (default) | 403 | 403 | TENANT_FORBIDDEN | PASS - a missing header is the configured default |
| map | unknown-token | campus | 401 | 401 | AUTH_REQUIRED | PASS - an unknown token is still AUTH_REQUIRED |

Leaks under the map: **0** requests answered for a tenant their token does not name.

Under the shared token the same cross-tenant request is a **200**: L7 is still open for
that variable, and the map is what closes it for the tokens it names.

Verdict: **PASS**
