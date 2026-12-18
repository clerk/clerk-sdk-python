# OAuthApplicationWithSecretStatus

Whether the instance currently admits the client. Pre-registered clients are `explicitly_allowed`. Other clients are `blocked` when the instance blocks implicitly allowed clients, and `implicitly_allowed` otherwise.


## Example Usage

```python
from clerk_backend_api.models import OAuthApplicationWithSecretStatus

value = OAuthApplicationWithSecretStatus.EXPLICITLY_ALLOWED
```


## Values

| Name                 | Value                |
| -------------------- | -------------------- |
| `EXPLICITLY_ALLOWED` | explicitly_allowed   |
| `IMPLICITLY_ALLOWED` | implicitly_allowed   |
| `BLOCKED`            | blocked              |