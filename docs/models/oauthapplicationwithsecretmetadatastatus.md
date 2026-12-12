# OAuthApplicationWithSecretMetadataStatus

The outcome of the last metadata document fetch, or `metadata_unavailable` when no fetched document backs the client.


## Example Usage

```python
from clerk_backend_api.models import OAuthApplicationWithSecretMetadataStatus

value = OAuthApplicationWithSecretMetadataStatus.OK
```


## Values

| Name                   | Value                  |
| ---------------------- | ---------------------- |
| `OK`                   | ok                     |
| `ERROR`                | error                  |
| `METADATA_UNAVAILABLE` | metadata_unavailable   |