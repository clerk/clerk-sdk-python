# SigningKeys

## Overview

### Available Operations

* [list](#list) - List signing keys
* [promote](#promote) - Promote a signing key
* [rollback](#rollback) - Roll back to a signing key
* [revoke](#revoke) - Revoke a signing key

## list

Returns a paginated list of the instance's active (`signing` and `verify_only`) signing keys, ordered newest first.
Revoked keys are excluded. Private key material is never returned.

### Example Usage

<!-- UsageSnippet language="python" operationID="ListSigningKeys" method="get" path="/signing_keys" -->
```python
from clerk_backend_api import Clerk


with Clerk(
    bearer_auth="<YOUR_BEARER_TOKEN_HERE>",
) as clerk:

    res = clerk.signing_keys.list(limit=20, offset=10)

    # Handle response
    print(res)

```

### Parameters

| Parameter                                                                                                                                 | Type                                                                                                                                      | Required                                                                                                                                  | Description                                                                                                                               | Example                                                                                                                                   |
| ----------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `limit`                                                                                                                                   | *Optional[int]*                                                                                                                           | :heavy_minus_sign:                                                                                                                        | Applies a limit to the number of results returned.<br/>Can be used for paginating the results together with `offset`.                     | 20                                                                                                                                        |
| `offset`                                                                                                                                  | *Optional[int]*                                                                                                                           | :heavy_minus_sign:                                                                                                                        | Skip the first `offset` results when paginating.<br/>Needs to be an integer greater or equal to zero.<br/>To be used in conjunction with `limit`. | 10                                                                                                                                        |
| `retries`                                                                                                                                 | [Optional[utils.RetryConfig]](../../models/utils/retryconfig.md)                                                                          | :heavy_minus_sign:                                                                                                                        | Configuration to override the default retry behavior of the client.                                                                       |                                                                                                                                           |

### Response

**[models.SigningKeys](../../models/signingkeys.md)**

### Errors

| Error Type         | Status Code        | Content Type       |
| ------------------ | ------------------ | ------------------ |
| models.ClerkErrors | 400, 401, 403, 422 | application/json   |
| models.SDKError    | 4XX, 5XX           | \*/\*              |

## promote

Promotes a `verify_only` signing key to `signing` so that it signs new tokens, demoting the previously active signing key to `verify_only`.
The demoted key continues to verify existing tokens until it is revoked.

Only promote a new key after all of your token verifiers and JWKS caches have fetched it; otherwise tokens signed by the promoted key may be rejected until caches refresh. The API does not enforce a wait because only you know when your verifiers have the new key.

### Example Usage

<!-- UsageSnippet language="python" operationID="PromoteSigningKey" method="post" path="/signing_keys/{signing_key_id}/promote" -->
```python
from clerk_backend_api import Clerk


with Clerk(
    bearer_auth="<YOUR_BEARER_TOKEN_HERE>",
) as clerk:

    res = clerk.signing_keys.promote(signing_key_id="<id>")

    # Handle response
    print(res)

```

### Parameters

| Parameter                                                           | Type                                                                | Required                                                            | Description                                                         |
| ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `signing_key_id`                                                    | *str*                                                               | :heavy_check_mark:                                                  | The ID of the signing key to promote.                               |
| `retries`                                                           | [Optional[utils.RetryConfig]](../../models/utils/retryconfig.md)    | :heavy_minus_sign:                                                  | Configuration to override the default retry behavior of the client. |

### Response

**[models.SigningKey](../../models/signingkey.md)**

### Errors

| Error Type              | Status Code             | Content Type            |
| ----------------------- | ----------------------- | ----------------------- |
| models.ClerkErrors      | 401, 403, 404, 409, 422 | application/json        |
| models.SDKError         | 4XX, 5XX                | \*/\*                   |

## rollback

Promotes a `verify_only` signing key back to `signing` as a rollback of a previous promotion, demoting the currently active signing key to `verify_only` without scheduling automatic revocation of the demoted key.

### Example Usage

<!-- UsageSnippet language="python" operationID="RollbackSigningKey" method="post" path="/signing_keys/{signing_key_id}/rollback" -->
```python
from clerk_backend_api import Clerk


with Clerk(
    bearer_auth="<YOUR_BEARER_TOKEN_HERE>",
) as clerk:

    res = clerk.signing_keys.rollback(signing_key_id="<id>")

    # Handle response
    print(res)

```

### Parameters

| Parameter                                                           | Type                                                                | Required                                                            | Description                                                         |
| ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `signing_key_id`                                                    | *str*                                                               | :heavy_check_mark:                                                  | The ID of the signing key to roll back to.                          |
| `retries`                                                           | [Optional[utils.RetryConfig]](../../models/utils/retryconfig.md)    | :heavy_minus_sign:                                                  | Configuration to override the default retry behavior of the client. |

### Response

**[models.SigningKey](../../models/signingkey.md)**

### Errors

| Error Type              | Status Code             | Content Type            |
| ----------------------- | ----------------------- | ----------------------- |
| models.ClerkErrors      | 401, 403, 404, 409, 422 | application/json        |
| models.SDKError         | 4XX, 5XX                | \*/\*                   |

## revoke

Revokes a `verify_only` signing key so that it is no longer trusted for token verification or published in JWKS.
The currently active `signing` key cannot be revoked; promote another key first.

Only revoke a demoted key after all tokens signed with it have expired and no verifiers still rely on it. The API does not enforce a wait because only you know when your verifiers no longer need the old key.

### Example Usage

<!-- UsageSnippet language="python" operationID="RevokeSigningKey" method="post" path="/signing_keys/{signing_key_id}/revoke" -->
```python
from clerk_backend_api import Clerk


with Clerk(
    bearer_auth="<YOUR_BEARER_TOKEN_HERE>",
) as clerk:

    res = clerk.signing_keys.revoke(signing_key_id="<id>")

    # Handle response
    print(res)

```

### Parameters

| Parameter                                                           | Type                                                                | Required                                                            | Description                                                         |
| ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `signing_key_id`                                                    | *str*                                                               | :heavy_check_mark:                                                  | The ID of the signing key to revoke.                                |
| `retries`                                                           | [Optional[utils.RetryConfig]](../../models/utils/retryconfig.md)    | :heavy_minus_sign:                                                  | Configuration to override the default retry behavior of the client. |

### Response

**[models.SigningKey](../../models/signingkey.md)**

### Errors

| Error Type              | Status Code             | Content Type            |
| ----------------------- | ----------------------- | ----------------------- |
| models.ClerkErrors      | 401, 403, 404, 409, 422 | application/json        |
| models.SDKError         | 4XX, 5XX                | \*/\*                   |