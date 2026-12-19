# OrganizationCursorPage

A page of organizations from `GET /v1/organizations` with `pagination=cursor`.


## Fields

| Field                                                                            | Type                                                                             | Required                                                                         | Description                                                                      |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| `data`                                                                           | List[[models.Organization](../models/organization.md)]                           | :heavy_check_mark:                                                               | N/A                                                                              |
| `cursor`                                                                         | [models.OrganizationCursorPageCursor](../models/organizationcursorpagecursor.md) | :heavy_check_mark:                                                               | Cursor information for pagination.                                               |