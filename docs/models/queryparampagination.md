# QueryParamPagination

`cursor` pages by cursor, with any filter, including `metadata`. The response then has no
`total_count`: `data` holds the organizations, and `cursor` is
`{"starting_after": <string or null>, "ending_before": null, "has_next_page": <boolean>}`.
Pass its `starting_after` back as `starting_after` for the next page, keeping every other parameter
identical, and stop when `has_next_page` is `false`. Only forward paging is supported.

**Requires ordering by `created_at`**: `order_by` omitted, or set to `created_at`, `+created_at` or
`-created_at`. Any other `order_by` value is rejected with a 422, as is a non-zero `offset`.

`offset` pages by offset, the default, and does not accept `starting_after`.

## Example Usage

```python
from clerk_backend_api.models import QueryParamPagination

value = QueryParamPagination.OFFSET
```


## Values

| Name     | Value    |
| -------- | -------- |
| `OFFSET` | offset   |
| `CURSOR` | cursor   |